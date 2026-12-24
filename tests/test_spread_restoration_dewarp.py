"""Comprehensive tests for two-page spread splitting, old-book restoration, and dewarping."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image, ImageDraw

from scribeforge.adapters.dewarp import (
    DewarpConfig,
    dewarp_page_image,
    estimate_spine_curve,
)
from scribeforge.adapters.restoration import (
    AdaptiveThresholdMethod,
    RestorationConfig,
    RestorationPreset,
    assess_scan_quality,
    despeckle_binary_mask,
    detect_dark_border_crop,
    neutralize_paper_yellowing,
    preset_restoration_config,
    restore_old_scan,
    sauvola_binarize,
    suppress_bleed_through,
    suppress_color_stamps,
    wolf_jolion_binarize,
)
from scribeforge.adapters.spread_splitter import split_spread_image
from scribeforge.domain.ocr import BoundingBox
from scribeforge.domain.spread import (
    SpreadConfidenceLevel,
    SpreadReadingOrder,
    SpreadSplitConfig,
    compute_split_regions,
)


def _draw_text_lines(
    img: Image.Image,
    *,
    x0: int,
    x1: int,
    y_start: int = 80,
    y_end: int | None = None,
    line_step: int = 34,
    ink_color: tuple[int, int, int] = (25, 25, 25),
    stroke_h: int = 9,
) -> None:
    draw = ImageDraw.Draw(img)
    end = y_end if y_end is not None else img.height - 80
    for y in range(y_start, end, line_step):
        # Draw segmented word-like blocks to mimic real horizontal text strokes.
        x = x0
        while x < x1 - 24:
            seg = min(38, x1 - x)
            draw.rectangle((x, y, x + seg, y + stroke_h), fill=ink_color)
            x += seg + 10


def _make_spread_image(
    width: int = 1200,
    height: int = 800,
    *,
    split_x: int = 600,
    binding_shadow: bool = True,
) -> Image.Image:
    img = Image.new("RGB", (width, height), (242, 236, 220))
    _draw_text_lines(img, x0=70, x1=split_x - 55)
    _draw_text_lines(img, x0=split_x + 55, x1=width - 70)
    if binding_shadow:
        arr = np.asarray(img, dtype=np.float32)
        xs = np.arange(width, dtype=np.float32)
        shadow = np.exp(-((xs - float(split_x)) ** 2) / (2.0 * 24.0**2))
        arr -= shadow[None, :, None] * 115.0
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), mode="RGB")
    return img


def test_spread_splitter_detects_shadowed_double_page_spread() -> None:
    spread = _make_spread_image(1200, 800, split_x=610, binding_shadow=True)
    result = split_spread_image(spread)

    assert result.analysis.is_spread is True
    assert abs(result.analysis.split_x - 610) <= 25
    assert result.analysis.shadow_depth > 0.15
    assert result.analysis.confidence in (
        SpreadConfidenceLevel.MEDIUM,
        SpreadConfidenceLevel.HIGH,
    )
    assert len(result.pages) == 2
    assert result.regions[0].logical_side == "left"
    assert result.regions[1].logical_side == "right"


def test_spread_splitter_respects_rtl_vertical_cjk_reading_order() -> None:
    spread = _make_spread_image(1200, 800, split_x=600, binding_shadow=False)
    cfg = SpreadSplitConfig(reading_order=SpreadReadingOrder.RIGHT_TO_LEFT)
    result = split_spread_image(spread, cfg)

    assert result.analysis.is_spread is True
    assert len(result.pages) == 2
    assert result.regions[0].logical_side == "right"
    assert result.regions[0].reading_rank == 0
    assert result.regions[1].logical_side == "left"
    assert result.regions[1].reading_rank == 1

    mapped = result.regions[0].map_box_to_source(BoundingBox(x=0.1, y=0.2, width=0.5, height=0.1))
    assert mapped.x > 0.5
    assert mapped.width < 0.3


def test_spread_splitter_never_splits_portrait_or_continuous_landscape_page() -> None:
    portrait = Image.new("RGB", (600, 900), (245, 245, 245))
    _draw_text_lines(portrait, x0=50, x1=550)
    portrait_res = split_spread_image(portrait)
    assert portrait_res.analysis.is_spread is False
    assert len(portrait_res.pages) == 1

    wide_single = Image.new("RGB", (1100, 750), (245, 245, 245))
    _draw_text_lines(wide_single, x0=60, x1=1040)
    wide_res = split_spread_image(wide_single)
    assert wide_res.analysis.is_spread is False
    assert len(wide_res.pages) == 1
    assert compute_split_regions(wide_res.analysis)[0].logical_side == "full"


def test_spread_config_validation() -> None:
    with pytest.raises(ValueError):
        SpreadSplitConfig(min_aspect_ratio=0.9)
    with pytest.raises(ValueError):
        SpreadSplitConfig(search_band_start=0.7, search_band_end=0.6)
    with pytest.raises(ValueError):
        SpreadSplitConfig(min_gutter_score=1.5)


def test_sauvola_and_wolf_jolion_binarize_uneven_shadowed_page() -> None:
    h, w = 320, 480
    # Create uneven gradient illumination (left dark 120, right bright 240) + crisp text bars.
    grad = np.linspace(125.0, 242.0, w, dtype=np.float32)[None, :] * np.ones(
        (h, 1), dtype=np.float32
    )
    for y in range(40, 280, 36):
        grad[y : y + 8, 40 : w - 40] = np.maximum(15.0, grad[y : y + 8, 40 : w - 40] - 95.0)

    s_bin = sauvola_binarize(grad, window_size=31, k=0.25)
    w_bin = wolf_jolion_binarize(grad, window_size=31, k=0.25)

    assert set(np.unique(s_bin)).issubset({0, 255})
    assert set(np.unique(w_bin)).issubset({0, 255})
    # Both left (shadowed) and right (bright) text strokes must be recovered as ink (0).
    assert np.mean(s_bin[42:46, 60:140] == 0) > 0.7
    assert np.mean(s_bin[42:46, 320:420] == 0) > 0.7
    assert np.mean(w_bin[42:46, 60:140] == 0) > 0.7
    assert np.mean(w_bin[42:46, 320:420] == 0) > 0.7


def test_color_stamp_and_yellowing_suppression() -> None:
    img = Image.new("RGB", (320, 240), (236, 222, 182))  # yellowed paper
    draw = ImageDraw.Draw(img)
    draw.rectangle((40, 50, 260, 62), fill=(30, 28, 25))  # black ink
    draw.ellipse((190, 120, 255, 185), fill=(210, 40, 35))  # red library stamp

    cleaned, removed = suppress_color_stamps(img, chroma_threshold=40.0)
    assert removed > 1500
    arr = np.asarray(cleaned)
    # Red stamp center is now paper-like, black ink remains dark.
    assert int(arr[150, 220, 0]) > 200 and int(arr[150, 220, 1]) > 190
    assert int(arr[55, 100, 0]) < 60

    neutral = neutralize_paper_yellowing(cleaned)
    n_arr = np.asarray(neutral)
    assert abs(int(n_arr[20, 20, 0]) - int(n_arr[20, 20, 2])) <= 12


def test_bleed_through_despeckle_and_border_crop() -> None:
    h, w = 300, 400
    gray = np.full((h, w), 235.0, dtype=np.float32)
    # Dark scanner borders on left & top.
    gray[:, :24] = 18.0
    gray[:20, :] = 15.0
    crop = detect_dark_border_crop(gray, dark_threshold=55, safety_pad_px=4)
    assert crop.left >= 24
    assert crop.top >= 20
    assert crop.right == w and crop.bottom == h

    # Front ink (dark, sharp) vs bleed-through ghost (mid-gray, soft).
    page = np.full((240, 320), 236.0, dtype=np.float32)
    page[60:68, 40:280] = 28.0
    page[110:124, 60:260] = 182.0  # faint bleed-through band
    suppressed, count = suppress_bleed_through(page, strength=0.75, window_size=31)
    assert count > 500
    assert float(np.mean(suppressed[114:120, 100:200])) > 210.0
    assert float(np.mean(suppressed[62:66, 100:200])) < 60.0

    # Despeckle isolated 2x2 dust specks while keeping large text bar intact.
    speckled = np.full((200, 240), 245.0, dtype=np.float32)
    speckled[80:90, 40:200] = 20.0
    speckled[20:22, 30:32] = 15.0
    speckled[160:162, 190:192] = 10.0
    clean, speck_count = despeckle_binary_mask(speckled, max_speck_area=10)
    assert speck_count == 2
    assert float(clean[20, 30]) > 200.0
    assert float(clean[85, 100]) < 40.0


def test_restore_old_scan_end_to_end_improves_aged_page() -> None:
    img = Image.new("RGB", (420, 320), (228, 210, 165))
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, 22, 320), fill=(15, 15, 15))
    _draw_text_lines(img, x0=55, x1=370, y_start=45, y_end=280, ink_color=(40, 36, 32))
    draw.ellipse((280, 180, 330, 230), fill=(200, 35, 35))

    report = assess_scan_quality(img)
    assert "yellowed_aged_paper" in report.issues
    assert report.to_dict()["overall_score"] >= 0.0

    cfg = preset_restoration_config(RestorationPreset.AGED_YELLOWED)
    outcome = restore_old_scan(img, cfg)
    assert "crop_dark_borders" in outcome.applied_steps
    assert "neutralize_yellowing" in outcome.applied_steps
    assert outcome.quality_after.yellowing_index < outcome.quality_before.yellowing_index
    assert outcome.to_dict()["crop_box"]["left"] >= 22

    # Ensure every preset constructs a valid config.
    for preset in RestorationPreset:
        c = preset_restoration_config(preset)
        assert isinstance(c, RestorationConfig)

    # Wolf-Jolion preset path
    wolf_outcome = restore_old_scan(
        img, preset_restoration_config(RestorationPreset.BLEED_THROUGH_HEAVY)
    )
    assert "wolf_jolion_binarize" in wolf_outcome.applied_steps
    assert AdaptiveThresholdMethod.SAUVOLA.value == "sauvola"


def test_dewarp_corrects_curved_baselines_and_leaves_flat_page_untouched() -> None:
    # 1. Flat page must not trigger dewarping.
    flat = Image.new("RGB", (600, 500), (248, 248, 248))
    _draw_text_lines(flat, x0=50, x1=550, y_start=50, y_end=450, line_step=30)
    flat_res = dewarp_page_image(flat)
    assert flat_res.applied is False
    assert flat_res.estimate.should_dewarp is False

    # 2. Synthetically curved page (parabolic spine bend of ~12px at edges).
    w, h = 600, 500
    curved_arr = np.full((h, w, 3), 248, dtype=np.uint8)
    for base_y in range(60, 440, 32):
        for x in range(45, w - 45):
            xn = (x / float(w)) - 0.5
            dy = round(48.0 * (xn**2))  # ~12px curve at edges
            y = base_y + dy
            if 0 <= y < h - 7:
                curved_arr[y : y + 7, x] = (24, 24, 24)
    curved = Image.fromarray(curved_arr, mode="RGB")

    est = estimate_spine_curve(curved, DewarpConfig(min_curve_px=2.5))
    assert est.should_dewarp is True
    assert est.max_displacement_px >= 4.0

    dewarped = dewarp_page_image(curved, DewarpConfig(min_curve_px=2.5))
    assert dewarped.applied is True
    # Re-estimating curvature on the dewarped result should show dramatically flatter baselines.
    est_after = estimate_spine_curve(dewarped.image, DewarpConfig(min_curve_px=2.5))
    assert est_after.max_displacement_px < est.max_displacement_px * 0.6
