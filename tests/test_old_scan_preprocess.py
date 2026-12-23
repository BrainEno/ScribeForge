"""Tests for aged/noisy scan preprocessing: upscale, sharpen, coarse-to-fine deskew, presets."""

from __future__ import annotations

import io
from io import BytesIO

from PIL import Image, ImageDraw, ImageFilter

from scribeforge.adapters.image_preprocess import (
    apply_preprocess,
    estimate_skew_degrees,
    measure_degradation,
)
from scribeforge.domain.preprocess import (
    PageDegradation,
    PreprocessOperation,
    PreprocessSettings,
    old_book_settings,
    plan_operations,
    refine_operations,
)


def _draw_text_lines(
    size: tuple[int, int] = (900, 1200),
    *,
    bg: int = 245,
    fg: int = 20,
    rotate_deg: float = 0.0,
    blur_radius: float = 0.0,
) -> Image.Image:
    img = Image.new("L", size, color=bg)
    draw = ImageDraw.Draw(img)
    w, h = size
    for y in range(120, h - 120, 48):
        draw.rectangle((80, y, w - 80, y + 10), fill=fg)
    if rotate_deg:
        img = img.rotate(rotate_deg, resample=Image.Resampling.BICUBIC, fillcolor=bg)
    if blur_radius > 0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur_radius))
    return img.convert("RGB")


def test_old_book_settings_enables_adaptive_restoration() -> None:
    settings = old_book_settings()
    assert settings.adapt_to_page is True
    assert settings.enabled(PreprocessOperation.UPSCALE)
    assert settings.enabled(PreprocessOperation.SHARPEN)
    assert settings.enabled(PreprocessOperation.DESKEW)
    assert settings.enabled(PreprocessOperation.DESHADOW)
    assert settings.enabled(PreprocessOperation.CONTRAST)
    assert settings.min_short_edge == 1200
    assert settings.sharpen_percent == 110


def test_plan_operations_respects_order_with_upscale_and_sharpen() -> None:
    settings = PreprocessSettings(
        operations=(
            PreprocessOperation.BINARIZE,
            PreprocessOperation.SHARPEN,
            PreprocessOperation.CONTRAST,
            PreprocessOperation.DENOISE,
            PreprocessOperation.DESHADOW,
            PreprocessOperation.DESKEW,
            PreprocessOperation.UPSCALE,
        )
    )
    planned = plan_operations(settings)
    assert planned == (
        PreprocessOperation.UPSCALE,
        PreprocessOperation.DESKEW,
        PreprocessOperation.DESHADOW,
        PreprocessOperation.DENOISE,
        PreprocessOperation.SHARPEN,
        PreprocessOperation.CONTRAST,
        PreprocessOperation.BINARIZE,
    )


def test_refine_operations_triggers_upscale_and_sharpen_only_when_degraded() -> None:
    settings = old_book_settings()
    clean = PageDegradation(
        ink_mean=20.0,
        paper_mean=245.0,
        background_spread=1.0,
        ink_paper_separation=225.0,
        dark_point=10.0,
        blur_variance=850.0,
        short_edge_px=2000,
    )
    assert refine_operations(settings, clean) == (PreprocessOperation.DESKEW,)

    degraded = PageDegradation(
        ink_mean=110.0,
        paper_mean=210.0,
        background_spread=12.0,
        ink_paper_separation=100.0,
        dark_point=95.0,
        blur_variance=40.0,
        short_edge_px=700,
    )
    refined = refine_operations(settings, degraded)
    assert PreprocessOperation.UPSCALE in refined
    assert PreprocessOperation.SHARPEN in refined
    assert PreprocessOperation.DESKEW in refined
    assert PreprocessOperation.DESHADOW in refined
    assert PreprocessOperation.CONTRAST in refined


def test_measure_degradation_captures_blur_and_short_edge() -> None:
    sharp_img = _draw_text_lines((1400, 1800), blur_radius=0.0)
    blurry_small = _draw_text_lines((600, 800), blur_radius=2.5)

    sharp_deg = measure_degradation(sharp_img)
    blurry_deg = measure_degradation(blurry_small)

    assert sharp_deg.short_edge_px == 1400
    assert blurry_deg.short_edge_px == 600
    assert blurry_deg.needs_upscale is True
    assert sharp_deg.needs_upscale is False
    assert blurry_deg.blur_variance < sharp_deg.blur_variance


