"""End-to-end tests for ignore_regions_workbench and CLI subcommand (#321)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from scribeforge.cli import run as cli_run
from scribeforge.delivery.sfbundle import export_sfbundle, restore_sfbundle
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.ignore_regions import (
    IgnoreRegion,
    IgnoreRegionCategory,
    NormalizedRect,
    PageScope,
    PageScopeKind,
)
from scribeforge.domain.ocr import BoundingBox
from scribeforge.pipeline.ignore_regions_workbench import (
    add_or_update_region,
    apply_ignore_regions_to_bundle,
    apply_preset,
    bundle_regions_sidecar_path,
    load_regions,
    preview_ignore_regions_impact,
    remove_region,
    suggest_regions,
    toggle_region,
)
from scribeforge.storage.sqlite import SQLiteStore


def _bbox(x0: float, y0: float, x1: float, y1: float) -> BoundingBox:
    return BoundingBox(x=x0, y=y0, width=x1 - x0, height=y1 - y0)


def _create_sample_bundle(tmp_path: Path) -> Path:
    pages: list[VerifiedPage] = []
    for idx in range(6):
        page_num = idx + 1
        hdr_box = (
            _bbox(0.55, 0.02, 0.95, 0.06) if page_num % 2 == 1 else _bbox(0.05, 0.02, 0.45, 0.06)
        )
        hdr_text = "第一章 序曲" if page_num % 2 == 1 else "示例小说"
        pages.append(
            VerifiedPage(
                page_index=idx,
                lines=(
                    hdr_text,
                    f"第 {page_num} 页第一段正文内容。",
                    f"第 {page_num} 页第二段正文内容。",
                    str(page_num),
                ),
                line_boxes=(
                    hdr_box,
                    _bbox(0.10, 0.25, 0.90, 0.31),
                    _bbox(0.10, 0.45, 0.90, 0.51),
                    _bbox(0.45, 0.94, 0.55, 0.98),
                ),
            )
        )
    book = VerifiedBook(title="示例小说", pages=tuple(pages))
    bundle_path = tmp_path / "sample.sfbundle"
    export_sfbundle(book, bundle_path)
    return bundle_path


def _create_sample_store(tmp_path: Path) -> tuple[Path, int]:
    store_dir = tmp_path / "book.scribeforge"
    store_dir.mkdir(parents=True, exist_ok=True)
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("测试藏书", "book.pdf", "hash_abc")
    store.close()
    return store_dir, project_id


class TestWorkbenchBundleAndStore:
    def test_bundle_sidecar_workflow_and_apply(self, tmp_path: Path) -> None:
        bundle_path = _create_sample_bundle(tmp_path)
        assert load_regions(bundle_path=bundle_path) == ()

        # Apply built-in CJK preset
        preset_regions = apply_preset("cjk_running_headers", bundle_path=bundle_path)
        assert len(preset_regions) == 2
        assert bundle_regions_sidecar_path(bundle_path).exists()

        # Preview dry-run impact
        preview = preview_ignore_regions_impact(bundle_path=bundle_path)
        assert preview.total_pages == 6
        assert preview.total_original_lines == 24
        assert preview.total_excluded_lines == 12
        assert preview.total_kept_lines == 12

        # Apply to new clean bundle without touching original
        out_bundle = tmp_path / "sample_clean.sfbundle"
        summary = apply_ignore_regions_to_bundle(bundle_path, output_bundle_path=out_bundle)
        assert summary["total_excluded_lines"] == 12
        assert out_bundle.exists()

        cleaned = restore_sfbundle(out_bundle).book
        assert all(len(p.lines) == 2 for p in cleaned.pages)
        # Original bundle stays intact
        original = restore_sfbundle(bundle_path).book
        assert all(len(p.lines) == 4 for p in original.pages)

    def test_bundle_apply_refuses_high_severity_unless_forced(self, tmp_path: Path) -> None:
        bundle_path = _create_sample_bundle(tmp_path)
        huge = IgnoreRegion(
            region_id="reg_huge",
            name="Huge",
            category=IgnoreRegionCategory.CUSTOM,
            rect=NormalizedRect(0.0, 0.0, 1.0, 0.99),
        )
        add_or_update_region(huge, bundle_path=bundle_path)

        with pytest.raises(ValueError, match="high-severity"):
            apply_ignore_regions_to_bundle(
                bundle_path,
                output_bundle_path=tmp_path / "blocked.sfbundle",
            )

        forced = apply_ignore_regions_to_bundle(
            bundle_path,
            output_bundle_path=tmp_path / "forced.sfbundle",
            allow_high_severity_warnings=True,
        )
        assert forced["total_excluded_lines"] == 24

    def test_suggest_and_toggle_and_remove_on_store(self, tmp_path: Path) -> None:
        bundle_path = _create_sample_bundle(tmp_path)
        candidates = suggest_regions(bundle_path=bundle_path, auto_save=True)
        assert len(candidates) >= 2
        assert len(load_regions(bundle_path=bundle_path)) == len(candidates)

        store_dir, project_id = _create_sample_store(tmp_path)
        reg = IgnoreRegion(
            region_id="reg_store_1",
            name="Store Header",
            category=IgnoreRegionCategory.HEADER,
            rect=NormalizedRect(0.0, 0.0, 1.0, 0.08),
            scope=PageScope(kind=PageScopeKind.ALL),
        )
        add_or_update_region(reg, store_dir=store_dir, project_id=project_id)
        toggled = toggle_region(
            "reg_store_1", enabled=False, store_dir=store_dir, project_id=project_id
        )
        assert toggled.enabled is False
        assert remove_region("reg_store_1", store_dir=store_dir, project_id=project_id) is True
        assert load_regions(store_dir=store_dir, project_id=project_id) == ()


class TestIgnoreRegionsCLI:
    def test_cli_full_lifecycle_bundle_and_overlay(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bundle_path = _create_sample_bundle(tmp_path)

        # 1. presets --json
        assert cli_run(["ignore-regions", "presets", "--json"]) == 0
        presets = json.loads(capsys.readouterr().out)
        assert len(presets) == 6

        # 2. add
        rc = cli_run(
            [
                "ignore-regions",
                "add",
                "--bundle",
                str(bundle_path),
                "--name",
                "顶部页眉",
                "--rect",
                "0.0,0.0,1.0,0.09",
                "--scope",
                "all",
                "--category",
                "header",
                "--json",
            ]
        )
        assert rc == 0
        added = json.loads(capsys.readouterr().out)
        region_id = added["region_id"]

        # 3. list --json
        assert cli_run(["ignore-regions", "list", "--bundle", str(bundle_path), "--json"]) == 0
        assert len(json.loads(capsys.readouterr().out)) == 1

        # 4. toggle --disable then --enable
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "toggle",
                    "--bundle",
                    str(bundle_path),
                    "--region-id",
                    region_id,
                    "--disable",
                ]
            )
            == 0
        )
        capsys.readouterr()
        cli_run(
            [
                "ignore-regions",
                "list",
                "--bundle",
                str(bundle_path),
                "--enabled-only",
                "--json",
            ]
        )
        assert json.loads(capsys.readouterr().out) == []

        assert (
            cli_run(
                [
                    "ignore-regions",
                    "toggle",
                    "--bundle",
                    str(bundle_path),
                    "--region-id",
                    region_id,
                    "--enable",
                ]
            )
            == 0
        )
        capsys.readouterr()

        # 5. preview --json
        assert cli_run(["ignore-regions", "preview", "--bundle", str(bundle_path), "--json"]) == 0
        preview = json.loads(capsys.readouterr().out)
        assert preview["total_excluded_lines"] == 6

        # 6. apply-bundle --json
        out_bundle = tmp_path / "cli_clean.sfbundle"
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "apply-bundle",
                    "--bundle",
                    str(bundle_path),
                    "--out",
                    str(out_bundle),
                    "--json",
                ]
            )
            == 0
        )
        assert json.loads(capsys.readouterr().out)["total_excluded_lines"] == 6
        assert out_bundle.exists()

        # 7. render-overlay --json
        img_path = tmp_path / "scan.png"
        masked_path = tmp_path / "scan_masked.png"
        overlay_path = tmp_path / "scan_overlay.png"
        arr = np.full((300, 200, 3), 240, dtype=np.uint8)
        arr[5:20, 20:180] = 20
        Image.fromarray(arr, mode="RGB").save(img_path, format="PNG")

        assert (
            cli_run(
                [
                    "ignore-regions",
                    "render-overlay",
                    "--bundle",
                    str(bundle_path),
                    "--image",
                    str(img_path),
                    "--out",
                    str(masked_path),
                    "--overlay-out",
                    str(overlay_path),
                    "--page-index",
                    "0",
                    "--json",
                ]
            )
            == 0
        )
        render_out = json.loads(capsys.readouterr().out)
        assert render_out["mask_report"]["applied_region_count"] == 1
        assert masked_path.exists()
        assert overlay_path.exists()

        # 8. remove
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "remove",
                    "--bundle",
                    str(bundle_path),
                    "--region-id",
                    region_id,
                ]
            )
            == 0
        )
        capsys.readouterr()

        # 9. apply-preset + suggest
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "apply-preset",
                    "--bundle",
                    str(bundle_path),
                    "--preset",
                    "bottom_page_numbers",
                ]
            )
            == 0
        )
        capsys.readouterr()
        assert cli_run(["ignore-regions", "suggest", "--bundle", str(bundle_path), "--json"]) == 0
        assert len(json.loads(capsys.readouterr().out)) >= 2

        # 10. Invalid rect returns non-zero exit code
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "add",
                    "--bundle",
                    str(bundle_path),
                    "--name",
                    "Bad",
                    "--rect",
                    "0.8,0.0,0.2,0.1",
                ]
            )
            != 0
        )
