"""End-to-end integration tests for the 12-stage commercial digitization workflow."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from scribeforge.adapters.dewarp import DewarpConfig, dewarp_page_image
from scribeforge.adapters.restoration import (
    RestorationPreset,
    preset_restoration_config,
    restore_old_scan,
)
from scribeforge.domain.book_release_bundle_builder import (
    ArtifactFormat,
    BookReleaseMetadata,
    ReleaseQASignoff,
    build_verified_release_bundle_from_disk,
    generate_onix3_xml,
    validate_isbn13,
    validate_onix3_xml,
    validate_publication_date,
    validate_release_metadata,
    verify_release_bundle_on_disk,
)
from scribeforge.domain.old_book_benchmark_runner import (
    make_synthetic_single_scan,
    make_synthetic_spread_scan,
)
from scribeforge.pipeline.commercial_book_pipeline import (
    PipelineStageName,
    StagedWorkflowConfig,
    StageStatus,
    apply_project_proofing_decision,
    build_project_studio_snapshot,
    run_staged_commercial_workflow,
)
from scribeforge.storage.sqlite import SQLiteStore


def _dummy_primary_ocr(image_path: Path, page_idx: int) -> list[dict[str, object]]:
    return [
        {
            "text": f"第一章 商业测试 第{page_idx}页",
            "bbox": [80.0, 100.0, 500.0, 145.0],
            "confidence": 0.96,
        },
        {
            "text": f"这是第{page_idx}页的正文内容，包含标点与校勘记[1]。",
            "bbox": [80.0, 200.0, 540.0, 250.0],
            "confidence": 0.94,
        },
        {
            "text": "[1] 这是对应的脚注内容。",
            "bbox": [80.0, 720.0, 520.0, 760.0],
            "confidence": 0.93,
        },
    ]


def _dummy_secondary_ocr(image_path: Path, page_idx: int) -> list[dict[str, object]]:
    return [
        {
            "text": f"第一章 商业测试 第{page_idx}页",
            "bbox": [80.0, 100.0, 500.0, 145.0],
            "confidence": 0.92,
        },
        {
            "text": f"这是第{page_idx}页的正文内容，包含标点与校勘记[1]。",
            "bbox": [80.0, 200.0, 540.0, 250.0],
            "confidence": 0.90,
        },
        {
            "text": "[1] 这是对应的脚注内容。",
            "bbox": [80.0, 720.0, 520.0, 760.0],
            "confidence": 0.89,
        },
    ]


def test_01_spread_to_split_restore_dewarp_and_coord_mapping(tmp_path: Path) -> None:
    spread_path = tmp_path / "spread_01.png"
    make_synthetic_spread_scan(dark_gutter=True).save(spread_path)
    raw_bytes_before = spread_path.read_bytes()

    cfg = StagedWorkflowConfig(
        work_dir=tmp_path / "work",
        book_title="双页古籍测试",
        author="李明",
        publisher="典籍出版社",
        isbn13="9780306406157",
        publication_date="2026-06-01",
        ocr_engine=_dummy_primary_ocr,
        qa_signoff=ReleaseQASignoff(
            approved=True,
            reviewer="qa_lead",
            preflight_gate="pass",
            preflight_score=92.0,
            signed_at="2026-06-01T10:00:00Z",
        ),
    )
    res = run_staged_commercial_workflow([spread_path], cfg)
    assert spread_path.read_bytes() == raw_bytes_before
    assert len(res.page_records) == 2
    assert res.page_records[0].split_from_spread is True
    assert res.page_records[1].split_side == "right"
    right_raw_bbox = res.page_records[1].coordinate_chain.map_bbox_to_raw((20.0, 40.0, 120.0, 80.0))
    assert right_raw_bbox[0] > 500.0
    assert res.manifest_path.exists()


def test_02_missing_ocr_engine_returns_explicit_missing_dependency(tmp_path: Path) -> None:
    scan_path = tmp_path / "page_01.png"
    make_synthetic_single_scan().save(scan_path)

    cfg = StagedWorkflowConfig(
        work_dir=tmp_path / "work_no_ocr",
        book_title="无引擎测试",
        ocr_engine=None,
    )
    res = run_staged_commercial_workflow([scan_path], cfg)
    assert res.overall_status == "missing_dependency"
    assert "ocr_engine" in res.missing_dependencies
    s5 = next(r for r in res.stage_records if r.stage == PipelineStageName.OCR_RECOGNITION)
    assert s5.status == StageStatus.MISSING_DEPENDENCY
    assert res.pipeline_result is None
    assert res.release_manifest_path is None


def test_03_multi_engine_arbitration_and_sqlite_persistence(tmp_path: Path) -> None:
    scan_path = tmp_path / "page_01.png"
    make_synthetic_single_scan().save(scan_path)
    store_path = tmp_path / "project.sqlite"

    cfg = StagedWorkflowConfig(
        work_dir=tmp_path / "work_arb",
        store_path=store_path,
        book_title="双引擎仲裁测试",
        author="王五",
        publisher="学术书局",
        isbn13="9780306406157",
        publication_date="2026-07-01",
        ocr_engine=_dummy_primary_ocr,
        secondary_ocr_engine=_dummy_secondary_ocr,
    )
    res = run_staged_commercial_workflow([scan_path], cfg)
    assert res.project_id is not None
    assert res.arbitration_summary["multi_engine"] is True
    assert res.arbitration_summary["auto_accepted"] >= 1

    store = SQLiteStore(store_path)
    assert len(store.list_projects()) == 1
    assert len(store.list_pages(res.project_id)) == 1


def test_04_checkpoint_resume_and_single_page_reprocessing(tmp_path: Path) -> None:
    p1 = tmp_path / "p1.png"
    p2 = tmp_path / "p2.png"
    make_synthetic_single_scan().save(p1)
    make_synthetic_single_scan(yellowed=True).save(p2)
    work_dir = tmp_path / "work_resume"

    calls: list[int] = []

    def tracking_ocr(path: Path, page_idx: int) -> list[dict[str, object]]:
        calls.append(page_idx)
        return _dummy_primary_ocr(path, page_idx)

    cfg1 = StagedWorkflowConfig(
        work_dir=work_dir,
        book_title="断点续传测试",
        ocr_engine=tracking_ocr,
    )
    run_staged_commercial_workflow([p1, p2], cfg1)
    assert calls == [1, 2]

    calls.clear()
    cfg2 = StagedWorkflowConfig(
        work_dir=work_dir,
        book_title="断点续传测试",
        resume=True,
        only_pages=(2,),
        ocr_engine=tracking_ocr,
    )
    res2 = run_staged_commercial_workflow([p1, p2], cfg2)
    assert calls == [2]
    assert res2.page_records[0].ocr_status == "resumed_cached"
    assert res2.page_records[1].ocr_status == "completed"


def test_05_proofing_decision_writeback_persists_to_sqlite_and_snapshot(tmp_path: Path) -> None:
    p1 = tmp_path / "p1.png"
    make_synthetic_single_scan().save(p1)
    store_path = tmp_path / "proof.sqlite"

    cfg = StagedWorkflowConfig(
        work_dir=tmp_path / "work_proof",
        store_path=store_path,
        book_title="人工校对持久化测试",
        ocr_engine=_dummy_primary_ocr,
    )
    res = run_staged_commercial_workflow([p1], cfg)
    assert res.project_id is not None

    dec = apply_project_proofing_decision(
        store_path,
        project_id=res.project_id,
        page_index=1,
        block_index=1,
        final_text="人工校对确认后的最终正文内容。",
        rule_id="cjk_punctuation",
        action="apply",
    )
    assert dec["decision_id"] > 0

    snap = build_project_studio_snapshot(store_path, project_id=res.project_id)
    assert snap["has_real_ocr"] is True
    assert any(b["text"] == "人工校对确认后的最终正文内容。" for b in snap["overlay_blocks"])


def test_06_preflight_block_hard_blocks_release_bundle(tmp_path: Path) -> None:
    md = tmp_path / "book.md"
    md.write_text("# Draft\n\nContent", encoding="utf-8")
    meta = BookReleaseMetadata(
        title="商业出版测试",
        subtitle="",
        authors=("作者甲",),
        publisher="现代出版社",
        isbn13="9780306406157",
        language_iso639="zh-Hans",
        publication_date_yyyymmdd="2026-08-01",
    )
    with pytest.raises(ValueError, match="BLOCK"):
        build_verified_release_bundle_from_disk(
            metadata=meta,
            artifact_paths=[(ArtifactFormat.MARKDOWN, md)],
            output_dir=tmp_path / "out_block",
            preflight_gate="block",
            preflight_score=40.0,
            qa_signoff=ReleaseQASignoff(
                approved=True,
                reviewer="editor",
                preflight_gate="block",
                preflight_score=40.0,
                signed_at="2026-08-01T00:00:00Z",
            ),
        )


def test_07_unimplemented_export_format_rejected(tmp_path: Path) -> None:
    p1 = tmp_path / "p1.png"
    make_synthetic_single_scan().save(p1)
    cfg = StagedWorkflowConfig(
        work_dir=tmp_path / "work_kpf",
        book_title="格式校验测试",
        ocr_engine=_dummy_primary_ocr,
        export_formats=("kpf",),
    )
    res = run_staged_commercial_workflow([p1], cfg)
    assert res.overall_status == "failed"
    s12 = next(r for r in res.stage_records if r.stage == PipelineStageName.EXPORT_RELEASE_BUNDLE)
    assert s12.status == StageStatus.FAILED
    assert "kpf" in s12.error.lower()


def test_08_strict_metadata_and_onix3_xml_validation() -> None:
    assert validate_isbn13("978-0-306-40615-7")[0] is True
    assert validate_isbn13("978-0-306-40615-8")[0] is False
    assert validate_publication_date("2026-02-28")[0] is True
    assert validate_publication_date("2026-02-30")[0] is False

    bad_meta = BookReleaseMetadata(
        title="Untitled",
        subtitle="",
        authors=(),
        publisher="",
        isbn13="9780306406158",
        language_iso639="xx-invalid",
        publication_date_yyyymmdd="2026-02-30",
    )
    errs = validate_release_metadata(bad_meta, require_isbn13=True)
    assert len(errs) >= 4

    good_meta = BookReleaseMetadata(
        title="宋版书目考",
        subtitle="",
        authors=("陈垣",),
        publisher="中华书局",
        isbn13="9780306406157",
        language_iso639="zh-Hans",
        publication_date_yyyymmdd="2026-09-01",
    )
    xml_text = generate_onix3_xml(good_meta)
    ok, xml_errs = validate_onix3_xml(xml_text)
    assert ok is True, xml_errs


def test_09_on_disk_release_bundle_sha256_and_tamper_detection(tmp_path: Path) -> None:
    p1 = tmp_path / "p1.png"
    make_synthetic_single_scan().save(p1)
    cfg = StagedWorkflowConfig(
        work_dir=tmp_path / "work_rel",
        book_title="完整发行包测试",
        author="周作人",
        publisher="人民文学出版社",
        isbn13="9780306406157",
        language="zh-Hans",
        publication_date="2026-10-01",
        ocr_engine=_dummy_primary_ocr,
        qa_signoff=ReleaseQASignoff(
            approved=True,
            reviewer="chief_editor",
            preflight_gate="pass",
            preflight_score=94.0,
            signed_at="2026-10-01T08:00:00Z",
        ),
    )
    res = run_staged_commercial_workflow([p1], cfg)
    assert res.overall_status == "completed"
    assert res.release_manifest_path is not None
    assert res.release_verification is not None
    assert res.release_verification.valid is True

    release_dir = res.release_manifest_path.parent
    (release_dir / "book.md").write_text("TAMPERED", encoding="utf-8")
    (release_dir / "book.epub").unlink()
    recheck = verify_release_bundle_on_disk(release_dir)
    assert recheck.valid is False
    assert "book.md" in recheck.hash_mismatches
    assert "book.epub" in recheck.missing_files


def test_10_dewarp_guard_and_red_blue_stamp_suppression() -> None:
    stamped = make_synthetic_single_scan(yellowed=True, red_stamp=True, blue_stamp=True)
    rest = restore_old_scan(stamped, preset_restoration_config(RestorationPreset.LIBRARY_STAMPED))
    assert rest.stamp_pixels_suppressed > 0
    assert rest.quality_after is not None and rest.quality_after.overall_score >= 0.0

    flat = make_synthetic_single_scan(curved=False)
    dw = dewarp_page_image(flat, DewarpConfig())
    assert dw.applied is False
    assert dw.coordinate_transform is not None


def test_11_real_cli_subcommands_end_to_end(tmp_path: Path) -> None:
    scan_p = tmp_path / "scan.png"
    make_synthetic_single_scan(yellowed=True, red_stamp=True).save(scan_p)
    preview_dir = tmp_path / "preview"

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "scribeforge",
            "scan-restore-preview",
            str(scan_p),
            "--output-dir",
            str(preview_dir),
            "--profile",
            "balanced",
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    assert Path(data["before_image"]).exists()
    assert Path(data["after_image"]).exists()
    assert "quality_delta" in data

    store_path = tmp_path / "cli_store.sqlite"
    cfg = StagedWorkflowConfig(
        work_dir=tmp_path / "cli_work",
        store_path=store_path,
        book_title="CLI联调测试",
        ocr_engine=_dummy_primary_ocr,
    )
    res = run_staged_commercial_workflow([scan_p], cfg)
    assert res.project_id is not None

    snap_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "scribeforge",
            "project-studio-snapshot",
            str(store_path),
            "--project-id",
            str(res.project_id),
            "--json",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    snap_json = json.loads(snap_proc.stdout)
    assert snap_json["has_real_ocr"] is True
    assert snap_json["book_title"] == "CLI联调测试"
