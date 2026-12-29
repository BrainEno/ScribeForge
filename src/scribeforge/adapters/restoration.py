"""Commercial-grade old-book scan restoration and quality assessment.

Pure NumPy + Pillow restoration algorithms designed specifically for aged,
yellowed, stained, low-contrast, and bleed-through scanned books (both CJK and
Latin/bilingual editions):

1. **Integral-Image Sauvola & Wolf-Jolion Adaptive Binarization**: O(1) per
   pixel local mean/stddev thresholding using 2D prefix sums, immune to uneven
   illumination, spine shadows, and paper yellowing.
2. **Bleed-Through Suppression**: Separates strong front-side ink strokes from
   low-contrast reverse-page ghost ink using adaptive luminance and local
   gradient gating, preserving fine CJK strokes.
3. **Foxing & Salt-and-Pepper Despeckle**: Removes isolated dust specks and
   scanner noise via fast connected-component area filtering while protecting
   small CJK punctuation marks (e.g. ``、``, ``。``, ``·``) near text lines.
4. **Dark Scan-Border & Binder-Edge Auto-Crop**: Safely trims black scanner-bed
   borders and dark binder edges with configurable safety padding.
5. **Yellowing & Color-Stamp Suppression**: Neutralizes warm aged-paper casts
   and suppresses red/blue library stamps or marginal pencil marks before OCR.
6. **Quantitative 0-100 Scan Quality Scorecard**: Diagnoses contrast, sharpness,
   illumination uniformity, bleed-through risk, noise level, and dark borders,
   and recommends the optimal restoration recipe.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np
from PIL import Image

from scribeforge.adapters.image_preprocess import otsu_threshold


class AdaptiveThresholdMethod(str, Enum):
    """Local adaptive thresholding algorithm."""

    NONE = "none"
    SAUVOLA = "sauvola"
    WOLF_JOLION = "wolf_jolion"


class RestorationPreset(str, Enum):
    """High-level restoration profile tailored to common book scan conditions."""

    CLEAN_MODERN = "clean_modern"
    AGED_YELLOWED = "aged_yellowed"
    BLEED_THROUGH_HEAVY = "bleed_through_heavy"
    PHOTOCOPY_NOISY = "photocopy_noisy"
    ANCIENT_WOODBLOCK = "ancient_woodblock"
    LIBRARY_STAMPED = "library_stamped"


@dataclass(frozen=True, slots=True)
class RestorationConfig:
    """Explicit, inspectable knobs for old-book page restoration."""

    crop_dark_borders: bool = True
    border_dark_threshold: int = 55
    border_max_trim_ratio: float = 0.14
    border_safety_pad_px: int = 8
    suppress_color_stamps: bool = True
    stamp_chroma_threshold: float = 42.0
    neutralize_yellowing: bool = True
    suppress_bleed_through: bool = True
    bleed_strength: float = 0.65
    despeckle: bool = True
    despeckle_max_area: int = 12
    adaptive_threshold: AdaptiveThresholdMethod = AdaptiveThresholdMethod.NONE
    window_size: int = 31
    sauvola_k: float = 0.28
    sauvola_r: float = 128.0

    def __post_init__(self) -> None:
        if not (0 <= self.border_dark_threshold <= 200):
            raise ValueError("border_dark_threshold must be in [0, 200]")
        if not (0.0 <= self.border_max_trim_ratio <= 0.35):
            raise ValueError("border_max_trim_ratio must be in [0.0, 0.35]")
        if self.border_safety_pad_px < 0:
            raise ValueError("border_safety_pad_px must be non-negative")
        if not (0.0 <= self.bleed_strength <= 1.0):
            raise ValueError("bleed_strength must be in [0.0, 1.0]")
        if self.despeckle_max_area < 0:
            raise ValueError("despeckle_max_area must be non-negative")
        if self.window_size < 5 or self.window_size % 2 == 0:
            raise ValueError("window_size must be an odd integer >= 5")
        if not (0.02 <= self.sauvola_k <= 0.9):
            raise ValueError("sauvola_k must be in [0.02, 0.9]")
        if self.sauvola_r <= 0:
            raise ValueError("sauvola_r must be positive")


def preset_restoration_config(preset: RestorationPreset) -> RestorationConfig:
    """Return a tuned :class:`RestorationConfig` for a named scan preset."""

    if preset is RestorationPreset.CLEAN_MODERN:
        return RestorationConfig(
            crop_dark_borders=True,
            suppress_color_stamps=False,
            neutralize_yellowing=False,
            suppress_bleed_through=False,
            despeckle=False,
            adaptive_threshold=AdaptiveThresholdMethod.NONE,
        )
    if preset is RestorationPreset.AGED_YELLOWED:
        return RestorationConfig(
            crop_dark_borders=True,
            suppress_color_stamps=True,
            neutralize_yellowing=True,
            suppress_bleed_through=True,
            bleed_strength=0.55,
            despeckle=True,
            despeckle_max_area=10,
            adaptive_threshold=AdaptiveThresholdMethod.NONE,
        )
    if preset is RestorationPreset.BLEED_THROUGH_HEAVY:
        return RestorationConfig(
            crop_dark_borders=True,
            suppress_color_stamps=True,
            neutralize_yellowing=True,
            suppress_bleed_through=True,
            bleed_strength=0.82,
            despeckle=True,
            despeckle_max_area=14,
            adaptive_threshold=AdaptiveThresholdMethod.WOLF_JOLION,
            window_size=35,
            sauvola_k=0.30,
        )
    if preset is RestorationPreset.PHOTOCOPY_NOISY:
        return RestorationConfig(
            crop_dark_borders=True,
            border_max_trim_ratio=0.18,
            suppress_color_stamps=False,
            neutralize_yellowing=False,
            suppress_bleed_through=True,
            bleed_strength=0.45,
            despeckle=True,
            despeckle_max_area=18,
            adaptive_threshold=AdaptiveThresholdMethod.SAUVOLA,
            window_size=31,
            sauvola_k=0.32,
        )
    if preset is RestorationPreset.ANCIENT_WOODBLOCK:
        return RestorationConfig(
            crop_dark_borders=True,
            suppress_color_stamps=True,
            stamp_chroma_threshold=34.0,
            neutralize_yellowing=True,
            suppress_bleed_through=True,
            bleed_strength=0.60,
            despeckle=True,
            despeckle_max_area=8,
            adaptive_threshold=AdaptiveThresholdMethod.WOLF_JOLION,
            window_size=41,
            sauvola_k=0.22,
        )
    return RestorationConfig(
        crop_dark_borders=True,
        suppress_color_stamps=True,
        stamp_chroma_threshold=30.0,
        neutralize_yellowing=True,
        suppress_bleed_through=True,
        bleed_strength=0.55,
        despeckle=True,
        despeckle_max_area=10,
        adaptive_threshold=AdaptiveThresholdMethod.NONE,
    )


@dataclass(frozen=True, slots=True)
class CropBox:
    """Pixel crop rectangle recorded when dark borders are trimmed."""

    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return max(0, self.right - self.left)

    @property
    def height(self) -> int:
        return max(0, self.bottom - self.top)

    def to_dict(self) -> dict[str, int]:
        return {
            "left": self.left,
            "top": self.top,
            "right": self.right,
            "bottom": self.bottom,
        }


@dataclass(frozen=True, slots=True)
class ScanQualityReport:
    """Quantitative 0-100 scan quality diagnosis for a single page."""

    overall_score: float
    contrast_score: float
    sharpness_score: float
    illumination_uniformity: float
    bleed_through_risk: float
    noise_level: float
    yellowing_index: float
    dark_border_ratio: float
    color_stamp_ratio: float
    recommended_preset: RestorationPreset
    issues: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "overall_score": round(self.overall_score, 2),
            "contrast_score": round(self.contrast_score, 2),
            "sharpness_score": round(self.sharpness_score, 2),
            "illumination_uniformity": round(self.illumination_uniformity, 2),
            "bleed_through_risk": round(self.bleed_through_risk, 4),
            "noise_level": round(self.noise_level, 4),
            "yellowing_index": round(self.yellowing_index, 4),
            "dark_border_ratio": round(self.dark_border_ratio, 4),
            "color_stamp_ratio": round(self.color_stamp_ratio, 4),
            "recommended_preset": self.recommended_preset.value,
            "issues": list(self.issues),
        }


@dataclass(frozen=True, slots=True)
class RestorationOutcome:
    """Result of applying the old-book restoration pipeline to a page image."""

    image: Image.Image
    applied_steps: tuple[str, ...]
    crop_box: CropBox
    specks_removed: int
    stamp_pixels_suppressed: int
    bleed_pixels_attenuated: int
    quality_before: ScanQualityReport
    quality_after: ScanQualityReport

    def to_dict(self) -> dict[str, Any]:
        return {
            "applied_steps": list(self.applied_steps),
            "crop_box": self.crop_box.to_dict(),
            "specks_removed": self.specks_removed,
            "stamp_pixels_suppressed": self.stamp_pixels_suppressed,
            "bleed_pixels_attenuated": self.bleed_pixels_attenuated,
            "quality_before": self.quality_before.to_dict(),
            "quality_after": self.quality_after.to_dict(),
            "quality_gain": round(
                self.quality_after.overall_score - self.quality_before.overall_score, 2
            ),
        }


def _integral_box_stats(gray: np.ndarray, window_size: int) -> tuple[np.ndarray, np.ndarray]:
    """Compute exact local mean and local std in O(H*W) using 2D integral images."""

    arr = gray.astype(np.float64, copy=False)
    r = window_size // 2
    padded = np.pad(arr, ((r, r), (r, r)), mode="reflect")
    padded_sq = padded * padded

    def _box_sum(plane: np.ndarray) -> np.ndarray:
        integ = np.pad(plane, ((1, 0), (1, 0)), mode="constant", constant_values=0.0)
        integ = integ.cumsum(axis=0).cumsum(axis=1)
        h, w = arr.shape
        k = window_size
        out: np.ndarray = (
            integ[k : k + h, k : k + w]
            - integ[:h, k : k + w]
            - integ[k : k + h, :w]
            + integ[:h, :w]
        )
        return out

    area = float(window_size * window_size)
    mean = _box_sum(padded) / area
    mean_sq = _box_sum(padded_sq) / area
    variance = np.maximum(0.0, mean_sq - mean * mean)
    std = np.sqrt(variance)
    return mean, std


def sauvola_binarize(
    gray: np.ndarray,
    *,
    window_size: int = 31,
    k: float = 0.28,
    r: float = 128.0,
) -> np.ndarray:
    """Fast integral-image Sauvola adaptive local binarization.

    Returns a ``uint8`` binary image (0 = ink, 255 = paper).
    """

    if window_size < 5 or window_size % 2 == 0:
        raise ValueError("window_size must be an odd integer >= 5")
    mean, std = _integral_box_stats(gray, window_size)
    threshold = mean * (1.0 + k * ((std / max(r, 1e-6)) - 1.0))
    binary: np.ndarray = np.asarray(np.where(gray <= threshold, 0, 255), dtype=np.uint8)
    return binary


def wolf_jolion_binarize(
    gray: np.ndarray,
    *,
    window_size: int = 31,
    k: float = 0.28,
) -> np.ndarray:
    """Fast integral-image Wolf-Jolion adaptive local binarization.

    Improves on Sauvola for low-contrast / yellowed scans by normalizing against
    the global minimum gray level ``M`` and maximum local standard deviation
    ``R``: ``T = (1 - k) * m + k * M + k * (s / R) * (m - M)``.
    """

    if window_size < 5 or window_size % 2 == 0:
        raise ValueError("window_size must be an odd integer >= 5")
    mean, std = _integral_box_stats(gray, window_size)
    min_gray = float(np.percentile(gray, 1))
    max_std = max(float(np.max(std)), 1.0)
    threshold = (1.0 - k) * mean + k * min_gray + k * (std / max_std) * (mean - min_gray)
    binary: np.ndarray = np.asarray(np.where(gray <= threshold, 0, 255), dtype=np.uint8)
    return binary


def suppress_color_stamps(
    image: Image.Image,
    *,
    chroma_threshold: float = 42.0,
) -> tuple[Image.Image, int]:
    """Suppress red/blue library stamps and color annotations into paper tone.

    Neutral black/gray ink and sepia/yellowed paper have low color-channel
    spread (or warm low-saturation cast), whereas red library seals and blue
    highlighter/ballpoint marks have high chroma ``max(R,G,B) - min(R,G,B)``.
    """

    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    r_ch = rgb[:, :, 0]
    g_ch = rgb[:, :, 1]
    b_ch = rgb[:, :, 2]

    max_ch = np.maximum(np.maximum(r_ch, g_ch), b_ch)
    min_ch = np.minimum(np.minimum(r_ch, g_ch), b_ch)
    chroma = max_ch - min_ch

    # Red stamps: R dominates both G and B; blue/cyan stamps: B dominates R.
    red_stamp = (r_ch - g_ch >= chroma_threshold) & (r_ch - b_ch >= chroma_threshold)
    blue_stamp = (b_ch - r_ch >= chroma_threshold) & (chroma >= chroma_threshold)
    stamp_mask = red_stamp | blue_stamp
    count = int(np.count_nonzero(stamp_mask))
    if count == 0:
        return image.convert("RGB"), 0

    paper_rgb = np.array(
        [
            float(np.percentile(r_ch[~stamp_mask], 88)) if np.any(~stamp_mask) else 245.0,
            float(np.percentile(g_ch[~stamp_mask], 88)) if np.any(~stamp_mask) else 245.0,
            float(np.percentile(b_ch[~stamp_mask], 88)) if np.any(~stamp_mask) else 245.0,
        ],
        dtype=np.float32,
    )
    out = rgb.copy()
    out[stamp_mask] = paper_rgb
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), mode="RGB"), count


def neutralize_paper_yellowing(image: Image.Image) -> Image.Image:
    """Normalize warm yellowed/sepia paper background to clean neutral white.

    Uses channel-wise 92nd-percentile white balancing (paper reference) while
    preserving dark ink luminance so grayscale conversion gains maximum contrast.
    """

    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    out = np.empty_like(rgb)
    for ch in range(3):
        plane = rgb[:, :, ch]
        paper_ref = float(np.percentile(plane, 92))
        if paper_ref < 60.0:
            out[:, :, ch] = plane
        else:
            scale = 248.0 / paper_ref
            out[:, :, ch] = np.clip(plane * scale, 0.0, 255.0)
    return Image.fromarray(out.astype(np.uint8), mode="RGB")


def suppress_bleed_through(
    gray: np.ndarray,
    *,
    strength: float = 0.65,
    window_size: int = 31,
) -> tuple[np.ndarray, int]:
    """Attenuate reverse-page bleed-through ghost ink while preserving front ink.

    Front-side ink sits in the darkest band with sharp local gradients;
    reverse-page bleed-through sits in the mid-gray band between paper and
    front ink with weaker local edge gradient. We lift pixels that sit in the
    mid-gray bleed band AND lack strong stroke gradient toward local paper tone.
    """

    if strength <= 0.0 or gray.size == 0:
        return gray.astype(np.float32, copy=True), 0

    arr = gray.astype(np.float32, copy=False)
    local_mean, _ = _integral_box_stats(arr, window_size)
    paper_est = np.maximum(local_mean, float(np.percentile(arr, 85))).astype(np.float32)
    ink_ref = float(np.percentile(arr, 4))
    otsu = float(otsu_threshold(arr))

    # Gradient magnitude (central differences) to protect crisp fine strokes.
    gx = np.abs(np.diff(arr, axis=1, prepend=arr[:, :1]))
    gy = np.abs(np.diff(arr, axis=0, prepend=arr[:1, :]))
    grad = np.maximum(gx, gy)
    grad_ref = max(float(np.percentile(grad, 92)), 12.0)

    # Bleed-through band: darker than local paper, brighter than strong front ink,
    # and weaker edge sharpness than front strokes.
    front_ink_ceiling = ink_ref + (otsu - ink_ref) * 0.62
    bleed_floor = front_ink_ceiling
    bleed_ceiling = paper_est - 6.0

    in_bleed_band = (arr > bleed_floor) & (arr < bleed_ceiling)
    weak_edge = grad < (grad_ref * (0.45 + 0.25 * strength))
    bleed_mask = in_bleed_band & weak_edge

    attenuated = int(np.count_nonzero(bleed_mask))
    if attenuated == 0:
        return arr.copy(), 0

    out = arr.copy()
    blend = float(np.clip(0.55 + 0.40 * strength, 0.0, 0.95))
    out[bleed_mask] = arr[bleed_mask] * (1.0 - blend) + paper_est[bleed_mask] * blend
    return np.clip(out, 0.0, 255.0), attenuated


def detect_dark_border_crop(
    gray: np.ndarray,
    *,
    dark_threshold: int = 55,
    max_trim_ratio: float = 0.14,
    safety_pad_px: int = 8,
) -> CropBox:
    """Detect solid dark scanner-bed borders on all four edges safely.

    Only trims an edge strip when a high fraction (>= 72%) of pixels along the
    row/column are darker than ``dark_threshold``, capped at
    ``max_trim_ratio`` of the page dimension so real content is never clipped.
    """

    h, w = gray.shape
    if h < 40 or w < 40:
        return CropBox(0, 0, w, h)

    dark = gray <= float(dark_threshold)
    max_x = int(w * max_trim_ratio)
    max_y = int(h * max_trim_ratio)

    col_dark_ratio = dark.mean(axis=0)
    row_dark_ratio = dark.mean(axis=1)

    left = 0
    while left < max_x and col_dark_ratio[left] >= 0.72:
        left += 1
    right = w
    while (w - right) < max_x and col_dark_ratio[right - 1] >= 0.72:
        right -= 1
    top = 0
    while top < max_y and row_dark_ratio[top] >= 0.72:
        top += 1
    bottom = h
    while (h - bottom) < max_y and row_dark_ratio[bottom - 1] >= 0.72:
        bottom -= 1

    # Add a small inward safety margin only when a border was actually found.
    if left > 0:
        left = min(max_x, left + safety_pad_px)
    if right < w:
        right = max(w - max_x, right - safety_pad_px)
    if top > 0:
        top = min(max_y, top + safety_pad_px)
    if bottom < h:
        bottom = max(h - max_y, bottom - safety_pad_px)

    if right - left < int(w * 0.65) or bottom - top < int(h * 0.65):
        return CropBox(0, 0, w, h)
    return CropBox(left=left, top=top, right=right, bottom=bottom)


def despeckle_binary_mask(
    gray: np.ndarray,
    *,
    max_speck_area: int = 12,
    protect_adjacent_strokes: bool = True,
) -> tuple[np.ndarray, int]:
    """Remove isolated tiny dust specks from a grayscale/binary scan.

    Uses 8-connected component labeling over dark pixels, removing only tiny
    isolated components (area <= ``max_speck_area``) that have no larger text
    stroke within a 5-pixel neighborhood (protecting CJK punctuation marks like
    ``、``, ``。``, ``·`` and Latin ``i``/``j`` dots).
    """

    if max_speck_area <= 0 or gray.size == 0:
        return gray.astype(np.float32, copy=True), 0

    arr = gray.astype(np.float32, copy=False)
    h, w = arr.shape
    thresh = float(otsu_threshold(arr))
    ink = arr <= thresh
    paper_val = float(np.percentile(arr[~ink], 75)) if np.any(~ink) else 250.0

    # Fast pre-filter: only pixels that are dark can belong to specks.
    visited = np.zeros((h, w), dtype=np.bool_)
    out = arr.copy()
    removed = 0

    ys, xs = np.nonzero(ink)
    # Guard against huge noisy scans taking excessive time: cap BFS starts.
    if ys.size > h * w * 0.45:
        return out, 0

    for idx in range(ys.size):
        sy = int(ys[idx])
        sx = int(xs[idx])
        if visited[sy, sx]:
            continue
        # Bounded flood fill: stop tracking full pixel list once area > max_speck_area.
        queue: deque[tuple[int, int]] = deque([(sy, sx)])
        visited[sy, sx] = True
        pixels: list[tuple[int, int]] = [(sy, sx)]
        too_large = False

        while queue:
            cy, cx = queue.popleft()
            for ny in range(max(0, cy - 1), min(h, cy + 2)):
                for nx in range(max(0, cx - 1), min(w, cx + 2)):
                    if ink[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
                        if not too_large:
                            pixels.append((ny, nx))
                            if len(pixels) > max_speck_area:
                                too_large = True

        if too_large or not pixels:
            continue

        # Protect punctuation near text strokes: check a 5px halo around bounding box.
        min_y = min(p[0] for p in pixels)
        max_y = max(p[0] for p in pixels)
        min_x = min(p[1] for p in pixels)
        max_x = max(p[1] for p in pixels)
        halo_y0 = max(0, min_y - 5)
        halo_y1 = min(h, max_y + 6)
        halo_x0 = max(0, min_x - 5)
        halo_x1 = min(w, max_x + 6)
        halo_ink = int(np.count_nonzero(ink[halo_y0:halo_y1, halo_x0:halo_x1]))
        # If there are other ink strokes right beside this dot, keep it (likely punctuation/diacritic).
        if halo_ink - len(pixels) >= 6:
            continue

        for py, px in pixels:
            out[py, px] = paper_val
        removed += 1

    return out, removed


def assess_scan_quality(image: Image.Image) -> ScanQualityReport:
    """Compute a 0-100 commercial scan quality report and preset recommendation."""

    rgb = np.asarray(image.convert("RGB"), dtype=np.float32)
    gray = np.asarray(image.convert("L"), dtype=np.float32)
    h, w = gray.shape

    # 1. Contrast score (percentile dynamic range).
    p05 = float(np.percentile(gray, 5))
    p95 = float(np.percentile(gray, 95))
    dyn_range = max(0.0, p95 - p05)
    contrast_score = float(min(100.0, (dyn_range / 185.0) * 100.0))

    # 2. Sharpness score (normalized high-percentile edge gradient).
    gx = np.abs(np.diff(gray, axis=1, prepend=gray[:, :1]))
    gy = np.abs(np.diff(gray, axis=0, prepend=gray[:1, :]))
    grad = np.maximum(gx, gy)
    edge_p98 = float(np.percentile(grad, 98))
    sharpness_score = float(min(100.0, (edge_p98 / 95.0) * 100.0))

    # 3. Illumination uniformity (variation of local paper brightness across 4x4 grid).
    tile_means: list[float] = []
    for ty in range(4):
        for tx in range(4):
            y0, y1 = int(h * ty / 4), max(int(h * ty / 4) + 1, int(h * (ty + 1) / 4))
            x0, x1 = int(w * tx / 4), max(int(w * tx / 4) + 1, int(w * (tx + 1) / 4))
            tile_means.append(float(np.percentile(gray[y0:y1, x0:x1], 85)))
    illum_std = float(np.std(tile_means))
    illumination_uniformity = float(max(0.0, min(100.0, 100.0 - illum_std * 2.2)))

    # 4. Yellowing index (R - B on bright paper pixels).
    paper_mask = gray >= float(np.percentile(gray, 75))
    if np.any(paper_mask):
        r_paper = float(np.mean(rgb[:, :, 0][paper_mask]))
        b_paper = float(np.mean(rgb[:, :, 2][paper_mask]))
        yellowing_index = float(np.clip((r_paper - b_paper) / 100.0, 0.0, 1.0))
    else:
        yellowing_index = 0.0

    # 5. Color stamp ratio.
    r_ch, g_ch, b_ch = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    red_stamp = (r_ch - g_ch >= 42.0) & (r_ch - b_ch >= 42.0)
    blue_stamp = (b_ch - r_ch >= 42.0) & (
        (np.maximum(np.maximum(r_ch, g_ch), b_ch) - np.minimum(np.minimum(r_ch, g_ch), b_ch))
        >= 42.0
    )
    color_stamp_ratio = float(np.mean(red_stamp | blue_stamp))

    # 6. Bleed-through risk (mid-gray pixels with weak edge gradient).
    otsu = float(otsu_threshold(gray))
    paper_p85 = float(np.percentile(gray, 85))
    mid_band = (gray > otsu * 0.85) & (gray < paper_p85 - 12.0) & (grad < 28.0)
    bleed_through_risk = float(np.clip(np.mean(mid_band) * 4.0, 0.0, 1.0))

    # 7. Noise level (high-frequency pepper variance on paper background).
    paper_grad = grad[paper_mask] if np.any(paper_mask) else grad.ravel()
    noise_level = float(np.clip(float(np.mean(paper_grad > 14.0)) * 3.0, 0.0, 1.0))

    # 8. Dark border ratio along outermost 4% frame.
    frame = max(2, int(min(h, w) * 0.04))
    border_mask = np.zeros((h, w), dtype=np.bool_)
    border_mask[:frame, :] = True
    border_mask[-frame:, :] = True
    border_mask[:, :frame] = True
    border_mask[:, -frame:] = True
    dark_border_ratio = float(np.mean(gray[border_mask] <= 55.0))

    issues: list[str] = []
    if contrast_score < 60.0:
        issues.append("low_contrast")
    if sharpness_score < 45.0:
        issues.append("soft_or_blurred_strokes")
    if illumination_uniformity < 72.0:
        issues.append("uneven_illumination_or_spine_shadow")
    if yellowing_index >= 0.16:
        issues.append("yellowed_aged_paper")
    if color_stamp_ratio >= 0.002:
        issues.append("library_color_stamp_present")
    if bleed_through_risk >= 0.25:
        issues.append("reverse_page_bleed_through")
    if noise_level >= 0.22:
        issues.append("speckle_or_foxing_noise")
    if dark_border_ratio >= 0.20:
        issues.append("dark_scanner_borders")

    # Recommend best preset from observed degradation fingerprint.
    if color_stamp_ratio >= 0.004:
        preset = RestorationPreset.LIBRARY_STAMPED
    elif bleed_through_risk >= 0.35:
        preset = RestorationPreset.BLEED_THROUGH_HEAVY
    elif noise_level >= 0.35:
        preset = RestorationPreset.PHOTOCOPY_NOISY
    elif yellowing_index >= 0.18 or illumination_uniformity < 72.0:
        preset = RestorationPreset.AGED_YELLOWED
    else:
        preset = RestorationPreset.CLEAN_MODERN

    overall = (
        contrast_score * 0.26
        + sharpness_score * 0.24
        + illumination_uniformity * 0.20
        + (1.0 - bleed_through_risk) * 100.0 * 0.12
        + (1.0 - noise_level) * 100.0 * 0.10
        + (1.0 - dark_border_ratio) * 100.0 * 0.08
    )
    return ScanQualityReport(
        overall_score=float(np.clip(overall, 0.0, 100.0)),
        contrast_score=contrast_score,
        sharpness_score=sharpness_score,
        illumination_uniformity=illumination_uniformity,
        bleed_through_risk=bleed_through_risk,
        noise_level=noise_level,
        yellowing_index=yellowing_index,
        dark_border_ratio=dark_border_ratio,
        color_stamp_ratio=color_stamp_ratio,
        recommended_preset=preset,
        issues=tuple(issues),
    )


def restore_old_scan(
    image: Image.Image,
    config: RestorationConfig | None = None,
) -> RestorationOutcome:
    """Execute the configured old-book restoration pipeline with full telemetry."""

    cfg = config or RestorationConfig()
    quality_before = assess_scan_quality(image)
    steps: list[str] = []
    work_rgb = image.convert("RGB")
    w, h = work_rgb.size
    crop_box = CropBox(0, 0, w, h)
    stamp_pixels = 0
    bleed_pixels = 0
    specks_removed = 0

    if cfg.crop_dark_borders:
        gray_for_crop = np.asarray(work_rgb.convert("L"), dtype=np.float32)
        detected = detect_dark_border_crop(
            gray_for_crop,
            dark_threshold=cfg.border_dark_threshold,
            max_trim_ratio=cfg.border_max_trim_ratio,
            safety_pad_px=cfg.border_safety_pad_px,
        )
        if detected != crop_box:
            work_rgb = work_rgb.crop((detected.left, detected.top, detected.right, detected.bottom))
            crop_box = detected
            steps.append("crop_dark_borders")

    if cfg.suppress_color_stamps:
        work_rgb, stamp_pixels = suppress_color_stamps(
            work_rgb,
            chroma_threshold=cfg.stamp_chroma_threshold,
        )
        if stamp_pixels > 0:
            steps.append("suppress_color_stamps")

    if cfg.neutralize_yellowing:
        work_rgb = neutralize_paper_yellowing(work_rgb)
        steps.append("neutralize_yellowing")

    gray = np.asarray(work_rgb.convert("L"), dtype=np.float32)

    if cfg.suppress_bleed_through:
        gray, bleed_pixels = suppress_bleed_through(
            gray,
            strength=cfg.bleed_strength,
            window_size=cfg.window_size,
        )
        if bleed_pixels > 0:
            steps.append("suppress_bleed_through")

    if cfg.despeckle:
        gray, specks_removed = despeckle_binary_mask(
            gray,
            max_speck_area=cfg.despeckle_max_area,
        )
        if specks_removed > 0:
            steps.append("despeckle")

    if cfg.adaptive_threshold is AdaptiveThresholdMethod.SAUVOLA:
        binary = sauvola_binarize(
            gray,
            window_size=cfg.window_size,
            k=cfg.sauvola_k,
            r=cfg.sauvola_r,
        )
        result_img = Image.fromarray(binary, mode="L").convert("RGB")
        steps.append("sauvola_binarize")
    elif cfg.adaptive_threshold is AdaptiveThresholdMethod.WOLF_JOLION:
        binary = wolf_jolion_binarize(
            gray,
            window_size=cfg.window_size,
            k=cfg.sauvola_k,
        )
        result_img = Image.fromarray(binary, mode="L").convert("RGB")
        steps.append("wolf_jolion_binarize")
    else:
        result_img = Image.fromarray(np.clip(gray, 0, 255).astype(np.uint8), mode="L").convert(
            "RGB"
        )

    quality_after = assess_scan_quality(result_img)
    return RestorationOutcome(
        image=result_img,
        applied_steps=tuple(steps),
        crop_box=crop_box,
        specks_removed=specks_removed,
        stamp_pixels_suppressed=stamp_pixels,
        bleed_pixels_attenuated=bleed_pixels,
        quality_before=quality_before,
        quality_after=quality_after,
    )
