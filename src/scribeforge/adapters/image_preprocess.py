"""Pixel-level preprocessing for scanned pages.

Implements the plan from :mod:`scribeforge.domain.preprocess` with Pillow and
NumPy only. Every transform here is a classical, explainable algorithm rather
than a model call: the point is to hand the OCR engines an image whose geometry
and illumination are sane, not to guess at characters.

Nothing in this module is allowed to run on the original evidence. The caller
writes the output beside the untouched raster and records both.
"""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter, ImageOps

from scribeforge.domain.preprocess import (
    PageDegradation,
    PreprocessOperation,
    PreprocessOutcome,
    PreprocessSettings,
    refine_operations,
)

_MAX_ANALYSIS_EDGE = 900
_SKEW_STEP_DEGREES = 0.5
# A page whose best projection score barely beats the upright score is not
# skewed; rotating it would invent a correction and blur the text.
_MIN_SKEW_GAIN = 1.02


class PreprocessError(RuntimeError):
    """The raster could not be preprocessed."""


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _to_gray_array(image: Image.Image) -> np.ndarray:
    return np.asarray(image.convert("L"), dtype=np.float32)


def otsu_threshold(gray: np.ndarray) -> int:
    """Otsu's method on an 8-bit grayscale array.

    Returns a threshold that maximizes between-class variance, with Otsu's
    convention that the ink class is ``0..threshold`` inclusive. Callers must
    therefore test ``value <= threshold`` for ink; using ``<`` would classify the
    darkest ink level as background on a clean two-tone page.

    Used both for the deskew projection profile and for opt-in binarization.
    """

    values = np.clip(gray, 0, 255).astype(np.uint8)
    histogram = np.bincount(values.ravel(), minlength=256).astype(np.float64)
    total = histogram.sum()
    if total == 0:
        return 127

    levels = np.arange(256, dtype=np.float64)
    weight_background = np.cumsum(histogram)
    weight_foreground = total - weight_background
    # Avoid dividing by zero on empty classes.
    valid = (weight_background > 0) & (weight_foreground > 0)
    if not valid.any():
        return 127

    cumulative_mean = np.cumsum(histogram * levels)
    total_mean = cumulative_mean[-1]
    with np.errstate(divide="ignore", invalid="ignore"):
        mean_background = np.where(weight_background > 0, cumulative_mean / weight_background, 0.0)
        mean_foreground = np.where(
            weight_foreground > 0,
            (total_mean - cumulative_mean) / weight_foreground,
            0.0,
        )
        between = weight_background * weight_foreground * (mean_background - mean_foreground) ** 2
    between = np.where(valid, between, -1.0)
    return int(np.argmax(between))


def threshold_mask(gray: np.ndarray) -> np.ndarray:
    """Otsu ink mask, quantized exactly as the threshold was computed.

    ``otsu_threshold`` builds its histogram on ``uint8`` values while callers hold
    float arrays. Comparing a float array against the integer cut is therefore
    wrong at the boundary: a flattened ink tone of 174.096 against a threshold of
    174 produced an *empty* mask, which silently disabled the whole estimator.
    Quantizing first makes the two agree.
    """

    quantized = np.clip(gray, 0, 255).astype(np.uint8)
    mask: np.ndarray = quantized <= otsu_threshold(quantized.astype(np.float32))
    return mask


def _projection_score(binary: np.ndarray) -> float:
    """Normalized variance of the horizontal ink profile.

    Straight text lines produce sharp rows of ink separated by gaps, so the
    profile variance peaks when the page is upright. This is the classic
    projection-profile deskew objective, with one essential correction: the
    variance is divided by the squared mean ink per row.

    Without that normalization the estimator is systematically biased towards
    rotating, because bilinear resampling smears stroke edges and pushes extra
    pixels below the threshold. Measured on the born-digital benchmark pages
    (which cannot be skewed at all) the raw variance rose ~5% at ±0.5 degrees,
    which is exactly the kind of invented correction that would soften every
    glyph on a straight page. The normalized score is flat-topped at zero there
    and still peaks sharply on genuinely skewed scans.
    """

    profile = binary.sum(axis=1, dtype=np.float64)
    if profile.size == 0:
        return 0.0
    mean = profile.mean()
    if mean <= 0:
        return 0.0
    return float(profile.var() / (mean * mean))


