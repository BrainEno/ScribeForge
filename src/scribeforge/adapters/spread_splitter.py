"""Vectorized two-page spread gutter detector and page splitter.

Uses only Pillow and NumPy to detect the binding crease or vertical whitespace
gutter of a facing-page scan and split it into two clean single-page rasters
without clipping text near the spine.

Key safety guarantees:
- Portrait or near-square pages (aspect ratio < ``min_aspect_ratio``) are never
  split.
- Landscape illustrations or wide tables whose center band has dense horizontal
  strokes crossing the midpoint are rejected rather than sliced in half.
- Both dark binding-shadow gutters (common in thick book flatbed scans) and
  bright whitespace gutters (common in clean PDF two-up spreads) are detected.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

from scribeforge.adapters.image_preprocess import otsu_threshold
from scribeforge.domain.coordinate_transform import CoordinateTransform
from scribeforge.domain.spread import (
    GutterAnalysis,
    SplitPageRegion,
    SpreadSplitConfig,
    classify_spread_confidence,
    compute_split_regions,
)

_MAX_GUTTER_ANALYSIS_WIDTH = 1200


@dataclass(frozen=True, slots=True)
class SplitSpreadResult:
    """Output of splitting a candidate spread raster into logical page images."""

    analysis: GutterAnalysis
    regions: tuple[SplitPageRegion, ...]
    pages: tuple[Image.Image, ...]
    coordinate_transforms: tuple[CoordinateTransform, ...] = ()
    needs_manual_review: bool = False
    review_reasons: tuple[str, ...] = ()


def _smooth_1d(signal: np.ndarray, radius: int) -> np.ndarray:
    """Box-filter smoothing with edge padding so boundary peaks are unbiased."""

    if radius <= 0 or signal.size <= 2:
        return signal.astype(np.float64, copy=True)
    kernel_size = 2 * radius + 1
    padded = np.pad(signal.astype(np.float64), (radius, radius), mode="edge")
    cumsum = np.cumsum(np.insert(padded, 0, 0.0))
    return np.asarray(
        (cumsum[kernel_size:] - cumsum[:-kernel_size]) / float(kernel_size), dtype=np.float64
    )


def _compute_text_energy_profile(gray: np.ndarray) -> np.ndarray:
    """Vertical profile of horizontal text-stroke activity (Sobel-like |dI/dy|).

    Text lines create strong vertical intensity transitions (black ink rows
    alternating with white inter-line gaps), whereas a dark binding shadow is
    vertically smooth (low |dI/dy| even when dark!). This cleanly separates
    binding shadows from real text columns.
    """

    if gray.shape[0] < 3:
        return np.zeros(gray.shape[1], dtype=np.float64)
    dy = np.abs(np.diff(gray, axis=0))
    # Ignore extreme top/bottom 6% margins where scanner edges or folios sit.
    h = dy.shape[0]
    y0 = int(h * 0.06)
    y1 = max(y0 + 1, int(h * 0.94))
    return np.asarray(np.mean(dy[y0:y1, :], axis=0, dtype=np.float64), dtype=np.float64)


def _compute_luminance_profile(gray: np.ndarray) -> np.ndarray:
    """Mean luminance per column across the central 80% vertical band."""

    h = gray.shape[0]
    y0 = int(h * 0.10)
    y1 = max(y0 + 1, int(h * 0.90))
    return np.asarray(np.mean(gray[y0:y1, :], axis=0, dtype=np.float64), dtype=np.float64)


def _measure_half_balance(energy: np.ndarray, split_idx: int) -> float:
    """Measure whether both sides of ``split_idx`` carry meaningful text energy.

    A genuine two-page spread normally has ink on both halves (or at least a
    clear text block on one side and a clean page margin on the other).
    """

    left = float(np.mean(energy[: max(1, split_idx)]))
    right = float(np.mean(energy[min(energy.size - 1, split_idx) :]))
    peak = max(left, right, 1e-6)
    ratio = min(left, right) / peak
    # Smoothly reward balanced pages while not disqualifying a half-blank chapter end.
    return float(min(1.0, 0.35 + 0.65 * ratio))


def _estimate_gutter_width(valley_mask: np.ndarray, center_idx: int) -> int:
    """Measure contiguous low-energy gutter width around ``center_idx``."""

    n = valley_mask.size
    if n == 0 or not valley_mask[center_idx]:
        return 0
    left = center_idx
    while left > 0 and valley_mask[left - 1]:
        left -= 1
    right = center_idx
    while right + 1 < n and valley_mask[right + 1]:
        right += 1
    return right - left + 1


def analyze_spread_gutter(
    image: Image.Image,
    config: SpreadSplitConfig | None = None,
) -> GutterAnalysis:
    """Analyze a page raster to determine whether it is a two-page spread."""

    cfg = config or SpreadSplitConfig()
    orig_w, orig_h = image.size
    if orig_w <= 0 or orig_h <= 0:
        raise ValueError("image dimensions must be positive")
    aspect = orig_w / float(orig_h)

    if aspect < cfg.min_aspect_ratio:
        return GutterAnalysis(
            image_width=orig_w,
            image_height=orig_h,
            aspect_ratio=aspect,
            is_spread=False,
            split_x=orig_w // 2,
            split_ratio=0.5,
            gutter_width_px=0,
            gutter_score=0.0,
            shadow_depth=0.0,
            ink_valley_ratio=1.0,
            symmetry_score=0.0,
            confidence=classify_spread_confidence(0.0, is_spread=False),
            reasons=("aspect_ratio_below_spread_threshold",),
        )

    if orig_w < cfg.min_half_width_px * 2:
        return GutterAnalysis(
            image_width=orig_w,
            image_height=orig_h,
            aspect_ratio=aspect,
            is_spread=False,
            split_x=orig_w // 2,
            split_ratio=0.5,
            gutter_width_px=0,
            gutter_score=0.0,
            shadow_depth=0.0,
            ink_valley_ratio=1.0,
            symmetry_score=0.0,
            confidence=classify_spread_confidence(0.0, is_spread=False),
            reasons=("image_too_narrow_to_split",),
        )

    scale = 1.0
    work = image.convert("L")
    if orig_w > _MAX_GUTTER_ANALYSIS_WIDTH:
        scale = _MAX_GUTTER_ANALYSIS_WIDTH / float(orig_w)
        work = work.resize(
            (_MAX_GUTTER_ANALYSIS_WIDTH, max(64, round(orig_h * scale))),
            Image.Resampling.BILINEAR,
        )

    gray = np.asarray(work, dtype=np.float32)
    w = gray.shape[1]
    band_start = round(w * cfg.search_band_start)
    band_end = max(band_start + 1, round(w * cfg.search_band_end))

    # 1. Text-stroke energy valley (low in both bright whitespace & smooth dark spine shadows).
    raw_energy = _compute_text_energy_profile(gray)
    radius = max(2, round(w * 0.006))
    smooth_energy = _smooth_1d(raw_energy, radius)
    page_energy_ref = float(np.percentile(smooth_energy, 80))
    if page_energy_ref < 0.5:
        # Blank or nearly blank spread: cannot reliably detect a gutter.
        return GutterAnalysis(
            image_width=orig_w,
            image_height=orig_h,
            aspect_ratio=aspect,
            is_spread=False,
            split_x=orig_w // 2,
            split_ratio=0.5,
            gutter_width_px=0,
            gutter_score=0.0,
            shadow_depth=0.0,
            ink_valley_ratio=1.0,
            symmetry_score=0.0,
            confidence=classify_spread_confidence(0.0, is_spread=False),
            reasons=("insufficient_text_energy",),
        )

    norm_energy = np.clip(smooth_energy / max(page_energy_ref, 1e-6), 0.0, 2.0)

    # 2. Luminance profile for binding shadow detection.
    lum = _smooth_1d(_compute_luminance_profile(gray), radius)
    paper_lum = float(np.percentile(lum, 85))
    # Dark shadow depth: how much darker than paper luminance each column is.
    shadow_curve = np.clip((paper_lum - lum) / max(paper_lum, 1.0), 0.0, 1.0)

    # 3. Binary ink density per column to reject splitting right through dense ink strokes.
    thresh = otsu_threshold(gray)
    ink_mask = gray <= float(thresh)
    h_img = gray.shape[0]
    y0 = int(h_img * 0.08)
    y1 = max(y0 + 1, int(h_img * 0.92))
    ink_density = _smooth_1d(ink_mask[y0:y1, :].mean(axis=0, dtype=np.float64), max(1, radius // 2))

    # 4. Combine evidence inside the center search band.
    xs = np.arange(band_start, band_end, dtype=np.float64)
    center_prior = 1.0 - np.abs((xs / float(w)) - 0.5) / 0.25
    center_prior = np.clip(center_prior, 0.2, 1.0)

    band_energy = norm_energy[band_start:band_end]
    valley_score = np.clip(1.0 - band_energy, 0.0, 1.0)
    band_shadow = shadow_curve[band_start:band_end]
    band_ink = ink_density[band_start:band_end]

    # A clean whitespace gutter has very low energy AND very low ink density.
    whitespace_gutter = valley_score * np.clip(1.0 - band_ink * 4.0, 0.0, 1.0)
    # A dark binding-shadow gutter has low text-stroke energy AND noticeable shadow depth.
    shadow_gutter = valley_score * np.clip(band_shadow * 2.4, 0.0, 1.0)

    combined = np.maximum(whitespace_gutter, shadow_gutter * 1.05) * (0.75 + 0.25 * center_prior)
    best_rel = int(np.argmax(combined))
    best_x_work = band_start + best_rel
    best_score = float(combined[best_rel])

    # Guard: verify the valley is genuinely quieter than flanking text regions.
    best_valley_ratio = float(norm_energy[best_x_work])
    best_shadow = float(shadow_curve[best_x_work])
    symmetry = _measure_half_balance(smooth_energy, best_x_work)

    # Measure contiguous gutter width (columns with low text-stroke energy).
    valley_mask = norm_energy <= max(0.30, best_valley_ratio + 0.15)
    gutter_w_work = _estimate_gutter_width(valley_mask, best_x_work)
    gutter_w_orig = round(gutter_w_work / scale)
    split_x_orig = round(best_x_work / scale)
    split_ratio = split_x_orig / float(orig_w)

    # Compute final calibrated score incorporating aspect-ratio prior & half balance.
    aspect_bonus = min(0.18, max(0.0, (aspect - cfg.min_aspect_ratio) * 0.45))
    final_score = float(min(1.0, (best_score * 0.88 + aspect_bonus) * (0.65 + 0.35 * symmetry)))

    reasons: list[str] = []
    if best_valley_ratio <= 0.25:
        reasons.append("clear_low_energy_gutter_valley")
    if best_shadow >= 0.18:
        reasons.append("binding_shadow_detected")
    if gutter_w_orig >= max(8, int(orig_w * 0.01)):
        reasons.append("contiguous_gutter_band")
    if not cfg.allow_asymmetric_gutter and abs(split_ratio - 0.5) > 0.04:
        reasons.append("gutter_too_asymmetric")
        final_score *= 0.5

    min_bright_gutter_px = max(24, round(orig_w * 0.028))
    narrow_interword_gap_guard = (gutter_w_orig < min_bright_gutter_px) and (best_shadow < 0.14)
    continuous_ink_guard = (
        best_valley_ratio >= 0.42 and best_shadow < 0.14
    ) or narrow_interword_gap_guard
    if continuous_ink_guard:
        reasons.append("continuous_text_across_center")
    is_spread = (not continuous_ink_guard) and (
        final_score >= cfg.min_gutter_score
        and best_valley_ratio <= 0.55
        and split_x_orig >= cfg.min_half_width_px
        and (orig_w - split_x_orig) >= cfg.min_half_width_px
    )
    if not is_spread:
        reasons.append("below_split_confidence_threshold")

    return GutterAnalysis(
        image_width=orig_w,
        image_height=orig_h,
        aspect_ratio=aspect,
        is_spread=is_spread,
        split_x=split_x_orig,
        split_ratio=split_ratio,
        gutter_width_px=gutter_w_orig,
        gutter_score=final_score,
        shadow_depth=best_shadow,
        ink_valley_ratio=best_valley_ratio,
        symmetry_score=symmetry,
        confidence=classify_spread_confidence(final_score, is_spread=is_spread),
        reasons=tuple(reasons),
    )


def _detect_spanning_bridge_ratio(gray: np.ndarray, split_x: int) -> float:
    h, w = gray.shape
    if w < 20 or h < 20:
        return 0.0
    band_half = max(3, min(14, w // 40))
    x0 = max(0, split_x - band_half)
    x1 = min(w, split_x + band_half + 1)
    strip = gray[int(h * 0.10) : max(int(h * 0.10) + 1, int(h * 0.90)), x0:x1]
    if strip.size == 0:
        return 0.0
    paper_p90 = float(np.percentile(gray, 90))
    dark_thresh = max(40.0, paper_p90 - 45.0)
    dark_mask = strip < dark_thresh
    row_crossing = np.mean(dark_mask, axis=1) >= 0.72
    return float(np.mean(row_crossing))


def _evaluate_split_review_flags(
    image: Image.Image,
    analysis: GutterAnalysis,
) -> tuple[bool, tuple[str, ...]]:
    reasons: list[str] = []
    gray = np.asarray(image.convert("L"), dtype=np.float64)
    if analysis.is_spread:
        if analysis.gutter_width_px < max(10, int(analysis.image_width * 0.015)):
            reasons.append("ultra_narrow_gutter")
        if abs(analysis.split_ratio - 0.5) > 0.08:
            reasons.append("asymmetric_two_page_spread")
        if analysis.symmetry_score < 0.35:
            reasons.append("single_side_dominant_content")
        if _detect_spanning_bridge_ratio(gray, analysis.split_x) >= 0.12:
            reasons.append("possible_spanning_illustration_or_table")
        if analysis.gutter_score < 0.65:
            reasons.append("low_split_confidence")
    elif analysis.aspect_ratio >= 1.35 and analysis.gutter_score >= 0.42:
        reasons.append("ambiguous_landscape_spread_candidate")
    return (len(reasons) > 0, tuple(reasons))


def split_spread_image(
    image: Image.Image,
    config: SpreadSplitConfig | None = None,
) -> SplitSpreadResult:
    """Detect whether ``image`` is a facing-page spread and split it if so.

    Returns a :class:`SplitSpreadResult` containing the analysis, exact pixel
    crop regions (in logical reading order), and cropped Pillow images.
    If ``image`` is a single page, returns a single-element tuple containing a
    copy of ``image``.
    """

    cfg = config or SpreadSplitConfig()
    analysis = analyze_spread_gutter(image, cfg)
    regions = compute_split_regions(analysis, cfg)
    orig_w, orig_h = image.size
    pages = tuple(image.crop((r.x0, r.y0, r.x1, r.y1)).copy() for r in regions)
    transforms = tuple(
        CoordinateTransform(
            stage="spread_split",
            src_width=orig_w,
            src_height=orig_h,
            dst_width=r.x1 - r.x0,
            dst_height=r.y1 - r.y0,
            offset_x=float(r.x0),
            offset_y=float(r.y0),
        )
        for r in regions
    )
    needs_review, review_reasons = _evaluate_split_review_flags(image, analysis)
    return SplitSpreadResult(
        analysis=analysis,
        regions=regions,
        pages=pages,
        coordinate_transforms=transforms,
        needs_manual_review=needs_review,
        review_reasons=review_reasons,
    )
