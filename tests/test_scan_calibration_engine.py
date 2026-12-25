"""Unit and integration tests for multi-page adaptive scan calibration."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from scribeforge.adapters.restoration import RestorationPreset
from scribeforge.domain.scan_calibration_engine import (
    calibrate_scan_presets,
    select_representative_indices,
)
from scribeforge.storage.commercial_store import CommercialEditorialStore


def _make_aged_scan_image(path: Path, *, seed: int = 0) -> Path:
    rng = np.random.default_rng(seed)
    # Warm yellowed paper background with subtle grain
    base = np.full((320, 240, 3), (235, 224, 198), dtype=np.int16)
    noise = rng.integers(-8, 9, size=base.shape, dtype=np.int16)
    arr = np.clip(base + noise, 0, 255).astype(np.uint8)
    img = Image.fromarray(arr, mode="RGB")
    draw = ImageDraw.Draw(img)
    # Dark outer scan border + crisp foreground text-like strokes
    draw.rectangle([(0, 0), (239, 12)], fill=(25, 22, 20))
    for row in range(40, 270, 24):
        draw.line([(28, row), (210, row)], fill=(35, 32, 30), width=3)
    img.save(path)
    return path


def test_select_representative_indices() -> None:
    assert select_representative_indices(0, 5) == ()
    assert select_representative_indices(3, 5) == (0, 1, 2)
    assert select_representative_indices(10, 1) == (5,)
    assert select_representative_indices(10, 5) == (0, 2, 4, 7, 9)


def test_calibrate_directory_and_persist_to_sqlite(tmp_path: Path) -> None:
    scans_dir = tmp_path / "scans"
    scans_dir.mkdir()
    for i in range(6):
        _make_aged_scan_image(scans_dir / f"page_{i:03d}.png", seed=i)

    store = CommercialEditorialStore(tmp_path / "project.db")
    result = calibrate_scan_presets(
        scans_dir,
        max_samples=3,
        presets=[RestorationPreset.CLEAN_MODERN, RestorationPreset.AGED_YELLOWED],
        store=store,
        project_id=1,
        profile_name="清代刻本自动校准",
    )

    assert len(result.sample_pages) == 3
    assert len(result.candidates) == 2
    assert result.winning_preset_id in {"clean_modern", "aged_yellowed"}
    assert result.persisted_profile is not None
    assert result.persisted_profile.profile_name == "清代刻本自动校准"
    assert result.to_dict()["winning_preset_id"] == result.winning_preset_id

    active = store.get_active_calibration_profile(1)
    assert active is not None
    assert active.preset_id == result.winning_preset_id


def test_calibrate_single_image_and_pdf_and_error_cases(tmp_path: Path) -> None:
    single = _make_aged_scan_image(tmp_path / "single.png", seed=42)
    res_single = calibrate_scan_presets(
        single,
        presets=[RestorationPreset.AGED_YELLOWED],
    )
    assert res_single.sample_pages == (0,)
    assert len(res_single.candidates) == 1

    # Also test real multi-page PDF ingestion via pypdfium2
    pdf_path = tmp_path / "book.pdf"
    with Image.open(single) as img1:
        p1 = img1.convert("RGB")
        p2 = p1.copy()
        p1.save(pdf_path, format="PDF", save_all=True, append_images=[p2])

    res_pdf = calibrate_scan_presets(
        pdf_path,
        max_samples=2,
        presets=[RestorationPreset.CLEAN_MODERN],
    )
    assert res_pdf.sample_pages == (0, 1)

    with pytest.raises(FileNotFoundError):
        calibrate_scan_presets(tmp_path / "missing.png")

    bad_file = tmp_path / "notes.txt"
    bad_file.write_text("not an image", encoding="utf-8")
    with pytest.raises(ValueError, match="unsupported calibration image format"):
        calibrate_scan_presets(bad_file)

    empty_dir = tmp_path / "empty_dir"
    empty_dir.mkdir()
    with pytest.raises(ValueError, match="no supported scan images"):
        calibrate_scan_presets(empty_dir)