_EDGE_SHARPNESS_SCALE = 40.0


def _laplacian_variance(gray: np.ndarray) -> float:
    """Measure edge sharpness via discrete 4-neighbour Laplacian variance."""

    if gray.ndim != 2 or gray.shape[0] < 3 or gray.shape[1] < 3:
        return 1000.0
    laplacian = (
        -4.0 * gray[1:-1, 1:-1]
        + gray[:-2, 1:-1]
        + gray[2:, 1:-1]
        + gray[1:-1, :-2]
        + gray[1:-1, 2:]
    )
    return float(laplacian.var())


def _measure_edge_sharpness(
    flattened: np.ndarray,
    mask: np.ndarray,
    *,
    ink_mean: float,
    paper_mean: float,
) -> tuple[float, float, float | None]:
    """Contrast-normalized, noise-guarded global & local ink-edge sharpness.

    Raw whole-page Laplacian variance conflates blur with low contrast, yellowed
    paper, sparse/thin CJK strokes, and background grain noise. Measuring the
    4-neighbour Laplacian on contrast-normalized ink-edge pixels and subtracting
    the paper-region noise floor isolates true stroke focus; evaluating a 3x3
    grid catches locally out-of-focus regions (e.g. near a book spine).
    """

    if flattened.ndim != 2 or flattened.shape[0] < 9 or flattened.shape[1] < 9:
        return 1000.0, 0.0, None
    separation = max(paper_mean - ink_mean, 20.0)
    normalized = np.clip((flattened - ink_mean) / separation * 255.0, 0.0, 255.0)
    laplacian = (
        -4.0 * normalized[1:-1, 1:-1]
        + normalized[:-2, 1:-1]
        + normalized[2:, 1:-1]
        + normalized[1:-1, :-2]
        + normalized[1:-1, 2:]
    )
    # 1-pixel 8-connected dilation of the ink mask isolates stroke edges without
    # letting blank paper area dilute the score on sparse/thin-stroke pages.
    ink_band = (
        mask[1:-1, 1:-1]
        | mask[:-2, 1:-1]
        | mask[2:, 1:-1]
        | mask[1:-1, :-2]
        | mask[1:-1, 2:]
        | mask[:-2, :-2]
        | mask[:-2, 2:]
        | mask[2:, :-2]
        | mask[2:, 2:]
    )
    if not ink_band.any():
        return 1000.0, 0.0, None
    paper_band = ~ink_band
    noise_var = float(np.var(laplacian[paper_band])) if paper_band.any() else 0.0
    edge_var = float(np.var(laplacian[ink_band]))
    net_global = max(0.0, edge_var - noise_var) / _EDGE_SHARPNESS_SCALE
    noise_level = float(np.sqrt(max(0.0, noise_var)))

    tile_h = laplacian.shape[0] // 3
    tile_w = laplacian.shape[1] // 3
    tile_scores: list[float] = []
    if tile_h >= 8 and tile_w >= 8:
        for row in range(3):
            for col in range(3):
                sl = (
                    slice(row * tile_h, (row + 1) * tile_h),
                    slice(col * tile_w, (col + 1) * tile_w),
                )
                tile_ink = ink_band[sl]
                if int(tile_ink.sum()) < 50:
                    continue
                tile_paper = paper_band[sl]
                tile_edge_var = float(np.var(laplacian[sl][tile_ink]))
                tile_noise_var = (
                    float(np.var(laplacian[sl][tile_paper])) if tile_paper.any() else noise_var
                )
                tile_scores.append(max(0.0, tile_edge_var - tile_noise_var) / _EDGE_SHARPNESS_SCALE)
    local_min = min(tile_scores) if tile_scores else None
    return net_global, noise_level, local_min


