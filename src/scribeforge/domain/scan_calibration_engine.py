"""Multi-page adaptive scan calibration engine for aged and scanned books.

Samples representative pages across a book (start, middle, end, or explicit
indices), runs real restoration presets from ``scribeforge.adapters.restoration``
on each sampled page, measures before/after image telemetry (overall quality,
contrast, illumination uniformity, yellowing, bleed-through risk, noise, and
stroke-preservation safety), selects the optimal preset, and optionally
persists the winning profile into ``CommercialEditorialStore``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from scribeforge.adapters.restoration import (
    RestorationPreset,
    ScanQualityReport,
    assess_scan_quality,
    preset_restoration_config,
    restore_old_scan,
)
from scribeforge.storage.commercial_store import (
    CommercialEditorialStore,
    ScanCalibrationProfileRecord,
)

_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".tif", ".tiff", ".webp", ".bmp"})


@dataclass(frozen=True, slots=True)
class PresetEvaluationMetric:
    """Aggregated calibration metrics for one candidate restoration preset."""

    preset_id: str
    sample_count: int
    readiness_before: float
    readiness_after: float
    readiness_delta: float
    contrast_before: float
    contrast_after: float
    uniformity_before: float
    uniformity_after: float
    bleed_risk_before: float
    bleed_risk_after: float
    yellowing_before: float
    yellowing_after: float
    stroke_preservation_ratio: float
    specks_removed_total: int
    composite_rank_score: float
    parameters: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "preset_id": self.preset_id,
            "sample_count": self.sample_count,
            "readiness_before": round(self.readiness_before, 2),
            "readiness_after": round(self.readiness_after, 2),
            "readiness_delta": round(self.readiness_delta, 2),
            "contrast_before": round(self.contrast_before, 2),
            "contrast_after": round(self.contrast_after, 2),
            "uniformity_before": round(self.uniformity_before, 2),
            "uniformity_after": round(self.uniformity_after, 2),
            "bleed_risk_before": round(self.bleed_risk_before, 3),
            "bleed_risk_after": round(self.bleed_risk_after, 3),
            "yellowing_before": round(self.yellowing_before, 3),
            "yellowing_after": round(self.yellowing_after, 3),
            "stroke_preservation_ratio": round(self.stroke_preservation_ratio, 3),
            "specks_removed_total": self.specks_removed_total,
            "composite_rank_score": round(self.composite_rank_score, 2),
            "parameters": dict(self.parameters),
        }


@dataclass(frozen=True, slots=True)
class ScanCalibrationResult:
    """Full adaptive calibration report for a book scan collection."""

    sample_pages: tuple[int, ...]
    sample_paths: tuple[str, ...]
    winning_preset_id: str
    winning_parameters: dict[str, Any]
    readiness_before: float
    readiness_after: float
    candidates: tuple[PresetEvaluationMetric, ...]
    persisted_profile: ScanCalibrationProfileRecord | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sample_pages": list(self.sample_pages),
            "sample_paths": list(self.sample_paths),
            "winning_preset_id": self.winning_preset_id,
            "winning_parameters": dict(self.winning_parameters),
            "readiness_before": round(self.readiness_before, 2),
            "readiness_after": round(self.readiness_after, 2),
            "readiness_delta": round(self.readiness_after - self.readiness_before, 2),
            "candidates": [c.to_dict() for c in self.candidates],
            "persisted_profile": (
                self.persisted_profile.to_dict() if self.persisted_profile is not None else None
            ),
        }


def select_representative_indices(total_pages: int, max_samples: int = 5) -> tuple[int, ...]:
    """Select evenly spaced representative page indices across a book."""
    if total_pages <= 0:
        return ()
    cap = max(1, min(total_pages, max_samples))
    if cap == total_pages:
        return tuple(range(total_pages))
    if cap == 1:
        return (total_pages // 2,)
    step = (total_pages - 1) / (cap - 1)
    indices = [round(i * step) for i in range(cap)]
    return tuple(dict.fromkeys(indices))


def collect_calibration_images(
    target_path: Path,
    *,
    max_samples: int = 5,
) -> tuple[list[tuple[int, str, Image.Image]], list[int]]:
    """Load sampled PIL images from a single image file, directory, or PDF."""
    path = Path(target_path)
    if not path.exists():
        raise FileNotFoundError(f"calibration target not found: {path}")

    loaded: list[tuple[int, str, Image.Image]] = []
    if path.is_file() and path.suffix.lower() == ".pdf":
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(path))
        try:
            total = len(pdf)
            indices = list(select_representative_indices(total, max_samples=max_samples))
            for idx in indices:
                page = pdf[idx]
                bitmap = page.render(scale=1.5)
                pil_img = bitmap.to_pil().convert("RGB")
                loaded.append((idx, f"{path.name}#page={idx + 1}", pil_img))
        finally:
            pdf.close()
        return loaded, [idx for idx, _, _ in loaded]

    if path.is_file():
        if path.suffix.lower() not in _IMAGE_EXTENSIONS:
            raise ValueError(f"unsupported calibration image format: {path.suffix}")
        with Image.open(path) as img:
            loaded.append((0, str(path), img.convert("RGB")))
        return loaded, [0]

    image_files = sorted(
        p for p in path.iterdir() if p.is_file() and p.suffix.lower() in _IMAGE_EXTENSIONS
    )
    if not image_files:
        raise ValueError(f"no supported scan images found in directory: {path}")
    indices = list(select_representative_indices(len(image_files), max_samples=max_samples))
    for idx in indices:
        img_path = image_files[idx]
        with Image.open(img_path) as img:
            loaded.append((idx, str(img_path), img.convert("RGB")))
    return loaded, indices


def _estimate_stroke_preservation(before_img: Image.Image, after_img: Image.Image) -> float:
    """Estimate fraction of dark foreground ink strokes retained after restoration.

    Protects thin CJK strokes and punctuation from aggressive binarization or
    over-bleed attenuation: ratios near 1.0 (0.75–1.05) indicate safe retention,
    whereas sharp drops below 0.55 signal dangerous stroke erosion.
    """
    b_gray = np.asarray(before_img.convert("L"), dtype=np.float32)
    a_gray = np.asarray(after_img.convert("L"), dtype=np.float32)

    # Compare ink density (pixels darker than adaptive background threshold)
    b_thresh = float(np.percentile(b_gray, 20)) * 0.85
    a_thresh = float(np.percentile(a_gray, 20)) * 0.85
    b_ink = float(np.mean(b_gray < max(40.0, min(180.0, b_thresh))))
    a_ink = float(np.mean(a_gray < max(40.0, min(180.0, a_thresh))))

    if b_ink <= 1e-5:
        return 1.0
    ratio = a_ink / b_ink
    return float(max(0.0, min(1.5, ratio)))


def _config_to_serializable_dict(preset: RestorationPreset) -> dict[str, Any]:
    cfg = preset_restoration_config(preset)
    raw = asdict(cfg)
    result: dict[str, Any] = {}
    for k, v in raw.items():
        if hasattr(v, "value"):
            result[k] = v.value
        else:
            result[k] = v
    return result


def _quality_to_dict(q: ScanQualityReport) -> dict[str, Any]:
    return {
        "overall_score": round(q.overall_score, 2),
        "contrast_score": round(q.contrast_score, 2),
        "sharpness_score": round(q.sharpness_score, 2),
        "illumination_uniformity": round(q.illumination_uniformity, 2),
        "bleed_through_risk": round(q.bleed_through_risk, 3),
        "noise_level": round(q.noise_level, 3),
        "yellowing_index": round(q.yellowing_index, 3),
        "dark_border_ratio": round(q.dark_border_ratio, 3),
        "color_stamp_ratio": round(q.color_stamp_ratio, 3),
    }


def calibrate_scan_presets(
    target_path: Path,
    *,
    max_samples: int = 5,
    presets: Sequence[RestorationPreset] | None = None,
    store: CommercialEditorialStore | None = None,
    project_id: int | None = None,
    profile_name: str | None = None,
) -> ScanCalibrationResult:
    """Evaluate candidate restoration presets on real sampled pages and rank them."""
    samples, sample_indices = collect_calibration_images(
        target_path,
        max_samples=max_samples,
    )
    candidate_presets = list(presets) if presets is not None else list(RestorationPreset)
    if not candidate_presets:
        raise ValueError("at least one RestorationPreset must be provided")

    # Baseline before-metrics across sampled pages
    baseline_reports = [assess_scan_quality(img) for _, _, img in samples]
    n = len(samples)

    evaluations: list[PresetEvaluationMetric] = []
    for preset in candidate_presets:
        cfg = preset_restoration_config(preset)
        after_reports: list[ScanQualityReport] = []
        stroke_ratios: list[float] = []
        specks_total = 0

        for (_, _, img), base_q in zip(samples, baseline_reports, strict=True):
            outcome = restore_old_scan(img, config=cfg)
            after_reports.append(outcome.quality_after)
            stroke_ratios.append(_estimate_stroke_preservation(img, outcome.image))
            specks_total += outcome.specks_removed
            _ = base_q

        r_before = sum(q.overall_score for q in baseline_reports) / n
        r_after = sum(q.overall_score for q in after_reports) / n
        c_before = sum(q.contrast_score for q in baseline_reports) / n
        c_after = sum(q.contrast_score for q in after_reports) / n
        u_before = sum(q.illumination_uniformity for q in baseline_reports) / n
        u_after = sum(q.illumination_uniformity for q in after_reports) / n
        b_before = sum(q.bleed_through_risk for q in baseline_reports) / n
        b_after = sum(q.bleed_through_risk for q in after_reports) / n
        y_before = sum(q.yellowing_index for q in baseline_reports) / n
        y_after = sum(q.yellowing_index for q in after_reports) / n
        stroke_avg = sum(stroke_ratios) / n

        # Penalize aggressive stroke erosion (< 0.65) or heavy ink bloat (> 1.35)
        stroke_penalty = 0.0
        if stroke_avg < 0.65:
            stroke_penalty = (0.65 - stroke_avg) * 45.0
        elif stroke_avg > 1.35:
            stroke_penalty = (stroke_avg - 1.35) * 20.0

        composite = (
            r_after
            + 0.25 * (r_after - r_before)
            + 6.0 * max(0.0, b_before - b_after)
            - stroke_penalty
        )

        evaluations.append(
            PresetEvaluationMetric(
                preset_id=preset.value,
                sample_count=n,
                readiness_before=r_before,
                readiness_after=r_after,
                readiness_delta=r_after - r_before,
                contrast_before=c_before,
                contrast_after=c_after,
                uniformity_before=u_before,
                uniformity_after=u_after,
                bleed_risk_before=b_before,
                bleed_risk_after=b_after,
                yellowing_before=y_before,
                yellowing_after=y_after,
                stroke_preservation_ratio=stroke_avg,
                specks_removed_total=specks_total,
                composite_rank_score=composite,
                parameters=_config_to_serializable_dict(preset),
            )
        )

    ranked = sorted(evaluations, key=lambda e: e.composite_rank_score, reverse=True)
    winner = ranked[0]

    persisted: ScanCalibrationProfileRecord | None = None
    if store is not None and project_id is not None:
        store.initialize()
        before_agg = {
            "overall_score": round(winner.readiness_before, 2),
            "contrast_score": round(winner.contrast_before, 2),
            "illumination_uniformity": round(winner.uniformity_before, 2),
            "bleed_through_risk": round(winner.bleed_risk_before, 3),
            "yellowing_index": round(winner.yellowing_before, 3),
        }
        after_agg = {
            "overall_score": round(winner.readiness_after, 2),
            "contrast_score": round(winner.contrast_after, 2),
            "illumination_uniformity": round(winner.uniformity_after, 2),
            "bleed_through_risk": round(winner.bleed_risk_after, 3),
            "yellowing_index": round(winner.yellowing_after, 3),
            "stroke_preservation_ratio": round(winner.stroke_preservation_ratio, 3),
            "specks_removed_total": winner.specks_removed_total,
        }
        persisted = store.save_calibration_profile(
            project_id,
            profile_name=profile_name or f"Auto-Calibrated ({winner.preset_id})",
            preset_id=winner.preset_id,
            sample_pages=sample_indices,
            parameters=winner.parameters,
            before_metrics=before_agg,
            after_metrics=after_agg,
            readiness_before=winner.readiness_before,
            readiness_after=winner.readiness_after,
            activate=True,
        )

    return ScanCalibrationResult(
        sample_pages=tuple(sample_indices),
        sample_paths=tuple(p for _, p, _ in samples),
        winning_preset_id=winner.preset_id,
        winning_parameters=dict(winner.parameters),
        readiness_before=winner.readiness_before,
        readiness_after=winner.readiness_after,
        candidates=tuple(ranked),
        persisted_profile=persisted,
    )


__all__ = [
    "PresetEvaluationMetric",
    "ScanCalibrationResult",
    "calibrate_scan_presets",
    "collect_calibration_images",
    "select_representative_indices",
]
