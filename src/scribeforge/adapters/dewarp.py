"""Spine-curve baseline tracking and polynomial dewarping for scanned books.

Thick bound books scanned on a flatbed or photographed with a camera exhibit
non-linear baseline curvature near the inner spine gutter: text lines bend
upward or downward as they approach the binding crease, causing OCR line
detectors to split sentences in half or miss characters near the spine.

This module implements a classical, deterministic, pure NumPy + Pillow
baseline-curve estimator and vectorized bilinear vertical dewarper:

1. Slices the page into vertical strips and computes each strip's horizontal
   ink projection profile.
2. Uses normalized cross-correlation between neighboring strips (anchored at
   the flat outer/center reference strip) to track the exact vertical shift
   ``dy(x)`` of the text lines across the page width.
3. Fits a smooth degree-2 or degree-3 polynomial to the reliable strip shifts
   and evaluates whether genuine curvature exceeds ``min_curve_px``.
4. Leaves flat pages bit-for-bit untouched; when curved, applies a vectorized
   bilinear vertical warp with paper-tone edge fill.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import Image

from scribeforge.adapters.image_preprocess import otsu_threshold
from scribeforge.domain.coordinate_transform import CoordinateTransform


@dataclass(frozen=True, slots=True)
class DewarpConfig:
    """Conservative parameters for spine-curve baseline dewarping."""

    num_strips: int = 12
    max_shift_ratio: float = 0.045
    min_curve_px: float = 3.0
    max_curve_px: float = 48.0
    polynomial_degree: int = 2
    min_strip_correlation: float = 0.35

    def __post_init__(self) -> None:
        if self.num_strips < 5 or self.num_strips > 32:
            raise ValueError("num_strips must be in [5, 32]")
        if not (0.005 <= self.max_shift_ratio <= 0.15):
            raise ValueError("max_shift_ratio must be in [0.005, 0.15]")
        if self.min_curve_px <= 0.0:
            raise ValueError("min_curve_px must be positive")
        if self.max_curve_px < self.min_curve_px:
            raise ValueError("max_curve_px must be >= min_curve_px")
        if self.polynomial_degree not in (2, 3):
            raise ValueError("polynomial_degree must be 2 or 3")
        if not (0.0 <= self.min_strip_correlation <= 1.0):
            raise ValueError("min_strip_correlation must be in [0.0, 1.0]")


@dataclass(frozen=True, slots=True)
class SpineCurveEstimate:
    """Measured vertical baseline curvature across a scanned page."""

    image_width: int
    image_height: int
    should_dewarp: bool
    max_displacement_px: float
    mean_correlation: float
    poly_coeffs: tuple[float, ...]
    strip_centers_norm: tuple[float, ...]
    strip_shifts_px: tuple[float, ...]
    reason: str

    def evaluate_shift(self, x_norm: np.ndarray) -> np.ndarray:
        """Evaluate fitted vertical displacement ``dy(x_norm)`` in pixels."""

        if not self.poly_coeffs:
            return np.zeros_like(x_norm, dtype=np.float64)
        return np.asarray(
            np.polyval(np.asarray(self.poly_coeffs, dtype=np.float64), x_norm), dtype=np.float64
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "image_width": self.image_width,
            "image_height": self.image_height,
            "should_dewarp": self.should_dewarp,
            "max_displacement_px": round(self.max_displacement_px, 3),
            "mean_correlation": round(self.mean_correlation, 4),
            "poly_coeffs": [round(c, 5) for c in self.poly_coeffs],
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class DewarpResult:
    """Output of applying spine-curve dewarping to a page image."""

    image: Image.Image
    estimate: SpineCurveEstimate
    applied: bool
    fallback_applied: bool = False
    fallback_reason: str = ""
    distortion_score: float = 0.0
    alignment_before: float = 0.0
    alignment_after: float = 0.0
    alignment_delta: float = 0.0
    coordinate_transform: CoordinateTransform | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied": self.applied,
            "fallback_applied": self.fallback_applied,
            "fallback_reason": self.fallback_reason,
            "distortion_score": round(self.distortion_score, 4),
            "alignment_before": round(self.alignment_before, 4),
            "alignment_after": round(self.alignment_after, 4),
            "alignment_delta": round(self.alignment_delta, 4),
            "estimate": self.estimate.to_dict(),
            "coordinate_transform": (
                self.coordinate_transform.to_dict()
                if self.coordinate_transform is not None
                else None
            ),
        }


def _best_vertical_shift(
    ref_profile: np.ndarray,
    target_profile: np.ndarray,
    max_shift: int,
) -> tuple[float, float]:
    """Find integer + parabolic sub-pixel vertical shift maximizing NCC.

    Returns ``(shift_px, peak_correlation)`` where positive ``shift_px`` means
    ``target_profile`` is shifted downward relative to ``ref_profile``.
    """

    n = ref_profile.size
    if n < 20 or max_shift <= 0:
        return 0.0, 0.0

    a = ref_profile - float(np.mean(ref_profile))
    b = target_profile - float(np.mean(target_profile))
    norm_a = float(np.linalg.norm(a))
    norm_b = float(np.linalg.norm(b))
    if norm_a < 1e-6 or norm_b < 1e-6:
        return 0.0, 0.0

    best_shift = 0
    best_corr = -1.0
    scores: dict[int, float] = {}

    for lag in range(-max_shift, max_shift + 1):
        if lag >= 0:
            va = a[: n - lag]
            vb = b[lag:]
        else:
            va = a[-lag:]
            vb = b[: n + lag]
        denom = float(np.linalg.norm(va) * np.linalg.norm(vb))
        corr = float(np.dot(va, vb) / denom) if denom > 1e-6 else 0.0
        scores[lag] = corr
        if corr > best_corr:
            best_corr = corr
            best_shift = lag

    # Parabolic sub-pixel refinement around the integer peak.
    if (best_shift - 1) in scores and (best_shift + 1) in scores:
        y_l = scores[best_shift - 1]
        y_c = scores[best_shift]
        y_r = scores[best_shift + 1]
        denom = 2.0 * (y_l - 2.0 * y_c + y_r)
        if abs(denom) > 1e-9:
            delta = float(np.clip((y_l - y_r) / denom, -0.5, 0.5))
            return float(best_shift) + delta, best_corr
    return float(best_shift), best_corr


def estimate_spine_curve(
    image: Image.Image,
    config: DewarpConfig | None = None,
) -> SpineCurveEstimate:
    """Estimate vertical text-line baseline curvature across ``image``."""

    cfg = config or DewarpConfig()
    w, h = image.size
    if w < 120 or h < 120:
        return SpineCurveEstimate(
            image_width=w,
            image_height=h,
            should_dewarp=False,
            max_displacement_px=0.0,
            mean_correlation=0.0,
            poly_coeffs=(),
            strip_centers_norm=(),
            strip_shifts_px=(),
            reason="image_too_small",
        )

    gray = np.asarray(image.convert("L"), dtype=np.float32)
    thresh = float(otsu_threshold(gray))
    ink = (gray <= thresh).astype(np.float64)

    # Ignore extreme 6% margins horizontally and vertically.
    x_start = int(w * 0.06)
    x_end = max(x_start + cfg.num_strips, int(w * 0.94))
    y_start = int(h * 0.06)
    y_end = max(y_start + 40, int(h * 0.94))
    ink_roi = ink[y_start:y_end, x_start:x_end]
    roi_w = ink_roi.shape[1]

    strip_edges = np.linspace(0, roi_w, cfg.num_strips + 1, dtype=int)
    profiles: list[np.ndarray] = []
    centers_norm: list[float] = []
    energies: list[float] = []

    for i in range(cfg.num_strips):
        s0, s1 = int(strip_edges[i]), int(strip_edges[i + 1])
        if s1 <= s0:
            continue
        prof = ink_roi[:, s0:s1].mean(axis=1)
        profiles.append(prof)
        center_x = x_start + 0.5 * (s0 + s1)
        centers_norm.append(center_x / float(w))
        energies.append(float(np.std(prof)))

    if len(profiles) < 5 or max(energies, default=0.0) < 0.015:
        return SpineCurveEstimate(
            image_width=w,
            image_height=h,
            should_dewarp=False,
            max_displacement_px=0.0,
            mean_correlation=0.0,
            poly_coeffs=(),
            strip_centers_norm=tuple(centers_norm),
            strip_shifts_px=(),
            reason="insufficient_text_lines",
        )

    # Track cumulative shift outward from the center strip so large smooth curves stay locked.
    anchor = len(profiles) // 2
    max_step_shift = max(4, round(h * cfg.max_shift_ratio * 0.55))
    shifts = [0.0] * len(profiles)
    corrs = [1.0] * len(profiles)

    for i in range(anchor + 1, len(profiles)):
        delta, corr = _best_vertical_shift(profiles[i - 1], profiles[i], max_step_shift)
        shifts[i] = shifts[i - 1] + delta
        corrs[i] = corr

    for i in range(anchor - 1, -1, -1):
        delta, corr = _best_vertical_shift(profiles[i + 1], profiles[i], max_step_shift)
        shifts[i] = shifts[i + 1] + delta
        corrs[i] = corr

    # Keep only strips with meaningful ink variance and correlation.
    valid_x: list[float] = []
    valid_y: list[float] = []
    valid_w: list[float] = []
    energy_floor = max(energies) * 0.25
    for idx in range(len(profiles)):
        if energies[idx] >= energy_floor and corrs[idx] >= cfg.min_strip_correlation:
            valid_x.append(centers_norm[idx])
            valid_y.append(shifts[idx])
            valid_w.append(max(0.1, corrs[idx]))

    mean_corr = float(np.mean(valid_w)) if valid_w else 0.0
    if len(valid_x) < cfg.polynomial_degree + 2:
        return SpineCurveEstimate(
            image_width=w,
            image_height=h,
            should_dewarp=False,
            max_displacement_px=0.0,
            mean_correlation=mean_corr,
            poly_coeffs=(),
            strip_centers_norm=tuple(centers_norm),
            strip_shifts_px=tuple(shifts),
            reason="insufficient_correlated_strips",
        )

    # Fit weighted polynomial and subtract linear tilt component (pure deskew handles linear tilt).
    x_arr = np.asarray(valid_x, dtype=np.float64)
    y_arr = np.asarray(valid_y, dtype=np.float64)
    w_arr = np.asarray(valid_w, dtype=np.float64)
    poly = np.polyfit(x_arr, y_arr, deg=cfg.polynomial_degree, w=w_arr)

    # Subtract pure linear fit so we only measure & correct true non-linear curvature!
    lin = np.polyfit(x_arr, y_arr, deg=1, w=w_arr)
    xs_eval = np.linspace(0.0, 1.0, 64)
    curved_vals = np.polyval(poly, xs_eval) - np.polyval(lin, xs_eval)
    # Re-center so median vertical shift is zero.
    med = float(np.median(curved_vals))
    curved_vals = curved_vals - med

    # Refit exact pure-curvature polynomial (poly - lin - med).
    pure_poly = poly.copy()
    pure_poly[-2] -= lin[0]
    pure_poly[-1] -= lin[1] + med

    max_disp = float(np.max(np.abs(curved_vals)))
    if max_disp < cfg.min_curve_px:
        return SpineCurveEstimate(
            image_width=w,
            image_height=h,
            should_dewarp=False,
            max_displacement_px=max_disp,
            mean_correlation=mean_corr,
            poly_coeffs=tuple(float(c) for c in pure_poly),
            strip_centers_norm=tuple(centers_norm),
            strip_shifts_px=tuple(shifts),
            reason="page_baseline_is_flat",
        )

    if max_disp > cfg.max_curve_px:
        return SpineCurveEstimate(
            image_width=w,
            image_height=h,
            should_dewarp=False,
            max_displacement_px=max_disp,
            mean_correlation=mean_corr,
            poly_coeffs=tuple(float(c) for c in pure_poly),
            strip_centers_norm=tuple(centers_norm),
            strip_shifts_px=tuple(shifts),
            reason="curvature_exceeds_safe_limit",
        )

    return SpineCurveEstimate(
        image_width=w,
        image_height=h,
        should_dewarp=True,
        max_displacement_px=max_disp,
        mean_correlation=mean_corr,
        poly_coeffs=tuple(float(c) for c in pure_poly),
        strip_centers_norm=tuple(centers_norm),
        strip_shifts_px=tuple(shifts),
        reason="spine_curvature_detected",
    )


def apply_vertical_dewarp(
    image: Image.Image,
    estimate: SpineCurveEstimate,
) -> Image.Image:
    """Apply vectorized bilinear vertical dewarping according to ``estimate``."""

    if not estimate.should_dewarp or not estimate.poly_coeffs:
        return image.copy()

    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    h, w, _ = rgb.shape
    x_norm = np.linspace(0.0, 1.0, w, dtype=np.float64)
    dy = estimate.evaluate_shift(x_norm)  # shape (w,)

    # Source y coordinate for each destination (y, x): src_y = y + dy[x]
    y_grid = np.arange(h, dtype=np.float64)[:, None] + dy[None, :]
    y0 = np.floor(y_grid).astype(np.int64)
    y1 = y0 + 1
    wy = (y_grid - y0).astype(np.float32)[:, :, None]

    in_bounds = (y0 >= 0) & (y1 < h)
    y0_clamped = np.clip(y0, 0, h - 1)
    y1_clamped = np.clip(y1, 0, h - 1)
    x_idx = np.arange(w, dtype=np.int64)[None, :]

    top_px = rgb[y0_clamped, x_idx]
    bot_px = rgb[y1_clamped, x_idx]
    warped = top_px * (1.0 - wy) + bot_px * wy

    # Fill out-of-bounds pixels with clean paper tone.
    paper = np.percentile(rgb.reshape(-1, 3), 90, axis=0).astype(np.float32)
    warped = np.where(in_bounds[:, :, None], warped, paper[None, None, :])
    return Image.fromarray(np.clip(warped, 0, 255).astype(np.uint8), mode="RGB")


def _measure_baseline_alignment(image: Image.Image) -> float:
    """Measure horizontal text-line alignment sharpness (higher = straighter lines)."""

    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    if gray.size == 0 or gray.shape[0] < 16 or gray.shape[1] < 16:
        return 0.0
    thr = otsu_threshold(gray)
    ink = (gray < thr).astype(np.float32)
    row_proj = ink.mean(axis=1)
    mean_val = float(row_proj.mean())
    if mean_val <= 1e-6:
        return 0.0
    # Normalized standard deviation of horizontal projection peaks when baselines align.
    return float(row_proj.std() / (mean_val + 1e-4))


def _compute_distortion_score(estimate: SpineCurveEstimate) -> float:
    """Estimate geometric warp distortion risk in [0.0, 1.0].

    Detects erratic non-monotonic strip shifts (multi-column or sparse/blank regions)
    and excessive polynomial slope near page edges.
    """

    if not estimate.poly_coeffs or not estimate.strip_centers_norm:
        return 0.0
    centers = np.asarray(estimate.strip_centers_norm, dtype=np.float64)
    shifts = np.asarray(estimate.strip_shifts_px, dtype=np.float64)
    fitted = estimate.evaluate_shift(centers)
    # Remove median/linear offset before residual comparison.
    if shifts.size >= 3:
        lin = np.polyfit(centers, shifts, 1)
        detrended = shifts - np.polyval(lin, centers)
        detrended -= float(np.median(detrended))
        residual_rms = float(np.sqrt(np.mean((detrended - fitted) ** 2)))
        second_diff = float(np.mean(np.abs(np.diff(detrended, n=2))))
    else:
        residual_rms = 0.0
        second_diff = 0.0

    # Check maximum polynomial derivative |dy/dx| in pixels per pixel width.
    x_grid = np.linspace(0.0, 1.0, 64, dtype=np.float64)
    y_grid = estimate.evaluate_shift(x_grid)
    dx_px = max(float(estimate.image_width) / 63.0, 1.0)
    max_slope = float(np.max(np.abs(np.diff(y_grid))) / dx_px)

    res_term = min(1.0, residual_rms / 12.0)
    osc_term = min(1.0, second_diff / 10.0)
    slope_term = min(1.0, max_slope / 0.25)
    return float(min(1.0, 0.45 * res_term + 0.30 * osc_term + 0.25 * slope_term))


def dewarp_page_image(
    image: Image.Image,
    config: DewarpConfig | None = None,
) -> DewarpResult:
    """Estimate spine curvature and dewarp ``image`` with quality-regression fallback."""

    cfg = config or DewarpConfig()
    w, h = image.size
    identity_tf = CoordinateTransform(
        stage="dewarp", src_width=w, src_height=h, dst_width=w, dst_height=h
    )
    align_before = _measure_baseline_alignment(image)
    estimate = estimate_spine_curve(image, cfg)
    distortion = _compute_distortion_score(estimate)

    if not estimate.should_dewarp:
        return DewarpResult(
            image=image.copy(),
            estimate=estimate,
            applied=False,
            fallback_applied=False,
            fallback_reason="",
            distortion_score=distortion,
            alignment_before=align_before,
            alignment_after=align_before,
            alignment_delta=0.0,
            coordinate_transform=identity_tf,
        )

    min_safe_corr = max(cfg.min_strip_correlation, 0.40)
    if estimate.mean_correlation < min_safe_corr or distortion > 0.65:
        return DewarpResult(
            image=image.copy(),
            estimate=estimate,
            applied=False,
            fallback_applied=True,
            fallback_reason=(
                "high_distortion_risk" if distortion > 0.65 else "low_strip_correlation_confidence"
            ),
            distortion_score=distortion,
            alignment_before=align_before,
            alignment_after=align_before,
            alignment_delta=0.0,
            coordinate_transform=identity_tf,
        )

    warped = apply_vertical_dewarp(image, estimate)
    align_after = _measure_baseline_alignment(warped)
    align_delta = align_after - align_before

    # Quality-regression fallback guard: never apply a warp that visibly degrades
    # horizontal baseline alignment compared to the original scan.
    if align_before > 0.05 and align_after < align_before * 0.94:
        return DewarpResult(
            image=image.copy(),
            estimate=estimate,
            applied=False,
            fallback_applied=True,
            fallback_reason="quality_regression_guard",
            distortion_score=distortion,
            alignment_before=align_before,
            alignment_after=align_before,
            alignment_delta=0.0,
            coordinate_transform=identity_tf,
        )

    poly = estimate.poly_coeffs
    abc = (
        float(poly[-3]) if len(poly) >= 3 else 0.0,
        float(poly[-2]) if len(poly) >= 2 else 0.0,
        float(poly[-1]) if len(poly) >= 1 else 0.0,
    )
    dewarp_tf = CoordinateTransform(
        stage="dewarp",
        src_width=w,
        src_height=h,
        dst_width=w,
        dst_height=h,
        vertical_poly_abc=abc,
    )
    return DewarpResult(
        image=warped,
        estimate=estimate,
        applied=True,
        fallback_applied=False,
        fallback_reason="",
        distortion_score=distortion,
        alignment_before=align_before,
        alignment_after=align_after,
        alignment_delta=align_delta,
        coordinate_transform=dewarp_tf,
    )