def measure_degradation(image: Image.Image) -> PageDegradation:
    """Measure how much restoration a page actually needs.

    Three cheap, explainable quantities on a downscaled copy:

    - ``ink_paper_separation``: mean paper tone minus mean ink tone. Faded scans
      compress this.
    - ``ink_mean``: how dark the strokes reach. Grey ink means a low-contrast
      original.
    - ``background_spread``: the p95-p5 range of per-column background tone.
      A spine shadow or light falloff shows up here; a clean render sits at zero.
    - ``dark_point``: the 5th percentile of ink pixels **at native resolution**.
      Downscaling averages anti-aliased stroke edges into the ink mask and makes
      every good scan look faded, so this one statistic is measured on the full
      raster. It costs about 0.15 s on a 9 megapixel page.
    - ``blur_variance`` & ``short_edge_px``: detect soft/out-of-focus or low-DPI
      old scans so adaptive sharpening and upscaling fire only when needed.
    """

    short_edge_px = min(image.size) if image.size[0] > 0 and image.size[1] > 0 else 0
    gray_full = _to_gray_array(image)
    analysis = _analysis_image(image)
    gray = _to_gray_array(analysis)
    flattened = flatten_illumination(gray)
    mask = threshold_mask(flattened)
    ink = flattened[mask]
    paper = flattened[~mask]
    if ink.size == 0 or paper.size == 0:
        # A blank or saturated page: report neutral values so nothing is applied
        # that would be justified by a meaningless statistic.
        return PageDegradation(
            ink_mean=0.0,
            paper_mean=255.0,
            background_spread=0.0,
            ink_paper_separation=255.0,
            dark_point=0.0,
            blur_variance=1000.0,
            short_edge_px=short_edge_px,
            noise_level=0.0,
            local_blur_variance=None,
        )
    ink_mean = float(ink.mean())
    paper_mean = float(paper.mean())
    blur_variance, noise_level, local_blur_variance = _measure_edge_sharpness(
        flattened,
        mask,
        ink_mean=ink_mean,
        paper_mean=paper_mean,
    )
    # Measured on the raw (not flattened) page: flattening removes exactly the
    # uneven illumination this statistic exists to detect.
    per_column = np.percentile(gray, 90, axis=0)
    spread = float(np.percentile(per_column, 95) - np.percentile(per_column, 5))
    full_mask = threshold_mask(flatten_illumination(gray_full))
    full_ink = gray_full[full_mask]
    dark_point = float(np.percentile(full_ink, 5)) if full_ink.size else 0.0
    return PageDegradation(
        ink_mean=ink_mean,
        paper_mean=paper_mean,
        background_spread=max(0.0, spread),
        ink_paper_separation=paper_mean - ink_mean,
        dark_point=dark_point,
        blur_variance=blur_variance,
        short_edge_px=short_edge_px,
        noise_level=noise_level,
        local_blur_variance=local_blur_variance,
    )


def flatten_illumination(gray: np.ndarray) -> np.ndarray:
    """Remove column-wise illumination before measuring or binarizing.

    A spine shadow darkens one side of the page. With a single global threshold
    that side loses ink while the lit side gains it, which biases the projection
    profile and made the deskew estimator rotate a perfectly straight page by the
    full search limit. Dividing each column by its own background level (the 95th
    percentile of that column, i.e. its paper tone) equalizes the two sides before
    any threshold is applied.

    Returns a float array in 0..255 that keeps each column's tonal range.
    """

    if gray.ndim != 2 or gray.size == 0:
        return gray
    background = np.percentile(gray, 95, axis=0)
    background = np.maximum(background, 1.0)
    flattened: np.ndarray = np.clip(gray / background * 255.0, 0, 255)
    return flattened


