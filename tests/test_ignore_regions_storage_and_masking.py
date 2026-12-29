"""Tests for SQLite v25 ignore-region persistence and Pre-OCR image masking (#321)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from scribeforge.adapters.image_masking import (
    UnsafeMaskAreaError,
    apply_ignore_regions_to_image,
    estimate_local_paper_tone,
    mask_page_file,
    render_ignore_regions_overlay,
)
from scribeforge.domain.ignore_regions import (
    IgnoredLineMatch,
    IgnoreRegion,
    IgnoreRegionCategory,
    MaskFillMode,
    NormalizedRect,
    PageScope,
    PageScopeKind,
)
from scribeforge.storage.sqlite import SQLiteStore


def _make_aged_scan_image(width: int = 400, height: int = 600) -> Image.Image:
    """Synthesize a warm-paper scanned page with dark header text & red stamp."""
    arr = np.zeros((height, width, 3), dtype=np.uint8)
    arr[:, :] = (242, 234, 214)  # warm aged paper tone
    # Dark running header bar at top (y=12..34)
    arr[12:34, 60:340] = (28, 28, 28)
    # Body lines in middle
    arr[150:170, 50:350] = (35, 35, 35)
    arr[220:240, 50:350] = (35, 35, 35)
    # Red library stamp in bottom-right corner
    arr[500:570, 300:380] = (190, 42, 36)
    return Image.fromarray(arr, mode="RGB")


class TestSQLiteV25IgnoreRegions:
    def test_fresh_store_and_full_crud_with_audit_log(self, tmp_path: Path) -> None:
        db_path = tmp_path / "project.sqlite3"
        store = SQLiteStore(db_path)
        store.initialize()

        assert SQLiteStore.SCHEMA_VERSION == 25
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 25

        project_id = store.create_project("测试书籍", "book.pdf", "sha256_dummy")
        header = IgnoreRegion(
            region_id="reg_hdr",
            name="顶部页眉",
            category=IgnoreRegionCategory.HEADER,
            rect=NormalizedRect(0.0, 0.0, 1.0, 0.08),
            scope=PageScope(kind=PageScopeKind.ODD),
            fill_mode=MaskFillMode.PAPER_TONE,
            notes="Odd page header",
        )
        footer = IgnoreRegion(
            region_id="reg_ftr",
            name="底部页码",
            category=IgnoreRegionCategory.PAGE_NUMBER,
            rect=NormalizedRect(0.35, 0.92, 0.65, 1.0),
            scope=PageScope(kind=PageScopeKind.ALL),
        )

        store.upsert_ignore_region(project_id, header)
        store.upsert_ignore_region(project_id, footer)
        listed = store.list_ignore_regions(project_id)
        assert len(listed) == 2
        assert store.get_ignore_region(project_id, "reg_hdr") == header

        # Toggle disabled
        toggled = store.set_ignore_region_enabled(project_id, "reg_hdr", enabled=False)
        assert toggled.enabled is False
        enabled_only = store.list_ignore_regions(project_id, enabled_only=True)
        assert [r.region_id for r in enabled_only] == ["reg_ftr"]

        # Delete
        assert store.delete_ignore_region(project_id, "reg_hdr") is True
        assert store.delete_ignore_region(project_id, "reg_hdr") is False
        assert len(store.list_ignore_regions(project_id)) == 1

        # Replace all atomically
        replaced = store.replace_project_ignore_regions(project_id, (header, footer))
        assert len(replaced) == 2

        # Audit log (line-level exclusion evidence)
        written = store.record_ignore_region_audit(
            project_id,
            [
                IgnoredLineMatch(
                    page_index=0,
                    line_index=0,
                    region_id="reg_hdr",
                    region_name="顶部页眉",
                    category="header",
                    coverage_ratio=0.95,
                    text="第一章 序幕",
                    box=NormalizedRect(0.1, 0.02, 0.9, 0.06),
                )
            ],
        )
        assert written == 1
        logs = store.list_ignore_region_audit(project_id, page_index=0)
        assert len(logs) == 1
        assert logs[0]["region_id"] == "reg_hdr"
        assert logs[0]["line_text"] == "第一章 序幕"

    def test_v24_to_v25_migration_is_idempotent(self, tmp_path: Path) -> None:
        db_path = tmp_path / "upgrade.sqlite3"
        store = SQLiteStore(db_path)
        store.initialize()
        with sqlite3.connect(db_path) as conn:
            conn.execute("DROP TABLE ignore_region_audit_log")
            conn.execute("DROP TABLE project_ignore_regions")
            conn.execute("PRAGMA user_version = 24")

        upgraded = SQLiteStore(db_path)
        upgraded.initialize()
        with sqlite3.connect(db_path) as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 25
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            assert "project_ignore_regions" in tables
            assert "ignore_region_audit_log" in tables


class TestPreOCRImageMasking:
    def test_estimate_local_paper_tone_recovers_warm_paper_color(self) -> None:
        img = _make_aged_scan_image()
        tone = estimate_local_paper_tone(np.asarray(img), (50, 10, 350, 40))
        # Should be very close to (242, 234, 214), not dark ink (28, 28, 28)
        assert all(abs(a - b) <= 6 for a, b in zip(tone, (242, 234, 214), strict=True))

    def test_apply_mask_fill_modes_and_preserve_body(self) -> None:
        img = _make_aged_scan_image()
        regions = (
            IgnoreRegion(
                region_id="hdr_paper",
                name="Header",
                category=IgnoreRegionCategory.HEADER,
                rect=NormalizedRect(0.0, 0.0, 1.0, 0.08),
                fill_mode=MaskFillMode.PAPER_TONE,
            ),
            IgnoreRegion(
                region_id="stamp_white",
                name="Stamp",
                category=IgnoreRegionCategory.STAMP,
                rect=NormalizedRect(0.72, 0.82, 0.98, 0.97),
                fill_mode=MaskFillMode.WHITE,
            ),
        )
        masked, report = apply_ignore_regions_to_image(img, regions, page_index=0, total_pages=10)
        assert report.modified is True
        assert len(report.applied_regions) == 2
        assert report.total_masked_area_ratio < 0.15

        masked_arr = np.asarray(masked)
        # Header dark ink (28,28,28) is now masked with warm paper tone (~242,234,214)
        assert masked_arr[20, 200, 0] > 220
        # Red stamp is now pure white
        assert tuple(int(v) for v in masked_arr[530, 340]) == (255, 255, 255)
        # Middle body text is untouched
        assert tuple(int(v) for v in masked_arr[160, 200]) == (35, 35, 35)

    def test_black_and_blur_fill_modes(self) -> None:
        img = _make_aged_scan_image()
        regions = (
            IgnoreRegion(
                region_id="hdr_black",
                name="Black Bar",
                category=IgnoreRegionCategory.BINDING_SHADOW,
                rect=NormalizedRect(0.0, 0.0, 1.0, 0.04),
                fill_mode=MaskFillMode.BLACK,
            ),
            IgnoreRegion(
                region_id="stamp_blur",
                name="Blur Stamp",
                category=IgnoreRegionCategory.WATERMARK,
                rect=NormalizedRect(0.72, 0.82, 0.98, 0.97),
                fill_mode=MaskFillMode.BLUR,
            ),
        )
        masked, report = apply_ignore_regions_to_image(img, regions, page_index=0)
        assert len(report.applied_regions) == 2
        arr = np.asarray(masked)
        assert tuple(int(v) for v in arr[10, 200]) == (0, 0, 0)

    def test_hard_safety_ceiling_blocks_excessive_mask(self) -> None:
        img = _make_aged_scan_image()
        huge = IgnoreRegion(
            region_id="unsafe_huge",
            name="Unsafe Full Body Mask",
            category=IgnoreRegionCategory.CUSTOM,
            rect=NormalizedRect(0.0, 0.0, 1.0, 0.75),
        )
        with pytest.raises(UnsafeMaskAreaError):
            apply_ignore_regions_to_image(img, (huge,), page_index=0)

    def test_overlay_and_atomic_mask_page_file_do_not_mutate_source(self, tmp_path: Path) -> None:
        src_path = tmp_path / "page_001.png"
        out_path = tmp_path / "page_001_masked.png"
        overlay_path = tmp_path / "page_001_overlay.png"
        img = _make_aged_scan_image()
        img.save(src_path, format="PNG")
        original_bytes = src_path.read_bytes()

        region = IgnoreRegion(
            region_id="hdr",
            name="Header",
            category=IgnoreRegionCategory.HEADER,
            rect=NormalizedRect(0.0, 0.0, 1.0, 0.08),
        )
        overlay = render_ignore_regions_overlay(img, (region,), page_index=0)
        assert overlay.size == img.size
        assert overlay.mode == "RGB"

        result = mask_page_file(
            src_path,
            out_path,
            (region,),
            page_index=0,
            total_pages=5,
            overlay_output_path=overlay_path,
        )
        assert out_path.exists()
        assert overlay_path.exists()
        assert result["mask_report"]["modified"] is True
        assert src_path.read_bytes() == original_bytes
