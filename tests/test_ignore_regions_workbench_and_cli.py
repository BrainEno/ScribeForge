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

    def test_cli_sync_replaces_regions_atomically_on_bundle_and_store(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bundle_path = _create_sample_bundle(tmp_path)
        regions_file = tmp_path / "sync_regions.json"
        regions_file.write_text(
            json.dumps(
                [
                    {
                        "region_id": "sync_hdr",
                        "name": "Synced Header",
                        "rect": {"x0": 0.0, "y0": 0.0, "x1": 1.0, "y1": 0.08},
                        "scope": {"kind": "all", "ranges": []},
                        "category": "header",
                        "enabled": True,
                    },
                    {
                        "region_id": "sync_ftr",
                        "name": "Synced Footer",
                        "rect": {"x0": 0.0, "y0": 0.92, "x1": 1.0, "y1": 1.0},
                        "scope": {"kind": "all", "ranges": []},
                        "category": "footer",
                        "enabled": False,
                    },
                ]
            ),
            encoding="utf-8",
        )

        # Bundle atomic sync
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "sync",
                    "--bundle",
                    str(bundle_path),
                    "--regions-json",
                    str(regions_file),
                    "--json",
                ]
            )
            == 0
        )
        out = json.loads(capsys.readouterr().out)
        assert out["status"] == "synced"
        assert out["count"] == 2
        assert {r["region_id"] for r in out["regions"]} == {"sync_hdr", "sync_ftr"}

        # SQLite store atomic sync + empty clear
        store_dir, _ = _create_sample_store(tmp_path)

        assert (
            cli_run(
                [
                    "ignore-regions",
                    "sync",
                    "--store",
                    str(store_dir),
                    "--regions-json",
                    str(regions_file),
                    "--json",
                ]
            )
            == 0
        )
        store_out = json.loads(capsys.readouterr().out)
        assert store_out["count"] == 2

        empty_file = tmp_path / "empty.json"
        empty_file.write_text("[]", encoding="utf-8")
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "sync",
                    "--store",
                    str(store_dir),
                    "--regions-json",
                    str(empty_file),
                    "--json",
                ]
            )
            == 0
        )
        cleared_out = json.loads(capsys.readouterr().out)
        assert cleared_out["count"] == 0

    def test_assemble_verified_content_applies_enabled_ignore_regions(self, tmp_path: Path) -> None:
        from scribeforge.domain.alignment import LineAlignment, PageAlignment
        from scribeforge.domain.ocr import OCRLine, OCRToken, PageOCRResult
        from scribeforge.domain.risk import PairRisk
        from scribeforge.pipeline.assembly import assemble_verified_content

        db_path = tmp_path / "project.sqlite3"
        store = SQLiteStore(db_path)
        store.initialize()
        project_id = store.create_project("Assembly Mask Book", str(tmp_path / "src.pdf"), "sha256")
        store.add_page(project_id, 0, str(tmp_path / "p0.png"), 1000, 1400)

        def _ocr_line(text: str, box: BoundingBox) -> OCRLine:
            return OCRLine(text, box, (OCRToken(text, 0.99, box),))

        lines = (
            _ocr_line("Running Header", BoundingBox(0.1, 0.02, 0.8, 0.04)),
            _ocr_line("Body paragraph line one.", BoundingBox(0.1, 0.25, 0.8, 0.06)),
            _ocr_line("Page 1", BoundingBox(0.4, 0.94, 0.2, 0.04)),
        )
        p_run = store.record_ocr(project_id, PageOCRResult(0, "mineru", "1.0", lines))
        s_run = store.record_ocr(project_id, PageOCRResult(0, "paddle", "1.0", lines))
        alignment = PageAlignment(
            0,
            "mineru",
            "paddle",
            tuple(LineAlignment(i, i, 1.0, 0.0, ()) for i in range(len(lines))),
        )
        risks = tuple(PairRisk(i, 0.0, ()) for i in range(len(lines)))
        store.record_verification(p_run, s_run, alignment, risks, ())
        for i, line in enumerate(lines):
            store.append_decision(
                project_id=project_id,
                page_index=0,
                pair_index=i,
                selected_text=line.text,
                actor="human",
                evidence_refs=(),
            )

        # Save one enabled header mask and one disabled footer mask
        store.upsert_ignore_region(
            project_id,
            IgnoreRegion(
                region_id="hdr_on",
                name="Header On",
                rect=NormalizedRect(0.0, 0.0, 1.0, 0.08),
                scope=PageScope.parse("all"),
                category=IgnoreRegionCategory.HEADER,
                enabled=True,
            ),
        )
        store.upsert_ignore_region(
            project_id,
            IgnoreRegion(
                region_id="ftr_off",
                name="Footer Off",
                rect=NormalizedRect(0.0, 0.90, 1.0, 1.0),
                scope=PageScope.parse("all"),
                category=IgnoreRegionCategory.FOOTER,
                enabled=False,
            ),
        )

        # Default assembly filters enabled header mask, keeps body & disabled footer
        filtered_book = assemble_verified_content(store, project_id, include_page_furniture=True)
        assert filtered_book.pages[0].lines == ("Body paragraph line one.", "Page 1")

        # Opt-out preserves all lines
        raw_book = assemble_verified_content(
            store, project_id, include_page_furniture=True, apply_ignore_regions=False
        )
        assert raw_book.pages[0].lines == ("Running Header", "Body paragraph line one.", "Page 1")

        # High-severity mask (emptying entire 3-line page) is blocked by default
        store.upsert_ignore_region(
            project_id,
            IgnoreRegion(
                region_id="mask_all",
                name="Danger Full Page",
                rect=NormalizedRect(0.0, 0.0, 1.0, 1.0),
                scope=PageScope.parse("all"),
                category=IgnoreRegionCategory.CUSTOM,
                enabled=True,
            ),
        )
        with pytest.raises(ValueError, match="high-severity"):
            assemble_verified_content(store, project_id, include_page_furniture=True)

        forced_book = assemble_verified_content(
            store,
            project_id,
            include_page_furniture=True,
            allow_high_severity_ignore_warnings=True,
        )
        assert forced_book.pages[0].lines == ()

    def test_filter_verified_book_preserves_all_metadata_and_remaps_inline_figures(
        self, tmp_path: Path
    ) -> None:
        import hashlib

        from scribeforge.domain.acceptance import AcceptanceSummary
        from scribeforge.domain.content import (
            DroppedFurniture,
            PageImageRole,
            VerifiedChapter,
            VerifiedImage,
            VerifiedInlineFigure,
        )
        from scribeforge.domain.ignore_regions import filter_verified_book_by_ignore_regions
        from scribeforge.domain.paragraphs import LineRole

        img_path = tmp_path / "fig.png"
        Image.new("RGB", (40, 40), (200, 200, 200)).save(img_path, format="PNG")
        img_bytes = img_path.read_bytes()
        img_sha = hashlib.sha256(img_bytes).hexdigest()

        page0 = VerifiedPage(
            page_index=0,
            lines=("Running Header", "First body line.", "Second body line.", "Page 1"),
            printed_label="1",
            line_boxes=(
                _bbox(0.1, 0.02, 0.9, 0.06),
                _bbox(0.1, 0.25, 0.9, 0.30),
                _bbox(0.1, 0.45, 0.9, 0.50),
                _bbox(0.45, 0.94, 0.55, 0.98),
            ),
            line_roles=(
                LineRole.HEADING,
                LineRole.BODY,
                LineRole.BODY,
                LineRole.FOOTNOTE,
            ),
        )
        page1 = VerifiedPage(
            page_index=1,
            lines=("Unfiltered page without boxes.",),
            line_boxes=(),
        )
        page2 = VerifiedPage(page_index=2, lines=())
        acceptance = AcceptanceSummary(
            pages=3,
            pairs=5,
            machine_accepted=4,
            human_accepted=1,
            max_machine_risk=0.05,
            spot_check=(),
        )
        dropped = (DroppedFurniture(page_index=0, text="Old Header", reason="header"),)
        blanks = (2,)
        empty_pairs = ((0, 9),)
        chapters = (VerifiedChapter(title="Chapter I", level=1, page_index=0, printed_page="1"),)
        images = (
            VerifiedImage(
                page_index=2,
                file_name="plate_2.png",
                media_type="image/png",
                role=PageImageRole.FIGURE,
                sha256=img_sha,
                data=img_bytes,
                alt="Plate 2",
            ),
        )
        figures = (
            VerifiedInlineFigure(
                page_index=0,
                file_name="inline_10.png",
                media_type="image/png",
                sha256=img_sha,
                data=img_bytes,
                alt="Inline 10",
                reading_position=2,
                confirmation_id=10,
                anchor_pair_index=1,
                run_id=1,
                block_index=0,
            ),
            VerifiedInlineFigure(
                page_index=0,
                file_name="inline_11.png",
                media_type="image/png",
                sha256=img_sha,
                data=img_bytes,
                alt="Inline 11",
                reading_position=4,
                confirmation_id=11,
                anchor_pair_index=3,
                run_id=1,
                block_index=1,
            ),
        )
        book = VerifiedBook(
            title="Preserved Metadata Book",
            pages=(page0, page1, page2),
            chapters=chapters,
            dropped_furniture=dropped,
            confirmed_blank_pages=blanks,
            empty_pairs=empty_pairs,
            acceptance=acceptance,
            images=images,
            inline_figures=figures,
        )
        regions = (
            IgnoreRegion(
                region_id="hdr",
                name="Header",
                rect=NormalizedRect(0.0, 0.0, 1.0, 0.08),
                category=IgnoreRegionCategory.HEADER,
            ),
            IgnoreRegion(
                region_id="ftr",
                name="Footer",
                rect=NormalizedRect(0.0, 0.90, 1.0, 1.0),
                category=IgnoreRegionCategory.FOOTER,
            ),
        )
        result = filter_verified_book_by_ignore_regions(book, regions)
        filtered = result.filtered_book

        assert filtered.pages[0].lines == ("First body line.", "Second body line.")
        assert len(filtered.pages[0].line_boxes) == 2
        assert filtered.pages[0].line_roles == (LineRole.BODY, LineRole.BODY)
        assert filtered.pages[1].lines == ("Unfiltered page without boxes.",)
        assert result.pages_without_geometry == 1
        # All VerifiedBook metadata preserved intact
        assert filtered.acceptance == acceptance
        assert filtered.dropped_furniture == dropped
        assert filtered.confirmed_blank_pages == blanks
        assert filtered.empty_pairs == empty_pairs
        assert filtered.chapters == chapters
        assert filtered.images == images
        # Inline figures remapped cleanly (original index 0 removed -> pos 2 becomes 1; pos 4 becomes 2)
        assert [(f.confirmation_id, f.reading_position) for f in filtered.inline_figures] == [
            (10, 1),
            (11, 2),
        ]

    def test_sync_regions_validation_isolation_and_rollback(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from scribeforge.pipeline.ignore_regions_workbench import sync_regions

        store_dir = tmp_path / "multi.scribeforge"
        store_dir.mkdir(parents=True, exist_ok=True)
        store = SQLiteStore(store_dir / "project.sqlite3")
        store.initialize()
        pid_a = store.create_project("Book A", "a.pdf", "hash_a")
        pid_b = store.create_project("Book B", "b.pdf", "hash_b")
        store.close()

        reg_a = IgnoreRegion(
            region_id="r_a",
            name="A Header",
            rect=NormalizedRect(0.0, 0.0, 1.0, 0.08),
            category=IgnoreRegionCategory.HEADER,
        )
        reg_b = IgnoreRegion(
            region_id="r_b",
            name="B Footer",
            rect=NormalizedRect(0.0, 0.92, 1.0, 1.0),
            category=IgnoreRegionCategory.FOOTER,
        )
        sync_regions([reg_a], store_dir=store_dir, project_id=pid_a)
        sync_regions([reg_b], store_dir=store_dir, project_id=pid_b)

        # Multi-project isolation
        assert [r.region_id for r in load_regions(store_dir=store_dir, project_id=pid_a)] == ["r_a"]
        assert [r.region_id for r in load_regions(store_dir=store_dir, project_id=pid_b)] == ["r_b"]

        # Duplicate region_id rejected without wiping existing project A regions
        with pytest.raises(ValueError, match="duplicate region_id"):
            sync_regions([reg_a, reg_a], store_dir=store_dir, project_id=pid_a)
        assert [r.region_id for r in load_regions(store_dir=store_dir, project_id=pid_a)] == ["r_a"]

        # Nonexistent project_id raises KeyError
        with pytest.raises(KeyError, match="unknown project"):
            sync_regions([reg_a], store_dir=store_dir, project_id=9999)

        # CLI returns EXIT_FATAL cleanly on duplicate region_id
        dup_file = tmp_path / "dup.json"
        dup_file.write_text(json.dumps([reg_a.to_dict(), reg_a.to_dict()]), encoding="utf-8")
        assert (
            cli_run(
                [
                    "ignore-regions",
                    "sync",
                    "--store",
                    str(store_dir),
                    "--project-id",
                    str(pid_a),
                    "--regions-json",
                    str(dup_file),
                ]
            )
            != 0
        )
        assert "duplicate region_id" in capsys.readouterr().err