def _analysis_image(image: Image.Image) -> Image.Image:
    scaled = image.convert("L")
    width, height = scaled.size
    longest = max(width, height)
    if longest <= _MAX_ANALYSIS_EDGE:
        return scaled
    ratio = _MAX_ANALYSIS_EDGE / longest
    return scaled.resize(
        (max(1, int(width * ratio)), max(1, int(height * ratio))),
        Image.Resampling.BILINEAR,
    )


def estimate_skew_degrees(
    image: Image.Image, *, max_skew_degrees: float, step: float = _SKEW_STEP_DEGREES
) -> float:
    """Estimate page skew in degrees (positive = counter-clockwise).

    Returns ``0.0`` when the page is not measurably skewed, so an upright page is
    never rotated on noise.
    """

    if max_skew_degrees <= 0:
        return 0.0
    analysis = _analysis_image(image)
    binary = threshold_mask(flatten_illumination(_to_gray_array(analysis)))
    upright = _projection_score(binary)

    best_angle = 0.0
    best_score = upright
    steps = round(max_skew_degrees / step)
    for index in range(1, steps + 1):
        for sign in (1.0, -1.0):
            angle = sign * index * step
            rotated_gray = _to_gray_array(
                analysis.rotate(angle, resample=Image.Resampling.BILINEAR, fillcolor=255)
            )
            score = _projection_score(threshold_mask(flatten_illumination(rotated_gray)))
            if score > best_score:
                best_score = score
                best_angle = angle

    # Stage 2: sub-degree refinement around the winning coarse angle — including
    # 0.0° so genuine small tilts (< step / 2, e.g. ±0.1°..±0.4°) are detected.
    fine_step = 0.1
    if step > fine_step:
        center = best_angle
        half_span = max(1, round((step - fine_step) / fine_step))
        for delta_steps in range(-half_span, half_span + 1):
            if delta_steps == 0:
                continue
            candidate = round(center + delta_steps * fine_step, 2)
            if abs(candidate) > max_skew_degrees or candidate == 0.0:
                continue
            rotated_gray = _to_gray_array(
                analysis.rotate(candidate, resample=Image.Resampling.BILINEAR, fillcolor=255)
            )
            score = _projection_score(threshold_mask(flatten_illumination(rotated_gray)))
            if score > best_score:
                best_score = score
                best_angle = candidate

    if upright <= 0:
        return best_angle
    if best_score < upright * _MIN_SKEW_GAIN:
        return 0.0
    return best_angle


def _deskew(image: Image.Image, measured: float) -> tuple[Image.Image, dict[str, str]]:
    if measured == 0.0:
        return image, {"skew": "0.0"}
    corrected = image.rotate(
        measured,
        resample=Image.Resampling.BICUBIC,
        expand=False,
        fillcolor=_page_fill(image),
    )
    return corrected, {"skew": f"{measured:.2f}"}


def _page_fill(image: Image.Image) -> tuple[int, ...]:
    """Fill colour for exposed corners: the page's own modal background tone."""

    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    if gray.size == 0:
        return (255, 255, 255)
    histogram = np.bincount(gray.ravel(), minlength=256)
    background = int(np.argmax(histogram))
    if image.mode in {"RGB", "RGBA"}:
        return (background, background, background)
    return (background,)