def _to_png(image: Image.Image) -> bytes:
    buf = BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def test_apply_preprocess_upscale_caps_at_2x_and_sharpen_runs() -> None:
    small = _draw_text_lines((500, 700), blur_radius=1.5)
    settings = PreprocessSettings(
        operations=(PreprocessOperation.UPSCALE, PreprocessOperation.SHARPEN),
        adapt_to_page=False,
        min_short_edge=1400,
        sharpen_percent=120,
    )
    out_bytes, outcome = apply_preprocess(_to_png(small), settings)
    with Image.open(BytesIO(out_bytes)) as result_img:
        # 500 * 2.0 = 1000 (capped at 2x), 700 * 2.0 = 1400
        assert result_img.size == (1000, 1400)
    assert PreprocessOperation.UPSCALE in outcome.applied
    assert PreprocessOperation.SHARPEN in outcome.applied


def test_apply_preprocess_upscale_skips_when_already_large_enough() -> None:
    large = _draw_text_lines((1300, 1700))
    settings = PreprocessSettings(
        operations=(PreprocessOperation.UPSCALE,),
        adapt_to_page=False,
        min_short_edge=1200,
    )
    out_bytes, _outcome = apply_preprocess(_to_png(large), settings)
    with Image.open(BytesIO(out_bytes)) as result_img:
        assert result_img.size == (1300, 1700)


def test_estimate_skew_coarse_to_fine_recovers_sub_degree_angle() -> None:
    tilted = _draw_text_lines((900, 1100), rotate_deg=2.3)
    estimated = estimate_skew_degrees(tilted, max_skew_degrees=5.0)
    assert abs(estimated - (-2.3)) <= 0.45 or abs(estimated - 2.3) <= 0.45


# ---------------------------------------------------------------------------
# Engineering rework tests: sub-degree deskew, multi-signal blur, CLI presets
# ---------------------------------------------------------------------------


