"""Autonomous Visual Adjudication Engine core logic.

Provides:
- Confidence tiering (``HIGH_CONFIDENCE``, ``MEDIUM_CONFIDENCE``,
  ``LOW_CONFIDENCE``, ``UNRESOLVABLE``) and dynamic per-conflict-type
  threshold calibration from human spot-check outcomes
- Safe sample-verified repeated-pattern discovery and verification gating
- Multi-view real visual evidence extraction (tight HD crop, expanded-context
  crop, full-page preview) with objective image quality metrics and explicit
  failure reporting
- Stratified spot-check sampling and operational/accuracy scorecard calculation
- Reproducible Ground-Truth visual adjudication benchmark runner
"""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import random
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageStat, UnidentifiedImageError

from scribeforge.domain.crops import _pixel_box
from scribeforge.domain.ocr import BoundingBox
from scribeforge.pipeline.adjudication import (
    _pair_context,
    review_detail,
    review_queue,
)
from scribeforge.pipeline.ocr_frame import verification_frame
from scribeforge.storage.sqlite import SQLiteStore

_DEFAULT_CROP_PADDING = 0.015
_EXPANDED_PADDING_X = 0.06
_EXPANDED_PADDING_Y = 0.08
_MAX_CROP_EDGE_PX = 1600
_MAX_FULL_PAGE_EDGE_PX = 1280
_DEFAULT_MAX_IMAGE_BYTES = 1_500_000

DEFAULT_CONFIDENCE_THRESHOLDS: dict[str, float] = {
    "punctuation": 0.85,
    "whitespace": 0.85,
    "substitution": 0.90,
    "insertion": 0.92,
    "deletion": 0.92,
    "missing_or_extra_line": 0.95,
    "default": 0.90,
}

# High-risk CJK / literary confusable character pairs where context determines truth.
_KNOWN_CONTEXT_DEPENDENT_PAIRS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({"入", "人"}),
        frozenset({"己", "已"}),
        frozenset({"己", "巳"}),
        frozenset({"已", "巳"}),
        frozenset({"未", "末"}),
        frozenset({"日", "曰"}),
        frozenset({"士", "土"}),
        frozenset({"大", "太"}),
        frozenset({"大", "犬"}),
        frozenset({"天", "夫"}),
        frozenset({"目", "自"}),
        frozenset({"乌", "鸟"}),
        frozenset({"戊", "戌"}),
        frozenset({"戌", "戍"}),
        frozenset({"茶", "荼"}),
        frozenset({"盲", "育"}),
        frozenset({"辨", "辩"}),
        frozenset({"的", "得"}),
        frozenset({"地", "的"}),
        frozenset({"他", "她"}),
        frozenset({"在", "再"}),
    }
)


class ConfidenceTier(str, Enum):
    """Four-level autonomous adjudication confidence tier."""

    HIGH_CONFIDENCE = "HIGH_CONFIDENCE"
    MEDIUM_CONFIDENCE = "MEDIUM_CONFIDENCE"
    LOW_CONFIDENCE = "LOW_CONFIDENCE"
    UNRESOLVABLE = "UNRESOLVABLE"