def _deshadow(image: Image.Image) -> tuple[Image.Image, dict[str, str]]:
    """Remove low-frequency illumination by dividing out a blurred background.

    A book spine casts a soft gradient that Otsu alone cannot fix; dividing by a
    heavily blurred copy flattens it while keeping stroke contrast.
    """

    gray = image.convert("L")
    width, height = gray.size
    radius = max(8, max(width, height) // 20)
    background = gray.filter(ImageFilter.GaussianBlur(radius=radius))
    background_array = np.asarray(background, dtype=np.float32)
    background_array = np.maximum(background_array, 1.0)
    normalized = np.clip(
        np.asarray(gray, dtype=np.float32) / background_array * 255.0, 0, 255
    ).astype(np.uint8)
    return Image.fromarray(normalized, mode="L"), {"background_radius": str(radius)}


def _upscale(image: Image.Image, min_short_edge: int) -> tuple[Image.Image, dict[str, str]]:
    """Bicubic upscale for low-DPI scans, capped at 2.0x to avoid memory spikes."""

    width, height = image.size
    short_edge = min(width, height)
    if short_edge <= 0 or short_edge >= min_short_edge:
        return image, {"scale": "1.00"}
    scale = min(2.0, min_short_edge / short_edge)
    new_size = (max(1, round(width * scale)), max(1, round(height * scale)))
    resized = image.resize(new_size, Image.Resampling.BICUBIC)
    return resized, {"scale": f"{scale:.2f}", "size": f"{new_size[0]}x{new_size[1]}"}


def _sharpen(image: Image.Image, percent: int) -> tuple[Image.Image, dict[str, str]]:
    """Gentle unsharp mask to crisp soft strokes without erasing greyscale tone."""

    sharpened = image.filter(ImageFilter.UnsharpMask(radius=1.5, percent=percent, threshold=3))
    return sharpened, {"percent": str(percent)}


def _denoise(image: Image.Image, size: int) -> tuple[Image.Image, dict[str, str]]:
    return image.filter(ImageFilter.MedianFilter(size=size)), {"median_size": str(size)}


def _contrast(image: Image.Image, cutoff: float) -> tuple[Image.Image, dict[str, str]]:
    return ImageOps.autocontrast(image.convert("L"), cutoff=cutoff), {"cutoff": f"{cutoff:g}"}


def _binarize(image: Image.Image) -> tuple[Image.Image, dict[str, str]]:
    gray = image.convert("L")
    flattened = flatten_illumination(_to_gray_array(gray))
    ink = threshold_mask(flattened)
    binary = np.where(ink, 0, 255).astype(np.uint8)
    return Image.fromarray(binary, mode="L"), {"otsu_threshold": str(otsu_threshold(flattened))}


def _crop_border(image: Image.Image, threshold: int) -> tuple[Image.Image, dict[str, str]]:
    """Trim uniform margins, keeping a small safety border.

    Scanners often capture a wide grey gutter or desk edge. Cropping it stops
    the engines from wasting detection on it, but the crop must stay conservative
    so page-furniture detection still sees the real page frame.
    """

    gray = np.asarray(image.convert("L"), dtype=np.uint8)
    if gray.size == 0:
        return image, {"crop": "none"}
    background = int(np.argmax(np.bincount(gray.ravel(), minlength=256)))
    ink = np.abs(gray.astype(np.int16) - background) > threshold
    if not ink.any():
        return image, {"crop": "none"}
    rows = np.flatnonzero(ink.any(axis=1))
    columns = np.flatnonzero(ink.any(axis=0))
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    left, right = int(columns[0]), int(columns[-1]) + 1

    margin = max(4, int(min(gray.shape) * 0.01))
    top = max(0, top - margin)
    left = max(0, left - margin)
    bottom = min(gray.shape[0], bottom + margin)
    right = min(gray.shape[1], right + margin)
    if (left, top, right, bottom) == (0, 0, gray.shape[1], gray.shape[0]):
        return image, {"crop": "none"}
    return image.crop((left, top, right, bottom)), {"crop": f"{left},{top},{right},{bottom}"}


def apply_preprocess(
    image_bytes: bytes,
    settings: PreprocessSettings,
    *,
    page_index: int = 0,
) -> tuple[bytes, PreprocessOutcome]:
    """Apply ``settings`` to an encoded page and return PNG bytes plus evidence.

    The output is always PNG so downstream stages see a lossless raster; JPEG
    re-encoding would add compression artefacts to the very strokes the OCR
    engine has to resolve.
    """

    if not image_bytes:
        raise PreprocessError("preprocess input image is empty")
    try:
        with Image.open(BytesIO(image_bytes)) as opened:
            image = opened.convert("L")
            image.load()
    except Exception as exc:
        raise PreprocessError(f"cannot decode page raster: {exc}") from exc

    degradation = measure_degradation(image)
    operations = refine_operations(settings, degradation)
    planned = settings.operations
    skipped = [operation.value for operation in planned if operation not in operations]
    applied: list[PreprocessOperation] = []
    local_blur_note = (
        f";local_blur_variance={degradation.local_blur_variance:.1f}"
        if degradation.local_blur_variance is not None
        else ""
    )
    notes: dict[str, str] = {
        "measured": (
            f"ink_mean={degradation.ink_mean:.1f};"
            f"paper_mean={degradation.paper_mean:.1f};"
            f"background_spread={degradation.background_spread:.1f};"
            f"separation={degradation.ink_paper_separation:.1f};"
            f"dark_point={degradation.dark_point:.1f};"
            f"blur_variance={degradation.blur_variance:.1f};"
            f"noise_level={degradation.noise_level:.1f};"
            f"short_edge_px={degradation.short_edge_px}"
            f"{local_blur_note}"
        )
    }
    if skipped:
        notes["skipped"] = "page is clean enough to skip restoration: " + ",".join(skipped)
    measured_skew = 0.0

    try:
        for operation in operations:
            if operation is PreprocessOperation.UPSCALE:
                image, detail = _upscale(image, settings.min_short_edge)
                if detail.get("scale") == "1.00":
                    notes[operation.value] = "scale=1.00"
                    continue
            elif operation is PreprocessOperation.DESKEW:
                measured_skew = estimate_skew_degrees(
                    image, max_skew_degrees=settings.max_skew_degrees
                )
                image, detail = _deskew(image, measured_skew)
                if measured_skew == 0.0:
                    # The page was measured and found straight. Record the
                    # measurement, but do not claim a transform that did not
                    # happen: ``applied`` is evidence, not intent.
                    applied_skew_note = "; ".join(f"{key}={value}" for key, value in detail.items())
                    notes[operation.value] = applied_skew_note
                    continue
            elif operation is PreprocessOperation.DESHADOW:
                image, detail = _deshadow(image)
            elif operation is PreprocessOperation.DENOISE:
                image, detail = _denoise(image, settings.denoise_size)
            elif operation is PreprocessOperation.SHARPEN:
                image, detail = _sharpen(image, settings.sharpen_percent)
            elif operation is PreprocessOperation.CONTRAST:
                image, detail = _contrast(image, settings.contrast_cutoff)
            elif operation is PreprocessOperation.BINARIZE:
                image, detail = _binarize(image)
            elif operation is PreprocessOperation.CROP_BORDER:
                image, detail = _crop_border(image, settings.border_threshold)
            else:  # pragma: no cover - guarded by the enum
                raise PreprocessError(f"unsupported preprocess operation: {operation}")
            applied.append(operation)
            notes[operation.value] = "; ".join(f"{key}={value}" for key, value in detail.items())

        buffer = BytesIO()
        image.save(buffer, format="PNG", optimize=False, compress_level=6)
        data = buffer.getvalue()
    except PreprocessError:
        raise
    except Exception as exc:
        raise PreprocessError(f"preprocessing failed: {exc}") from exc

    outcome = PreprocessOutcome(
        page_index=page_index,
        settings=settings,
        applied=tuple(applied),
        measured_skew_degrees=measured_skew,
        output_sha256=_sha256(data),
        notes=notes,
    )
    return data, outcome


def preprocess_file(
    source: Path,
    destination: Path,
    settings: PreprocessSettings,
    *,
    page_index: int = 0,
) -> PreprocessOutcome:
    """Preprocess ``source`` into ``destination`` atomically.

    The destination is replaced via a temporary file so an interrupted run never
    leaves a half-written raster that later looks like valid evidence.
    """

    data, outcome = apply_preprocess(Path(source).read_bytes(), settings, page_index=page_index)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp")
    try:
        temporary.write_bytes(data)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return outcome
