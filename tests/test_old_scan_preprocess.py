"""Tests for aged/noisy scan preprocessing: upscale, sharpen, coarse-to-fine deskew, presets."""

from __future__ import annotations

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