class VisualEvidenceError(ValueError):
    """Structured error raised when real visual evidence cannot be produced."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class CalibratedThreshold:
    """Calibrated auto-adjudication policy for a conflict kind."""

    conflict_kind: str
    base_threshold: float
    calibrated_threshold: float
    medium_floor: float
    auto_adjudicate_allowed: bool
    pattern_bulk_allowed: bool
    samples: int
    confirmed: int
    corrected: int
    unresolvable: int
    accuracy: float | None
    effective_samples: int = 0
    sufficient_data: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "conflict_kind": self.conflict_kind,
            "base_threshold": round(self.base_threshold, 3),
            "calibrated_threshold": round(self.calibrated_threshold, 3),
            "medium_floor": round(self.medium_floor, 3),
            "auto_adjudicate_allowed": self.auto_adjudicate_allowed,
            "pattern_bulk_allowed": self.pattern_bulk_allowed,
            "samples": self.samples,
            "effective_samples": self.effective_samples,
            "confirmed": self.confirmed,
            "corrected": self.corrected,
            "unresolvable": self.unresolvable,
            "sufficient_data": self.sufficient_data,
            "accuracy": None if self.accuracy is None else round(self.accuracy, 4),
        }


def pattern_rule_key(kind: str, primary_text: str, secondary_text: str) -> str:
    """Canonical stable identifier for a repeated-pattern rule."""

    return f"{kind}:{primary_text}->{secondary_text}"


def is_context_sensitive_pattern(kind: str, primary_text: str, secondary_text: str) -> bool:
    """Return True when a repeated pattern may depend on surrounding literary context."""

    if kind in ("punctuation", "whitespace"):
        return False
    p = primary_text.strip()
    s = secondary_text.strip()
    if frozenset({p, s}) in _KNOWN_CONTEXT_DEPENDENT_PAIRS:
        return True
    # Any substitution/insertion/deletion involving actual word/character text is
    # potentially context-dependent and must never be blindly bulk-applied.
    return kind in ("substitution", "insertion", "deletion", "missing_or_extra_line")


def compute_calibrated_thresholds(
    store: SQLiteStore, project_id: int
) -> dict[str, CalibratedThreshold]:
    """Derive per-conflict-type confidence thresholds from human spot-check outcomes.

    Never relies on self-reported agent confidence as ground truth: when human
    spot-checks reveal corrections, the threshold is tightened automatically and
    low-accuracy conflict kinds are locked out of automatic bulk adjudication.
    """

    feedback_rows = store.list_calibration_feedback(project_id, active_only=True)
    by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in feedback_rows:
        kind = str(row.get("conflict_kind") or "default")
        by_kind[kind].append(row)

    kinds = set(DEFAULT_CONFIDENCE_THRESHOLDS) | set(by_kind)
    calibrated: dict[str, CalibratedThreshold] = {}
    for kind in sorted(kinds):
        base = DEFAULT_CONFIDENCE_THRESHOLDS.get(kind, DEFAULT_CONFIDENCE_THRESHOLDS["default"])
        rows = by_kind.get(kind, [])
        samples = len(rows)
        confirmed = sum(1 for r in rows if r["human_verdict"] == "confirmed")
        corrected = sum(1 for r in rows if r["human_verdict"] == "corrected")
        unresolvable = sum(1 for r in rows if r["human_verdict"] == "unresolvable")
        effective_samples = confirmed + corrected
        accuracy = (confirmed / effective_samples) if effective_samples > 0 else None
        sufficient_data = effective_samples >= 3

        threshold = base
        auto_allowed = True
        bulk_allowed = True
        if sufficient_data and accuracy is not None:
            if accuracy < 0.70:
                threshold = 0.99
                auto_allowed = False
                bulk_allowed = False
            elif accuracy < 0.90:
                penalty = (0.90 - accuracy) * 0.40
                threshold = min(0.98, base + penalty)
                bulk_allowed = False
            elif effective_samples >= 5 and accuracy >= 0.95:
                threshold = max(0.80, base - 0.03)

        medium_floor = max(0.55, threshold - 0.22)
        calibrated[kind] = CalibratedThreshold(
            conflict_kind=kind,
            base_threshold=base,
            calibrated_threshold=threshold,
            medium_floor=medium_floor,
            auto_adjudicate_allowed=auto_allowed,
            pattern_bulk_allowed=bulk_allowed,
            samples=samples,
            confirmed=confirmed,
            corrected=corrected,
            unresolvable=unresolvable,
            accuracy=accuracy,
            effective_samples=effective_samples,
            sufficient_data=sufficient_data,
        )
    return calibrated


def classify_confidence_tier(
    *,
    reported_confidence: float | None,
    conflict_kind: str,
    calibrated: dict[str, CalibratedThreshold],
    image_quality_status: str = "good",
    unreadable: bool = False,
    risk_score: float | None = None,
) -> dict[str, Any]:
    """Classify an adjudication into a confidence tier and routing action.

    Self-reported confidence is never treated as true accuracy: it is evaluated
    against the calibrated threshold for ``conflict_kind``, objective image
    quality, and pair risk.
    """

    policy = calibrated.get(conflict_kind) or calibrated["default"]
    if unreadable or image_quality_status == "blank_or_corrupt":
        return {
            "tier": ConfidenceTier.UNRESOLVABLE.value,
            "routing": "human_unresolvable",
            "auto_write_allowed": False,
            "reason": "missing, corrupt, or unreadable scan evidence",
            "threshold_used": policy.calibrated_threshold,
        }

    conf = 0.5 if reported_confidence is None else max(0.0, min(1.0, float(reported_confidence)))
    # Penalize effective confidence when objective crop quality is degraded.
    effective_conf = conf
    if image_quality_status in ("blurry", "low_contrast"):
        effective_conf = max(0.0, conf - 0.15)
    if risk_score is not None and risk_score >= 0.75:
        effective_conf = max(0.0, effective_conf - 0.05)

    if not policy.auto_adjudicate_allowed:
        if effective_conf >= policy.medium_floor:
            return {
                "tier": ConfidenceTier.MEDIUM_CONFIDENCE.value,
                "routing": "cross_verify",
                "auto_write_allowed": False,
                "reason": (
                    f"historical spot-check accuracy for {conflict_kind!r} is below safe "
                    "auto-adjudication floor; independent cross-verification required"
                ),
                "threshold_used": policy.calibrated_threshold,
                "effective_confidence": round(effective_conf, 4),
            }
        return {
            "tier": ConfidenceTier.LOW_CONFIDENCE.value,
            "routing": "defer_to_human",
            "auto_write_allowed": False,
            "reason": f"auto-adjudication suspended for {conflict_kind!r} after spot-check errors",
            "threshold_used": policy.calibrated_threshold,
            "effective_confidence": round(effective_conf, 4),
        }

    if effective_conf >= policy.calibrated_threshold:
        return {
            "tier": ConfidenceTier.HIGH_CONFIDENCE.value,
            "routing": "auto_write",
            "auto_write_allowed": True,
            "reason": "meets calibrated confidence threshold and visual quality checks",
            "threshold_used": policy.calibrated_threshold,
            "effective_confidence": round(effective_conf, 4),
        }
    if effective_conf >= policy.medium_floor:
        return {
            "tier": ConfidenceTier.MEDIUM_CONFIDENCE.value,
            "routing": "cross_verify",
            "auto_write_allowed": False,
            "reason": "below high-confidence threshold; route to independent verifier agent",
            "threshold_used": policy.calibrated_threshold,
            "effective_confidence": round(effective_conf, 4),
        }
    return {
        "tier": ConfidenceTier.LOW_CONFIDENCE.value,
        "routing": "defer_to_human",
        "auto_write_allowed": False,
        "reason": "confidence too low for autonomous adjudication; keep in human queue",
        "threshold_used": policy.calibrated_threshold,
        "effective_confidence": round(effective_conf, 4),
    }


# ----------------------------------------------------------------------
# Real visual evidence extraction & image quality assessment
# ----------------------------------------------------------------------


def assess_image_quality(image: Image.Image) -> dict[str, Any]:
    """Compute objective, deterministic raster quality metrics from a real scan crop."""

    gray = image.convert("L")
    try:
        stat = ImageStat.Stat(gray)
        contrast_std = float(stat.stddev[0]) if stat.stddev else 0.0
        mean_luma = float(stat.mean[0]) if stat.mean else 255.0

        edges = gray.filter(ImageFilter.FIND_EDGES)
        try:
            ew, eh = edges.size
            if ew > 4 and eh > 4:
                inner = edges.crop((2, 2, ew - 2, eh - 2))
                try:
                    edge_stat = ImageStat.Stat(inner)
                finally:
                    inner.close()
            else:
                edge_stat = ImageStat.Stat(edges)
            sharpness = float(edge_stat.var[0]) if edge_stat.var else 0.0
        finally:
            edges.close()

        hist = gray.histogram()
        total_px = max(1, sum(hist))
        dark_px = sum(hist[:160])
        ink_ratio = dark_px / total_px

        status = "good"
        warnings: list[str] = []
        if contrast_std < 6.0 or (ink_ratio < 0.002 and contrast_std < 12.0):
            status = "blank_or_corrupt"
            warnings.append("near-uniform crop with negligible ink or contrast")
        elif contrast_std < 18.0:
            status = "low_contrast"
            warnings.append("low tonal contrast; verify against expanded context or full page")
        elif sharpness < 180.0:
            status = "blurry"
            warnings.append("low edge sharpness variance; characters may be blurred")

        return {
            "status": status,
            "contrast_std": round(contrast_std, 2),
            "mean_luma": round(mean_luma, 2),
            "sharpness_variance": round(sharpness, 2),
            "ink_ratio": round(ink_ratio, 4),
            "warnings": warnings,
        }
    finally:
        gray.close()


def _resolve_page_image_path(
    store: SQLiteStore,
    project_id: int,
    page_index: int,
    verification_id: int | None,
    *,
    store_root: Path | None,
) -> Path:
    pages = {page.page_index: page for page in store.list_pages(project_id)}
    page = pages.get(page_index)
    if page is None:
        raise VisualEvidenceError("page_not_found", f"page {page_index} not found in project")

    if verification_id is not None:
        try:
            _frame, frame_path = verification_frame(store, project_id, page, verification_id)
            if frame_path.is_file():
                return frame_path
        except (ValueError, OSError, KeyError):
            pass

    candidate = Path(page.source_image)
    if candidate.is_file():
        return candidate
    if store_root is not None and (store_root / candidate).is_file():
        return store_root / candidate

    raise VisualEvidenceError(
        "image_missing",
        f"page scan image not found on disk for page {page_index}: {page.source_image}",
    )


def latest_verification_id_or_none(
    store: SQLiteStore, project_id: int, page_index: int
) -> int | None:
    """Return the latest verification run id, or ``None`` if the page is unverified.

    Propagates ``AmbiguousHistoryError`` and any non-missing-run error.
    """

    try:
        return store.latest_verification_id(project_id, page_index)
    except KeyError:
        return None


def _adjacent_page_context(
    store: SQLiteStore, project_id: int, page_index: int, *, lines_count: int = 2
) -> dict[str, list[str]]:
    pages = {p.page_index for p in store.list_pages(project_id)}
    prev_tail: list[str] = []
    next_head: list[str] = []

    if (page_index - 1) in pages:
        ver_id = latest_verification_id_or_none(store, project_id, page_index - 1)
        if ver_id is not None:
            ver = store.load_verification(ver_id)
            run = store.load_ocr_run(ver.primary_run_id)
            non_empty = [ln.text for ln in run.lines if ln.text.strip()]
            prev_tail = non_empty[-lines_count:]

    if (page_index + 1) in pages:
        ver_id = latest_verification_id_or_none(store, project_id, page_index + 1)
        if ver_id is not None:
            ver = store.load_verification(ver_id)
            run = store.load_ocr_run(ver.primary_run_id)
            non_empty = [ln.text for ln in run.lines if ln.text.strip()]
            next_head = non_empty[:lines_count]

    return {"prev_page_tail": prev_tail, "next_page_head": next_head}


def _neighbor_lines(
    store: SQLiteStore, project_id: int, page_index: int, pair_index: int, *, radius: int = 2
) -> dict[str, list[str]]:
    context = _pair_context(store, project_id, page_index, pair_index)
    primary_run = store.load_ocr_run(context.record.primary_run_id)
    pair = context.record.alignment.pairs[pair_index]
    if not pair.primary_line_indexes:
        return {"before": [], "after": []}
    first_idx = min(pair.primary_line_indexes)
    last_idx = max(pair.primary_line_indexes)
    before = [
        primary_run.lines[i].text
        for i in range(max(0, first_idx - radius), first_idx)
        if primary_run.lines[i].text.strip()
    ]
    after = [
        primary_run.lines[i].text
        for i in range(last_idx + 1, min(len(primary_run.lines), last_idx + 1 + radius))
        if primary_run.lines[i].text.strip()
    ]
    return {"before": before, "after": after}


def _pair_ocr_confidences(
    store: SQLiteStore, project_id: int, page_index: int, pair_index: int
) -> tuple[float | None, float | None]:
    context = _pair_context(store, project_id, page_index, pair_index)
    pair = context.record.alignment.pairs[pair_index]
    p_run = store.load_ocr_run(context.record.primary_run_id)
    s_run = store.load_ocr_run(context.record.secondary_run_id)
    p_confs: list[float] = []
    for i in pair.primary_line_indexes:
        if i < len(p_run.lines):
            ln = p_run.lines[i]
            if ln.confidence is not None:
                p_confs.append(float(ln.confidence))
            elif ln.tokens:
                tok_vals = [float(t.confidence) for t in ln.tokens if t.confidence is not None]
                if tok_vals:
                    p_confs.append(sum(tok_vals) / len(tok_vals))
    s_confs: list[float] = []
    for i in pair.secondary_line_indexes:
        if i < len(s_run.lines):
            ln = s_run.lines[i]
            if ln.confidence is not None:
                s_confs.append(float(ln.confidence))
            elif ln.tokens:
                tok_vals = [float(t.confidence) for t in ln.tokens if t.confidence is not None]
                if tok_vals:
                    s_confs.append(sum(tok_vals) / len(tok_vals))
    p_avg = (sum(p_confs) / len(p_confs)) if p_confs else None
    s_avg = (sum(s_confs) / len(s_confs)) if s_confs else None
    return p_avg, s_avg


def _encode_bounded_image(
    image: Image.Image, *, max_bytes: int, prefer_png: bool = True
) -> tuple[str, str, int]:
    """Encode an image within ``max_bytes`` using PNG first, then JPEG if needed."""

    if prefer_png:
        buf = io.BytesIO()
        image.save(buf, format="PNG", optimize=True)
        raw = buf.getvalue()
        if len(raw) <= max_bytes:
            return base64.b64encode(raw).decode("ascii"), "image/png", len(raw)

    for quality in (88, 75, 60):
        buf = io.BytesIO()
        image.save(buf, format="JPEG", quality=quality, optimize=True)
        raw = buf.getvalue()
        if len(raw) <= max_bytes:
            return base64.b64encode(raw).decode("ascii"), "image/jpeg", len(raw)

    # Last resort: downscale by 50% and encode JPEG.
    resized = image.resize(
        (max(1, image.width // 2), max(1, image.height // 2)),
        Image.Resampling.LANCZOS,
    )
    try:
        buf = io.BytesIO()
        resized.save(buf, format="JPEG", quality=65, optimize=True)
        raw = buf.getvalue()
        return base64.b64encode(raw).decode("ascii"), "image/jpeg", len(raw)
    finally:
        resized.close()


def build_visual_evidence(
    store: SQLiteStore,
    project_id: int,
    page_index: int,
    pair_index: int,
    *,
    view_mode: str = "tight_crop",
    store_root: Path | None = None,
    scale: int = 2,
    include_adjacent_pages: bool = False,
    max_bytes: int = _DEFAULT_MAX_IMAGE_BYTES,
) -> tuple[str, str, dict[str, Any]]:
    """Render real visual evidence from the original scan without modifying source files.

    Supported ``view_mode`` values:
    - ``tight_crop``: high-resolution crop of the exact conflict bounding box
    - ``expanded_context``: wider crop showing surrounding lines/margins visually
    - ``full_page``: size-bounded full-page preview with original box coordinates
    """

    if view_mode not in ("tight_crop", "expanded_context", "full_page"):
        raise VisualEvidenceError(
            "invalid_view_mode",
            f"unsupported view_mode {view_mode!r}; expected tight_crop, expanded_context, or full_page",
        )

    detail = review_detail(store, project_id, page_index, pair_index)
    box: BoundingBox | None = detail.source_box or detail.primary_box or detail.secondary_box
    if box is None and view_mode != "full_page":
        raise VisualEvidenceError(
            "missing_bbox",
            f"no bounding box geometry available for page {page_index} pair {pair_index}",
        )

    image_path = _resolve_page_image_path(
        store, project_id, page_index, detail.verification_id, store_root=store_root
    )

    try:
        with Image.open(image_path) as raw_img:
            rgb = raw_img.convert("RGB")
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise VisualEvidenceError(
            "image_corrupt",
            f"failed to decode scan image for page {page_index}: {exc}",
        ) from exc

    try:
        page_w, page_h = rgb.width, rgb.height
        px_meta: dict[str, int] | None = None
        if box is not None:
            tight_px = _pixel_box(box, page_w, page_h, _DEFAULT_CROP_PADDING)
            if tight_px.width <= 0 or tight_px.height <= 0:
                raise VisualEvidenceError(
                    "degenerate_bbox",
                    f"degenerate crop geometry for page {page_index} pair {pair_index}",
                )
            px_meta = {
                "x": tight_px.x,
                "y": tight_px.y,
                "width": tight_px.width,
                "height": tight_px.height,
            }
            # Always measure quality on the actual tight conflict region.
            tight_crop_img = rgb.crop(
                (tight_px.x, tight_px.y, tight_px.x + tight_px.width, tight_px.y + tight_px.height)
            )
            try:
                quality = assess_image_quality(tight_crop_img)
            finally:
                tight_crop_img.close()
        else:
            quality = assess_image_quality(rgb)

        if view_mode == "tight_crop":
            assert px_meta is not None
            out_img = rgb.crop(
                (
                    px_meta["x"],
                    px_meta["y"],
                    px_meta["x"] + px_meta["width"],
                    px_meta["y"] + px_meta["height"],
                )
            )
            max_edge = max(out_img.width, out_img.height)
            if scale > 1 and max_edge > 0:
                eff_scale = min(float(scale), _MAX_CROP_EDGE_PX / max_edge)
                if eff_scale > 1.0:
                    resized = out_img.resize(
                        (
                            max(1, round(out_img.width * eff_scale)),
                            max(1, round(out_img.height * eff_scale)),
                        ),
                        Image.Resampling.LANCZOS,
                    )
                    out_img.close()
                    out_img = resized
            prefer_png = True
        elif view_mode == "expanded_context":
            assert box is not None
            exp_x0 = max(0, int((box.x - _EXPANDED_PADDING_X) * page_w))
            exp_y0 = max(0, int((box.y - _EXPANDED_PADDING_Y) * page_h))
            exp_x1 = min(page_w, int((box.x + box.width + _EXPANDED_PADDING_X) * page_w))
            exp_y1 = min(page_h, int((box.y + box.height + _EXPANDED_PADDING_Y) * page_h))
            out_img = rgb.crop((exp_x0, exp_y0, max(exp_x0 + 1, exp_x1), max(exp_y0 + 1, exp_y1)))
            max_edge = max(out_img.width, out_img.height)
            if max_edge > _MAX_CROP_EDGE_PX:
                ratio = _MAX_CROP_EDGE_PX / max_edge
                resized = out_img.resize(
                    (max(1, round(out_img.width * ratio)), max(1, round(out_img.height * ratio))),
                    Image.Resampling.LANCZOS,
                )
                out_img.close()
                out_img = resized
            prefer_png = True
        else:
            out_img = rgb.copy()
            max_edge = max(out_img.width, out_img.height)
            if max_edge > _MAX_FULL_PAGE_EDGE_PX:
                ratio = _MAX_FULL_PAGE_EDGE_PX / max_edge
                resized = out_img.resize(
                    (max(1, round(out_img.width * ratio)), max(1, round(out_img.height * ratio))),
                    Image.Resampling.LANCZOS,
                )
                out_img.close()
                out_img = resized
            prefer_png = False

        try:
            encoded, mime_type, byte_size = _encode_bounded_image(
                out_img, max_bytes=max_bytes, prefer_png=prefer_png
            )
            out_w, out_h = out_img.width, out_img.height
        finally:
            out_img.close()
    finally:
        rgb.close()

    p_conf, s_conf = _pair_ocr_confidences(store, project_id, page_index, pair_index)
    neighbors = _neighbor_lines(store, project_id, page_index, pair_index, radius=2)
    adjacent = (
        _adjacent_page_context(store, project_id, page_index)
        if include_adjacent_pages or not neighbors["before"] or not neighbors["after"]
        else {"prev_page_tail": [], "next_page_head": []}
    )

    meta: dict[str, Any] = {
        "page_index": page_index,
        "pair_index": pair_index,
        "review_token": detail.review_token,
        "view_mode": view_mode,
        "mime_type": mime_type,
        "image_bytes": byte_size,
        "width": out_w,
        "height": out_h,
        "page_width": page_w,
        "page_height": page_h,
        "normalized_box": (
            None
            if box is None
            else {
                "x": round(box.x, 5),
                "y": round(box.y, 5),
                "width": round(box.width, 5),
                "height": round(box.height, 5),
            }
        ),
        "pixel_box": px_meta,
        "primary_text": detail.primary_text,
        "secondary_text": detail.secondary_text,
        "vlm_text": detail.vlm_text,
        "primary_ocr_confidence": None if p_conf is None else round(p_conf, 4),
        "secondary_ocr_confidence": None if s_conf is None else round(s_conf, 4),
        "risk_score": detail.score,
        "reasons": [r.value for r in detail.reasons],
        "conflicts": [
            {
                "kind": c.kind.value,
                "primary_text": c.primary_text,
                "secondary_text": c.secondary_text,
            }
            for c in detail.conflicts
        ],
        "context": neighbors,
        "adjacent_pages": adjacent,
        "image_quality": quality,
        "source_image_unmodified": True,
    }
    return encoded, mime_type, meta


# ----------------------------------------------------------------------
# Safe sample-verified repeated-pattern discovery & evaluation
# ----------------------------------------------------------------------


def select_diverse_pattern_samples(items: list[Any], *, sample_size: int = 5) -> list[Any]:
    """Select up to ``sample_size`` items spread across distinct pages and risk levels."""

    if len(items) <= sample_size:
        return list(items)
    ordered = sorted(items, key=lambda it: (it.page_index, it.pair_index))
    # Prefer one representative per distinct page first (uniformly spaced across pages).
    by_page: dict[int, list[Any]] = defaultdict(list)
    for it in ordered:
        by_page[it.page_index].append(it)
    page_keys = sorted(by_page)

    chosen: list[Any] = []
    chosen_keys: set[tuple[int, int]] = set()
    if len(page_keys) >= sample_size:
        step = (len(page_keys) - 1) / max(1, sample_size - 1)
        for i in range(sample_size):
            pg = page_keys[round(i * step)]
            # Pick the highest-risk item on that page.
            pick = max(by_page[pg], key=lambda it: (it.score, -it.pair_index))
            chosen.append(pick)
            chosen_keys.add((pick.page_index, pick.pair_index))
        return chosen

    for pg in page_keys:
        pick = max(by_page[pg], key=lambda it: (it.score, -it.pair_index))
        chosen.append(pick)
        chosen_keys.add((pick.page_index, pick.pair_index))

    remaining = [it for it in ordered if (it.page_index, it.pair_index) not in chosen_keys]
    remaining.sort(key=lambda it: (-it.score, it.page_index, it.pair_index))
    for it in remaining:
        if len(chosen) >= sample_size:
            break
        chosen.append(it)
    chosen.sort(key=lambda it: (it.page_index, it.pair_index))
    return chosen


def compute_pattern_verification_receipt(
    project_id: int,
    rule_key: str,
    choice: str,
    verified_coords: list[tuple[int, int]],
) -> str:
    """Deterministic receipt binding sample-verified visual checks to a bulk apply."""

    coord_str = ",".join(f"{p}:{idx}" for p, idx in sorted(set(verified_coords)))
    raw = f"sf-avae-v1|{project_id}|{rule_key}|{choice}|{coord_str}".encode()
    return hashlib.sha256(raw).hexdigest()[:24]


def evaluate_pattern_samples(
    store: SQLiteStore,
    project_id: int,
    *,
    kind: str,
    primary_text: str,
    secondary_text: str,
    target_choice: str,
    matching_items: list[Any],
    sample_verifications: list[dict[str, Any]],
    allow_outliers: bool = False,
) -> dict[str, Any]:
    """Evaluate per-sample visual verification verdicts before authorizing bulk apply.

    Blocks global bulk apply whenever:
    - Fewer than ``min(3, len(matching_items))`` distinct matching samples were inspected
    - Any sample verdict is marked ``context_dependent=True``
    - Any sample verdict disagrees with ``target_choice`` (unless ``allow_outliers=True``
      for non-context-sensitive punctuation/whitespace rules, in which case outliers are
      explicitly excluded)
    - Image quality failed on any inspected sample
    - Calibrated historical spot-check accuracy for ``kind`` prohibits bulk apply
    """

    rule_key = pattern_rule_key(kind, primary_text, secondary_text)
    context_sensitive = is_context_sensitive_pattern(kind, primary_text, secondary_text)
    calibrated = compute_calibrated_thresholds(store, project_id)
    policy = calibrated.get(kind) or calibrated["default"]

    matching_coords = {(it.page_index, it.pair_index) for it in matching_items}
    min_required_samples = min(3, len(matching_items))

    verified_coords: list[tuple[int, int]] = []
    consistent_samples: list[dict[str, Any]] = []
    divergent_samples: list[dict[str, Any]] = []
    context_dependent_samples: list[dict[str, Any]] = []
    poor_quality_samples: list[dict[str, Any]] = []
    invalid_samples: list[dict[str, Any]] = []

    seen_coords: set[tuple[int, int]] = set()
    for entry in sample_verifications:
        if not isinstance(entry, dict):
            invalid_samples.append({"error": "sample verdict must be an object"})
            continue
        try:
            pg = int(entry["page_index"])
            pr = int(entry["pair_index"])
            choice = str(entry["choice"])
        except (KeyError, TypeError, ValueError):
            invalid_samples.append(
                {"entry": entry, "error": "missing page_index/pair_index/choice"}
            )
            continue
        if (pg, pr) not in matching_coords:
            invalid_samples.append(
                {
                    "page_index": pg,
                    "pair_index": pr,
                    "error": "sample does not belong to this pattern",
                }
            )
            continue
        if (pg, pr) in seen_coords:
            continue
        seen_coords.add((pg, pr))
        verified_coords.append((pg, pr))

        is_ctx_dep = bool(entry.get("context_dependent", False))
        img_ok = bool(entry.get("image_quality_ok", True))
        sample_summary = {
            "page_index": pg,
            "pair_index": pr,
            "choice": choice,
            "confidence": entry.get("confidence"),
            "image_quality_ok": img_ok,
            "context_dependent": is_ctx_dep,
            "rationale": str(entry.get("rationale", "")),
        }
        if is_ctx_dep:
            context_dependent_samples.append(sample_summary)
        if not img_ok:
            poor_quality_samples.append(sample_summary)
        if choice == target_choice:
            consistent_samples.append(sample_summary)
        else:
            divergent_samples.append(sample_summary)

    block_reasons: list[str] = []
    excluded_coords: list[tuple[int, int]] = []

    if len(verified_coords) < min_required_samples:
        block_reasons.append(
            f"insufficient visual samples verified ({len(verified_coords)} < {min_required_samples} required)"
        )
    if not policy.pattern_bulk_allowed:
        block_reasons.append(
            f"historical spot-check accuracy for {kind!r} ({policy.accuracy}) prohibits bulk pattern apply"
        )
    if context_dependent_samples:
        block_reasons.append(
            f"{len(context_dependent_samples)} sample(s) flagged as context-dependent; "
            "global bulk apply is forbidden"
        )
    if poor_quality_samples:
        block_reasons.append(
            f"{len(poor_quality_samples)} sample(s) have degraded or unreadable scan quality"
        )
    if divergent_samples:
        if context_sensitive or not allow_outliers:
            block_reasons.append(
                f"cross-sample verdict divergence detected ({len(divergent_samples)} sample(s) "
                f"disagreed with target choice {target_choice!r}); degrading to item-by-item review"
            )
        else:
            # Non-context-sensitive rule with explicit outlier exclusion allowed only if
            # >= 80% of inspected samples agree.
            agreement_ratio = len(consistent_samples) / max(1, len(verified_coords))
            if agreement_ratio < 0.80:
                block_reasons.append(
                    f"sample agreement ratio {agreement_ratio:.2f} < 0.80 even with outlier exclusion"
                )
            else:
                excluded_coords = [(s["page_index"], s["pair_index"]) for s in divergent_samples]

    bulk_allowed = len(block_reasons) == 0
    receipt = (
        compute_pattern_verification_receipt(project_id, rule_key, target_choice, verified_coords)
        if bulk_allowed
        else None
    )

    return {
        "rule_key": rule_key,
        "kind": kind,
        "primary_text": primary_text,
        "secondary_text": secondary_text,
        "target_choice": target_choice,
        "context_sensitive": context_sensitive,
        "total_matching_items": len(matching_items),
        "min_required_samples": min_required_samples,
        "verified_sample_count": len(verified_coords),
        "consistent_count": len(consistent_samples),
        "divergent_count": len(divergent_samples),
        "context_dependent_count": len(context_dependent_samples),
        "poor_quality_count": len(poor_quality_samples),
        "bulk_allowed": bulk_allowed,
        "degrade_to": None if bulk_allowed else "item_by_item",
        "block_reasons": block_reasons,
        "excluded_outliers": [{"page_index": p, "pair_index": i} for p, i in excluded_coords],
        "divergent_samples": divergent_samples,
        "invalid_samples": invalid_samples,
        "verification_receipt": receipt,
        "calibrated_policy": policy.to_dict(),
    }


# ----------------------------------------------------------------------
# Stratified spot-checking & quality scorecard
# ----------------------------------------------------------------------


def _extract_tag(refs: tuple[str, ...], prefix: str) -> str | None:
    for ref in refs:
        if ref.startswith(prefix):
            val = ref[len(prefix) :].strip()
            if val:
                return val
    return None


def list_active_agent_decisions(store: SQLiteStore, project_id: int) -> list[dict[str, Any]]:
    """Collect active (non-rolled-back) MCP Agent decisions across the project."""

    pages = store.list_pages(project_id)
    batch_links = {
        int(row["decision_id"]): row
        for row in store.list_batch_decisions(project_id, include_rolled_back=False)
    }
    active_feedback_map = store.get_active_calibration_feedback_map(project_id)
    agent_decisions: list[dict[str, Any]] = []
    for page in pages:
        ver_id = latest_verification_id_or_none(store, project_id, page.page_index)
        if ver_id is None:
            continue
        latest_map = store.latest_decisions_for_verification(
            project_id, page.page_index, verification_id=ver_id
        )
        for pair_index, dec in latest_map.items():
            agent_name = _extract_tag(dec.evidence_refs, "mcp_agent:")
            if dec.actor != "vlm" or agent_name is None:
                continue
            link = batch_links.get(dec.id)
            model_name = (
                (link["model_name"] if link else "")
                or _extract_tag(dec.evidence_refs, "mcp_model:")
                or ""
            )
            tier = (
                (link["confidence_tier"] if link else "")
                or _extract_tag(dec.evidence_refs, "mcp_tier:")
                or "UNSPECIFIED"
            )
            conflict_kind = (
                (link["conflict_kind"] if link else "")
                or _extract_tag(dec.evidence_refs, "mcp_conflict:")
                or (dec.risk_reasons[0] if dec.risk_reasons else "unknown")
            )
            batch_id = (link["batch_id"] if link else None) or _extract_tag(
                dec.evidence_refs, "mcp_batch:"
            )
            rule_key = (link["rule_key"] if link else None) or _extract_tag(
                dec.evidence_refs, "mcp_pattern:"
            )
            conf_tag = _extract_tag(dec.evidence_refs, "mcp_conf:")
            reported_conf = float(conf_tag) if conf_tag is not None else None
            primary_text = ""
            secondary_text = ""
            try:
                detail = review_detail(store, project_id, page.page_index, pair_index)
                primary_text = detail.primary_text or ""
                secondary_text = detail.secondary_text or ""
            except Exception:
                logging.getLogger(__name__).debug(
                    "Skipping OCR text enrichment for page %s pair %s",
                    page.page_index,
                    pair_index,
                    exc_info=True,
                )
            p_conf, s_conf = _pair_ocr_confidences(store, project_id, page.page_index, pair_index)
            neighbors = _neighbor_lines(store, project_id, page.page_index, pair_index, radius=2)
            fb = active_feedback_map.get(dec.id)
            existing_feedback = (
                None
                if fb is None
                else {
                    "feedback_id": int(fb["id"]),
                    "human_verdict": str(fb["human_verdict"]),
                    "corrected_text": fb.get("corrected_text"),
                    "notes": str(fb.get("notes") or ""),
                    "created_at": str(fb.get("created_at") or ""),
                }
            )
            agent_decisions.append(
                {
                    "decision_id": dec.id,
                    "verification_id": ver_id,
                    "page_index": page.page_index,
                    "pair_index": pair_index,
                    "selected_text": dec.selected_text,
                    "primary_text": primary_text,
                    "secondary_text": secondary_text,
                    "primary_ocr_confidence": None if p_conf is None else round(p_conf, 4),
                    "secondary_ocr_confidence": None if s_conf is None else round(s_conf, 4),
                    "context_before": neighbors["before"],
                    "context_after": neighbors["after"],
                    "agent_name": agent_name,
                    "model_name": model_name,
                    "confidence_tier": tier,
                    "reported_confidence": reported_conf,
                    "conflict_kind": conflict_kind,
                    "batch_id": batch_id,
                    "rule_key": rule_key,
                    "risk_score": dec.risk_score,
                    "risk_reasons": list(dec.risk_reasons),
                    "created_at": dec.created_at,
                    "existing_feedback": existing_feedback,
                }
            )
    agent_decisions.sort(key=lambda d: (d["page_index"], d["pair_index"], d["decision_id"]))
    return agent_decisions


def build_decision_visual_evidence(
    store: SQLiteStore,
    project_id: int,
    decision_id: int,
    *,
    view_mode: str = "tight_crop",
    store_root: Path | None = None,
) -> dict[str, Any]:
    """Build verifiable visual & textual evidence for a specific Agent decision.

    Reuses ``build_visual_evidence()`` (and thereby ``review_detail()`` and
    ``verification_frame()``) without creating a parallel evidence pipeline.
    Returns structured image errors instead of hiding missing/corrupt scans.
    """

    target_dec = None
    target_page_idx: int | None = None
    latest_ver_id: int | None = None
    for page in store.list_pages(project_id):
        ver_id = latest_verification_id_or_none(store, project_id, page.page_index)
        if ver_id is None:
            continue
        ver = store.load_verification(ver_id)
        for pair_idx in range(len(ver.alignment.pairs)):
            for dec in store.list_decisions(project_id, page.page_index, pair_idx):
                if dec.id == decision_id:
                    target_dec = dec
                    target_page_idx = page.page_index
                    latest_ver_id = ver_id
                    break
            if target_dec is not None:
                break
        if target_dec is not None:
            break

    if target_dec is None or target_page_idx is None:
        raise ValueError(f"decision_id {decision_id} not found in project {project_id}")

    dec_ver_ref = _extract_tag(target_dec.evidence_refs, "verification_run:")
    dec_ver_id = int(dec_ver_ref) if dec_ver_ref and dec_ver_ref.isdigit() else None
    is_stale = dec_ver_id is not None and latest_ver_id is not None and dec_ver_id != latest_ver_id
    active_ids = {d["decision_id"] for d in list_active_agent_decisions(store, project_id)}
    is_active = decision_id in active_ids

    fb_map = store.get_active_calibration_feedback_map(project_id)
    fb = fb_map.get(decision_id)
    existing_feedback = (
        None
        if fb is None
        else {
            "feedback_id": int(fb["id"]),
            "human_verdict": str(fb["human_verdict"]),
            "corrected_text": fb.get("corrected_text"),
            "notes": str(fb.get("notes") or ""),
            "created_at": str(fb.get("created_at") or ""),
        }
    )

    agent_name = _extract_tag(target_dec.evidence_refs, "mcp_agent:") or target_dec.actor
    model_name = _extract_tag(target_dec.evidence_refs, "mcp_model:") or ""
    tier = _extract_tag(target_dec.evidence_refs, "mcp_tier:") or "UNSPECIFIED"
    conflict_kind = _extract_tag(target_dec.evidence_refs, "mcp_conflict:") or (
        target_dec.risk_reasons[0] if target_dec.risk_reasons else "unknown"
    )
    batch_id = _extract_tag(target_dec.evidence_refs, "mcp_batch:")
    rule_key = _extract_tag(target_dec.evidence_refs, "mcp_pattern:")
    conf_tag = _extract_tag(target_dec.evidence_refs, "mcp_conf:")
    reported_conf = float(conf_tag) if conf_tag is not None else None

    image_base64: str | None = None
    mime_type: str | None = None
    image_error_code: str | None = None
    image_error_message: str | None = None
    meta: dict[str, Any] = {}
    try:
        image_base64, mime_type, meta = build_visual_evidence(
            store,
            project_id,
            target_page_idx,
            target_dec.pair_index,
            view_mode=view_mode,
            store_root=store_root,
        )
    except VisualEvidenceError as exc:
        image_error_code = exc.code
        image_error_message = exc.message
        try:
            detail = review_detail(store, project_id, target_page_idx, target_dec.pair_index)
            p_conf, s_conf = _pair_ocr_confidences(
                store, project_id, target_page_idx, target_dec.pair_index
            )
            neighbors = _neighbor_lines(
                store, project_id, target_page_idx, target_dec.pair_index, radius=2
            )
            meta = {
                "primary_text": detail.primary_text,
                "secondary_text": detail.secondary_text,
                "vlm_text": detail.vlm_text,
                "primary_ocr_confidence": None if p_conf is None else round(p_conf, 4),
                "secondary_ocr_confidence": None if s_conf is None else round(s_conf, 4),
                "risk_score": detail.score,
                "reasons": [r.value for r in detail.reasons],
                "context": neighbors,
            }
        except Exception:  # noqa: BLE001 - still surface explicit image error
            meta = {}

    return {
        "decision_id": decision_id,
        "project_id": project_id,
        "page_index": target_page_idx,
        "pair_index": target_dec.pair_index,
        "verification_id": latest_ver_id,
        "decision_verification_id": dec_ver_id,
        "is_stale": is_stale,
        "is_active": is_active,
        "view_mode": view_mode,
        "selected_text": target_dec.selected_text,
        "primary_text": meta.get("primary_text", ""),
        "secondary_text": meta.get("secondary_text", ""),
        "vlm_text": meta.get("vlm_text"),
        "primary_ocr_confidence": meta.get("primary_ocr_confidence"),
        "secondary_ocr_confidence": meta.get("secondary_ocr_confidence"),
        "context": meta.get("context", {"before": [], "after": []}),
        "adjacent_pages": meta.get("adjacent_pages", {"prev_page_tail": [], "next_page_head": []}),
        "image_quality": meta.get("image_quality"),
        "image_base64": image_base64,
        "mime_type": mime_type,
        "width": meta.get("width"),
        "height": meta.get("height"),
        "image_error_code": image_error_code,
        "image_error_message": image_error_message,
        "agent_name": agent_name,
        "model_name": model_name,
        "confidence_tier": tier,
        "reported_confidence": reported_conf,
        "conflict_kind": conflict_kind,
        "batch_id": batch_id,
        "rule_key": rule_key,
        "risk_score": meta.get("risk_score", target_dec.risk_score),
        "risk_reasons": meta.get("reasons", list(target_dec.risk_reasons)),
        "existing_feedback": existing_feedback,
        "source_image_unmodified": True,
    }


def stratified_spot_check_sample(
    store: SQLiteStore,
    project_id: int,
    *,
    strategy: str = "stratified_all",
    sample_size: int = 15,
    seed: int = 42,
    filter_agent: str | None = None,
    filter_model: str | None = None,
    filter_batch_id: str | None = None,
    filter_conflict_kind: str | None = None,
) -> dict[str, Any]:
    """Select deterministic spot-check samples using random or stratified strategies."""

    valid_strategies = {
        "stratified_all",
        "random",
        "conflict_type",
        "agent_model",
        "confidence_tier",
        "batch_rule",
        "high_risk_pages",
    }
    if strategy not in valid_strategies:
        raise ValueError(f"unsupported spot-check strategy: {strategy!r}")

    pool = list_active_agent_decisions(store, project_id)
    if filter_agent:
        pool = [d for d in pool if d["agent_name"] == filter_agent]
    if filter_model:
        pool = [d for d in pool if d["model_name"] == filter_model]
    if filter_batch_id:
        pool = [d for d in pool if d["batch_id"] == filter_batch_id]
    if filter_conflict_kind:
        pool = [d for d in pool if d["conflict_kind"] == filter_conflict_kind]

    rng = random.Random(seed)
    target_n = max(1, min(int(sample_size), len(pool))) if pool else 0
    if target_n == 0:
        return {
            "project_id": project_id,
            "strategy": strategy,
            "seed": seed,
            "pool_size": 0,
            "sample_count": 0,
            "strata_counts": {},
            "samples": [],
        }

    if strategy == "random":
        chosen = rng.sample(pool, target_n)
        chosen.sort(key=lambda d: (d["page_index"], d["pair_index"]))
        return {
            "project_id": project_id,
            "strategy": strategy,
            "seed": seed,
            "pool_size": len(pool),
            "sample_count": len(chosen),
            "strata_counts": {"random": len(chosen)},
            "samples": chosen,
        }

    if strategy == "high_risk_pages":
        page_risk: dict[int, float] = defaultdict(float)
        for d in pool:
            page_risk[d["page_index"]] = max(
                page_risk[d["page_index"]], float(d["risk_score"] or 0.0)
            )
        ranked = sorted(
            pool,
            key=lambda d: (-page_risk[d["page_index"]], -(d["risk_score"] or 0.0), d["page_index"]),
        )
        chosen = ranked[:target_n]
        return {
            "project_id": project_id,
            "strategy": strategy,
            "seed": seed,
            "pool_size": len(pool),
            "sample_count": len(chosen),
            "strata_counts": {f"page_{d['page_index']}": 1 for d in chosen},
            "samples": chosen,
        }

    # Grouped round-robin stratified sampling.
    def _stratum_key(d: dict[str, Any]) -> str:
        if strategy == "conflict_type":
            return str(d["conflict_kind"] or "unknown")
        if strategy == "agent_model":
            return f"{d['agent_name']}:{d['model_name'] or 'default'}"
        if strategy == "confidence_tier":
            return str(d["confidence_tier"] or "UNSPECIFIED")
        if strategy == "batch_rule":
            return str(d["rule_key"] or d["batch_id"] or "single_item")
        # stratified_all: combine conflict_kind + confidence_tier + batch/single
        origin_kind = "pattern" if d["rule_key"] else "single"
        return f"{d['conflict_kind']}|{d['confidence_tier']}|{origin_kind}"

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in pool:
        groups[_stratum_key(item)].append(item)
    for items in groups.values():
        rng.shuffle(items)

    chosen = []
    strata_counts: Counter[str] = Counter()
    group_keys = sorted(groups)
    while len(chosen) < target_n:
        progressed = False
        for gk in group_keys:
            if len(chosen) >= target_n:
                break
            if groups[gk]:
                chosen.append(groups[gk].pop())
                strata_counts[gk] += 1
                progressed = True
        if not progressed:
            break

    chosen.sort(key=lambda d: (d["page_index"], d["pair_index"]))
    return {
        "project_id": project_id,
        "strategy": strategy,
        "seed": seed,
        "pool_size": len(pool),
        "sample_count": len(chosen),
        "strata_counts": dict(strata_counts),
        "samples": chosen,
    }


def compute_adjudication_scorecard(
    store: SQLiteStore, project_id: int, *, include_page_furniture: bool = False
) -> dict[str, Any]:
    """Compute comprehensive autonomous visual adjudication quality & coverage metrics."""

    remaining_queue = review_queue(store, project_id, include_page_furniture=include_page_furniture)
    agent_decisions = list_active_agent_decisions(store, project_id)
    feedback_rows = store.list_calibration_feedback(project_id, active_only=True)
    cross_rows = store.list_cross_verifications(project_id)
    calibrated = compute_calibrated_thresholds(store, project_id)

    # Count human overrides over prior MCP agent decisions and verified/unverified pages.
    human_override_count = 0
    verified_pages = 0
    unverified_pages = 0
    pages = store.list_pages(project_id)
    for page in pages:
        ver_id = latest_verification_id_or_none(store, project_id, page.page_index)
        if ver_id is None:
            unverified_pages += 1
            continue
        verified_pages += 1
        latest_map = store.latest_decisions_for_verification(
            project_id, page.page_index, verification_id=ver_id
        )
        for pair_index, dec in latest_map.items():
            if dec.actor != "human":
                continue
            history = store.list_decisions(project_id, page.page_index, pair_index)
            if any(
                h.actor == "vlm" and _extract_tag(h.evidence_refs, "mcp_agent:") is not None
                for h in history
                if h.id < dec.id
            ):
                human_override_count += 1

    auto_count = len(agent_decisions)
    total_scope = auto_count + len(remaining_queue) + human_override_count
    coverage = (auto_count / total_scope) if total_scope > 0 else 0.0

    spot_total = len(feedback_rows)
    spot_confirmed = sum(1 for r in feedback_rows if r["human_verdict"] == "confirmed")
    spot_corrected = sum(1 for r in feedback_rows if r["human_verdict"] == "corrected")
    spot_unresolvable = sum(1 for r in feedback_rows if r["human_verdict"] == "unresolvable")
    spot_effective = spot_confirmed + spot_corrected
    spot_accuracy = (spot_confirmed / spot_effective) if spot_effective > 0 else None

    def _group_accuracy(key_fn: Callable[[dict[str, Any]], str]) -> dict[str, dict[str, Any]]:
        buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in feedback_rows:
            buckets[key_fn(row)].append(row)
        out: dict[str, dict[str, Any]] = {}
        for k, rows in sorted(buckets.items()):
            conf_n = sum(1 for r in rows if r["human_verdict"] == "confirmed")
            corr_n = sum(1 for r in rows if r["human_verdict"] == "corrected")
            unres_n = sum(1 for r in rows if r["human_verdict"] == "unresolvable")
            eff_n = conf_n + corr_n
            out[k] = {
                "samples": len(rows),
                "effective_samples": eff_n,
                "confirmed": conf_n,
                "corrected": corr_n,
                "unresolvable": unres_n,
                "sufficient_data": eff_n >= 3,
                "accuracy": None if eff_n == 0 else round(conf_n / eff_n, 4),
            }
        return out

    # Link feedback rows to batch rules when available.
    decision_to_rule = {
        int(row["decision_id"]): (row["rule_key"] or row["batch_id"] or "single_item")
        for row in store.list_batch_decisions(project_id, include_rolled_back=True)
    }

    dual_agent_runs = [r for r in cross_rows if not r["degraded_single_agent"]]
    disagreed_runs = [r for r in dual_agent_runs if r["agreed"] == 0]
    disagreement_rate = (len(disagreed_runs) / len(dual_agent_runs)) if dual_agent_runs else None

    override_denom = auto_count + human_override_count
    human_override_rate = (human_override_count / override_denom) if override_denom > 0 else 0.0
    escalations_by_routing = store.count_active_escalations_by_routing(project_id)
    active_escalations_count = sum(escalations_by_routing.values())
    active_leases_count = len(store.list_active_leases(project_id))

    return {
        "project_id": project_id,
        "verified_pages": verified_pages,
        "unverified_pages": unverified_pages,
        "auto_adjudicated_count": auto_count,
        "remaining_human_queue": len(remaining_queue),
        "active_escalations_count": active_escalations_count,
        "escalations_by_routing": escalations_by_routing,
        "active_leases_count": active_leases_count,
        "auto_adjudication_coverage": round(coverage, 4),
        "spot_check_count": spot_total,
        "spot_check_effective_count": spot_effective,
        "spot_check_confirmed": spot_confirmed,
        "spot_check_corrected": spot_corrected,
        "spot_check_unresolvable": spot_unresolvable,
        "spot_check_sufficient_data": spot_effective >= 3,
        "spot_check_accuracy": None if spot_accuracy is None else round(spot_accuracy, 4),
        "accuracy_by_conflict_type": _group_accuracy(
            lambda r: str(r.get("conflict_kind") or "unknown")
        ),
        "accuracy_by_model": _group_accuracy(
            lambda r: f"{r.get('agent_name') or 'unknown'}:{r.get('model_name') or 'default'}"
        ),
        "accuracy_by_batch_rule": _group_accuracy(
            lambda r: str(decision_to_rule.get(int(r["decision_id"]), "single_item"))
        ),
        "cross_verification_total": len(cross_rows),
        "dual_agent_verifications": len(dual_agent_runs),
        "degraded_single_agent_verifications": len(cross_rows) - len(dual_agent_runs),
        "inter_agent_disagreement_rate": (
            None if disagreement_rate is None else round(disagreement_rate, 4)
        ),
        "human_override_count": human_override_count,
        "human_override_rate": round(human_override_rate, 4),
        "calibrated_thresholds": {k: v.to_dict() for k, v in calibrated.items()},
    }


# ----------------------------------------------------------------------
# Reproducible Ground-Truth visual adjudication benchmark
# ----------------------------------------------------------------------


def run_visual_adjudication_benchmark(
    store: SQLiteStore,
    project_id: int,
    *,
    ground_truth: dict[tuple[int, int], str],
    primary_agent_fn: Callable[[dict[str, Any]], dict[str, Any]],
    verifier_agent_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    store_root: Path | None = None,
) -> dict[str, Any]:
    """Run a reproducible Ground-Truth benchmark over real visual evidence and routing.

    ``primary_agent_fn`` receives real visual evidence metadata + image bytes info
    and returns ``{"choice": "primary"|"secondary"|"custom"|"unresolvable",
    "custom_text": ..., "confidence": float, "rationale": str}``.
    No accuracy claims are fabricated: every metric is computed directly against
    ``ground_truth``.
    """

    started = time.perf_counter()
    queued = review_queue(store, project_id, include_page_furniture=False)
    calibrated = compute_calibrated_thresholds(store, project_id)

    total_evaluated = 0
    auto_accepted = 0
    auto_correct = 0
    auto_wrong = 0
    cross_verified_accepted = 0
    cross_verified_correct = 0
    cross_verified_caught_disagreement = 0
    deferred_to_human = 0
    unresolvable_count = 0
    evidence_errors = 0

    for item in queued:
        key = (item.page_index, item.pair_index)
        if key not in ground_truth:
            continue
        total_evaluated += 1
        gt_text = ground_truth[key]

        try:
            _b64, _mime, meta = build_visual_evidence(
                store,
                project_id,
                item.page_index,
                item.pair_index,
                view_mode="tight_crop",
                store_root=store_root,
            )
            quality_status = str(meta["image_quality"]["status"])
        except VisualEvidenceError as exc:
            evidence_errors += 1
            unresolvable_count += 1
            meta = {"error_code": exc.code, "error": exc.message}
            quality_status = "blank_or_corrupt"
            continue

        conflict_kind = meta["conflicts"][0]["kind"] if meta.get("conflicts") else "default"
        verdict = primary_agent_fn(meta)
        choice = str(verdict.get("choice", "unresolvable"))
        reported_conf = verdict.get("confidence")
        unreadable = choice == "unresolvable"

        classification = classify_confidence_tier(
            reported_confidence=reported_conf,
            conflict_kind=conflict_kind,
            calibrated=calibrated,
            image_quality_status=quality_status,
            unreadable=unreadable,
            risk_score=item.score,
        )

        def _resolve_text(
            v: dict[str, Any],
            item_meta: dict[str, Any] = meta,
        ) -> str | None:
            c = str(v.get("choice", ""))
            if c == "primary":
                return item_meta.get("primary_text")
            if c == "secondary":
                return item_meta.get("secondary_text")
            if c == "custom":
                return v.get("custom_text")
            return None

        tier = classification["tier"]
        if tier == ConfidenceTier.UNRESOLVABLE.value:
            unresolvable_count += 1
        elif tier == ConfidenceTier.LOW_CONFIDENCE.value:
            deferred_to_human += 1
        elif tier == ConfidenceTier.HIGH_CONFIDENCE.value:
            chosen_text = _resolve_text(verdict)
            if chosen_text is None:
                deferred_to_human += 1
            else:
                auto_accepted += 1
                if chosen_text == gt_text:
                    auto_correct += 1
                else:
                    auto_wrong += 1
        elif tier == ConfidenceTier.MEDIUM_CONFIDENCE.value:
            if verifier_agent_fn is None:
                deferred_to_human += 1
            else:
                v2 = verifier_agent_fn(meta)
                t1 = _resolve_text(verdict)
                t2 = _resolve_text(v2)
                if t1 is not None and t1 == t2:
                    cross_verified_accepted += 1
                    if t1 == gt_text:
                        cross_verified_correct += 1
                    else:
                        auto_wrong += 1
                else:
                    cross_verified_caught_disagreement += 1
                    deferred_to_human += 1

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    total_autonomous = auto_accepted + cross_verified_accepted
    total_autonomous_correct = auto_correct + cross_verified_correct
    return {
        "project_id": project_id,
        "total_evaluated": total_evaluated,
        "autonomous_accepted": total_autonomous,
        "autonomous_coverage": round(total_autonomous / total_evaluated, 4)
        if total_evaluated
        else 0.0,
        "autonomous_accuracy": round(total_autonomous_correct / total_autonomous, 4)
        if total_autonomous
        else None,
        "false_auto_adjudication_rate": round(auto_wrong / total_evaluated, 4)
        if total_evaluated
        else 0.0,
        "high_confidence_accepted": auto_accepted,
        "cross_verified_accepted": cross_verified_accepted,
        "cross_verified_caught_disagreements": cross_verified_caught_disagreement,
        "deferred_to_human": deferred_to_human,
        "unresolvable_count": unresolvable_count,
        "evidence_errors": evidence_errors,
        "elapsed_ms": round(elapsed_ms, 2),
    }