def _make_synthetic_scan(
    *,
    w: int = 1200,
    h: int = 1600,
    bg: int = 250,
    ink: int = 15,
    angle: float = 0.0,
    blur: float = 0.0,
    noise: float = 0.0,
    thin: bool = False,
    bleed: bool = False,
    local_blur: bool = False,
    lines_only: bool = False,
) -> Image.Image:
    import numpy as np

    img = Image.new("L", (w, h), bg)
    draw = ImageDraw.Draw(img)
    if lines_only:
        for y in range(140, h - 140, 38):
            draw.rectangle([120, y, w - 120, y + 10], fill=ink)
    else:
        stroke = 2 if thin else 5
        for y in range(120, h - 120, 42):
            for x in range(90, w - 90, 28):
                draw.rectangle([x, y, x + (14 if thin else 18), y + stroke], fill=ink)
                draw.rectangle([x + 6, y, x + 6 + stroke, y + 18], fill=ink)
    if bleed:
        ghost = Image.new("L", (w, h), 255)
        gd = ImageDraw.Draw(ghost)
        for y in range(135, h - 120, 42):
            gd.rectangle([100, y, w - 100, y + 14], fill=215)
        ghost = ghost.filter(ImageFilter.GaussianBlur(radius=2.0))
        img = Image.fromarray(np.minimum(np.asarray(img), np.asarray(ghost)))
    if angle != 0.0:
        img = img.rotate(-angle, resample=Image.Resampling.BICUBIC, fillcolor=bg)
    if blur > 0.0:
        img = img.filter(ImageFilter.GaussianBlur(radius=blur))
    if local_blur:
        arr = np.asarray(img).copy()
        blurred = np.asarray(img.filter(ImageFilter.GaussianBlur(radius=2.8)))
        arr[:, : w // 3] = blurred[:, : w // 3]
        img = Image.fromarray(arr)
    if noise > 0.0:
        rng = np.random.default_rng(42)
        noisy = np.clip(
            np.asarray(img, dtype=np.float32) + rng.normal(0.0, noise, (h, w)), 0, 255
        ).astype(np.uint8)
        img = Image.fromarray(noisy)
    return img


def test_stage2_deskew_detects_subdegree_and_preserves_upright() -> None:
    """Fine search must detect ±0.1°..±0.4° tilts even when coarse best is 0.0°."""

    # Truly upright page must stay 0.0° (zero false rotation).
    assert (
        estimate_skew_degrees(
            _make_synthetic_scan(angle=0.0, lines_only=True), max_skew_degrees=8.0
        )
        == 0.0
    )

    for target in (0.1, -0.1, 0.2, -0.2, 0.4, -0.4, 0.6, -0.6, 2.3, -2.3):
        estimated = estimate_skew_degrees(
            _make_synthetic_scan(angle=target, lines_only=True),
            max_skew_degrees=8.0,
        )
        assert abs(estimated - target) <= 0.15, f"target={target}, got={estimated}"


def test_stage2_deskew_low_contrast_and_noisy_scans() -> None:
    for kw in ({"bg": 195, "ink": 145}, {"noise": 20.0}):
        upright = estimate_skew_degrees(
            _make_synthetic_scan(angle=0.0, lines_only=True, **kw), max_skew_degrees=8.0
        )
        assert upright == 0.0
        for target in (0.2, -0.4, 2.3):
            est = estimate_skew_degrees(
                _make_synthetic_scan(angle=target, lines_only=True, **kw),
                max_skew_degrees=8.0,
            )
            assert abs(est - target) <= 0.2, f"kw={kw}, target={target}, got={est}"


def test_blur_detection_avoids_false_positives_and_catches_global_and_local_blur() -> None:
    """Sharp low-contrast, yellowed, noisy, bleed-through, and thin-CJK scans must not sharpen."""

    sharp_cases = [
        ("sharp_hires", _make_synthetic_scan(w=1800, h=2400)),
        ("low_contrast_sharp", _make_synthetic_scan(bg=195, ink=145)),
        ("yellowed_sharp", _make_synthetic_scan(bg=210, ink=55)),
        ("high_grain_sharp", _make_synthetic_scan(noise=25.0)),
        ("bleed_sharp", _make_synthetic_scan(bleed=True)),
        ("thin_cjk_sharp", _make_synthetic_scan(thin=True)),
    ]
    for name, img in sharp_cases:
        deg = measure_degradation(img)
        assert not deg.needs_sharpen, f"{name} falsely triggered sharpen: {deg}"

    # Global blur and local blur (1/3 of page out of focus) MUST trigger sharpen.
    global_blur_deg = measure_degradation(_make_synthetic_scan(blur=2.0))
    assert global_blur_deg.needs_sharpen, f"global blur missed: {global_blur_deg}"

    local_blur_deg = measure_degradation(_make_synthetic_scan(local_blur=True))
    assert local_blur_deg.needs_sharpen, f"local blur missed: {local_blur_deg}"
    assert local_blur_deg.local_blur_variance is not None
    assert local_blur_deg.local_blur_variance < 140.0


def test_adaptive_preprocess_evidence_error_reporting_and_cli_preset() -> None:
    import pytest

    from scribeforge.adapters.image_preprocess import PreprocessError
    from scribeforge.cli._common import _preprocess_settings
    from scribeforge.cli._parser import build_parser

    # Empty/corrupt bytes must raise PreprocessError explicitly.
    with pytest.raises(PreprocessError):
        apply_preprocess(b"", old_book_settings())
    with pytest.raises(PreprocessError):
        apply_preprocess(b"not-an-image", old_book_settings())

    # High-res clean sharp scan with old_book_settings is NOT upscaled or sharpened,
    # and measured diagnostics are recorded in outcome evidence.
    clean_buf = io.BytesIO()
    _make_synthetic_scan(w=1600, h=2000).save(clean_buf, format="PNG")
    out_bytes, outcome = apply_preprocess(clean_buf.getvalue(), old_book_settings())
    assert out_bytes
    assert PreprocessOperation.UPSCALE not in outcome.applied
    assert PreprocessOperation.SHARPEN not in outcome.applied
    measured = outcome.notes["measured"]
    assert "blur_variance=" in measured
    assert "noise_level=" in measured
    assert "short_edge_px=1600" in measured
    evidence = outcome.as_evidence()
    assert evidence["settings"]["min_short_edge"] == 1200  # type: ignore[index]

    # CLI --preprocess-preset wires old_book_settings() and passthrough_settings().
    parser = build_parser()
    args_old = parser.parse_args(["process", "book.pdf", "--preprocess-preset", "old-book"])
    settings_old = _preprocess_settings(args_old)
    assert settings_old is not None
    assert PreprocessOperation.UPSCALE in settings_old.operations
    assert PreprocessOperation.SHARPEN in settings_old.operations

    args_pass = parser.parse_args(["process", "book.pdf", "--preprocess-preset", "passthrough"])
    settings_pass = _preprocess_settings(args_pass)
    assert settings_pass is not None
    assert settings_pass.operations == ()
