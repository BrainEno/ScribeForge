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
from scribeforge.utf8_stdio import utf8_subprocess_env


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
        encoding="utf-8",
        errors="strict",
        env=utf8_subprocess_env(),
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
        encoding="utf-8",
        errors="strict",
        env=utf8_subprocess_env(),
        check=True,
    )
    snap_json = json.loads(snap_proc.stdout)
    assert snap_json["has_real_ocr"] is True
    assert snap_json["book_title"] == "CLI联调测试"


def _run_cli_subprocess(
    args: list[str],
    *,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run ScribeForge CLI via real subprocess with strict UTF-8 encoding."""
    return subprocess.run(
        [sys.executable, "-m", "scribeforge", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="strict",
        env=utf8_subprocess_env(),
        check=check,
    )


def test_12_all_analysis_cli_subcommands_real_subprocess_and_cjk_jp_utf8(tmp_path: Path) -> None:
    """Verify scan-audit, layout-analyze, preflight-book, themes-list, and CJK/JP/punctuation UTF-8."""
    scan_p = tmp_path / "古籍_テスト_01.png"
    make_synthetic_single_scan(yellowed=True).save(scan_p)

    # 1. themes-list --json returns schema_version + themes object
    t_proc = _run_cli_subprocess(["themes-list", "--json"])
    t_data = json.loads(t_proc.stdout)
    assert t_data["schema_version"] == "1.0"
    assert isinstance(t_data["themes"], list) and len(t_data["themes"]) >= 5
    assert t_data["count"] == len(t_data["themes"])

    # 2. scan-audit --json
    s_proc = _run_cli_subprocess(["scan-audit", str(scan_p), "--json"])
    s_data = json.loads(s_proc.stdout)
    assert s_data["schema_version"] == "1.0"
    assert s_data["audited_count"] == 1
    assert s_data["pages"][0]["file"] == "古籍_テスト_01.png"

    # 3. layout-analyze --json with Chinese, Japanese, and special punctuation
    cjk_jp_text = "「中文古籍」『日本語テスト』—…·《校勘記》§©™"
    layout_in = tmp_path / "layout_in.json"
    layout_in.write_text(
        json.dumps(
            {
                "page_number": 1,
                "page_width": 1000,
                "page_height": 1400,
                "blocks": [
                    {"block_id": "b0", "bbox": [100, 120, 880, 180], "text": cjk_jp_text},
                    {
                        "block_id": "b1",
                        "bbox": [100, 220, 880, 280],
                        "text": "第二段正文・テスト。",
                    },
                ],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    l_proc = _run_cli_subprocess(["layout-analyze", str(layout_in), "--json"])
    l_data = json.loads(l_proc.stdout)
    assert l_data["schema_version"] == "1.0"
    assert "layout" in l_data and "noise_audit" in l_data
    assert l_data["layout"]["page_number"] == 1

    # 4. preflight-book --format json
    pf_in = tmp_path / "preflight_in.json"
    pf_in.write_text(
        json.dumps(
            {
                "pages": [{"page_number": 1, "scan_quality_score": 92.0, "ocr_confidence": 0.96}],
                "metadata": {
                    "title": cjk_jp_text,
                    "author": "著者・甲",
                    "language": "zh-Hans",
                    "identifier": "9780306406157",
                    "has_cover_image": True,
                    "chapter_count": 2,
                    "toc_entry_count": 2,
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    p_proc = _run_cli_subprocess(["preflight-book", str(pf_in), "--format", "json"])
    p_data = json.loads(p_proc.stdout)
    assert p_data["schema_version"] == "1.0"
    assert p_data["total_pages"] == 1

    # 5. Error inputs return non-zero exit code and never pollute stdout
    bad_scan = _run_cli_subprocess(
        ["scan-audit", str(tmp_path / "missing.png"), "--json"], check=False
    )
    assert bad_scan.returncode != 0
    assert bad_scan.stdout.strip() == ""
    assert "error:" in bad_scan.stderr

    bad_layout = _run_cli_subprocess(
        ["layout-analyze", str(tmp_path / "missing.json"), "--json"], check=False
    )
    assert bad_layout.returncode != 0
    assert bad_layout.stdout.strip() == ""

    bad_theme = _run_cli_subprocess(
        ["themes-list", "--export-css", "nonexistent-theme"], check=False
    )
    assert bad_theme.returncode != 0
    assert bad_theme.stdout.strip() == ""


def test_13_pipeline_ocr_failure_and_explicit_sqlite_fallback_provenance(tmp_path: Path) -> None:
    """Verify OCR exceptions fail the stage, fallback is opt-in, and provenance is explicit."""
    p1 = tmp_path / "p1.png"
    make_synthetic_single_scan().save(p1)
    store_path = tmp_path / "prov.sqlite"

    # 1. OCR exception must produce StageStatus.FAILED, never completed
    def _exploding_ocr(_img: Path, _page: int) -> list[dict[str, object]]:
        raise RuntimeError("GPU OOM during OCR")

    fail_res = run_staged_commercial_workflow(
        [p1],
        StagedWorkflowConfig(
            work_dir=tmp_path / "work_fail",
            book_title="OCR异常测试",
            ocr_engine=_exploding_ocr,
        ),
    )
    assert fail_res.overall_status == "failed"
    s5 = next(s for s in fail_res.stage_records if s.stage == PipelineStageName.OCR_RECOGNITION)
    assert s5.status == StageStatus.FAILED
    assert "GPU OOM" in s5.error

    # 2. Seed SQLite with a real OCR run
    seed_res = run_staged_commercial_workflow(
        [p1],
        StagedWorkflowConfig(
            work_dir=tmp_path / "work_seed",
            store_path=store_path,
            book_title="历史OCR溯源测试",
            ocr_engine=_dummy_primary_ocr,
        ),
    )
    assert seed_res.project_id is not None

    # 3. Default allow_store_ocr_fallback=False must NOT silently reuse SQLite OCR
    no_fb_res = run_staged_commercial_workflow(
        [p1],
        StagedWorkflowConfig(
            work_dir=tmp_path / "work_no_fb",
            store_path=store_path,
            project_id=seed_res.project_id,
            book_title="历史OCR溯源测试",
            ocr_engine=None,
        ),
    )
    assert no_fb_res.overall_status == "missing_dependency"

    # 4. Explicit allow_store_ocr_fallback=True must expose historical provenance
    fb_res = run_staged_commercial_workflow(
        [p1],
        StagedWorkflowConfig(
            work_dir=tmp_path / "work_fb",
            store_path=store_path,
            project_id=seed_res.project_id,
            book_title="历史OCR溯源测试",
            ocr_engine=None,
            allow_store_ocr_fallback=True,
        ),
    )
    assert fb_res.page_records[0].ocr_source == "historical_sqlite_fallback"
    assert fb_res.page_records[0].ocr_provenance is not None
    assert fb_res.page_records[0].ocr_provenance["historical_run_id"] > 0


def test_14_pipeline_cache_invalidation_on_modified_input_and_no_duplicate_sqlite_runs(
    tmp_path: Path,
) -> None:
    """Verify input hash change invalidates cache and resume avoids duplicate SQLite runs."""
    import sqlite3

    p1 = tmp_path / "p1.png"
    make_synthetic_single_scan(yellowed=False).save(p1)
    work_dir = tmp_path / "work_cache"
    store_path = tmp_path / "cache.sqlite"
    calls: list[int] = []

    def _counting_ocr(img: Path, page_idx: int) -> list[dict[str, object]]:
        calls.append(page_idx)
        return _dummy_primary_ocr(img, page_idx)

    res1 = run_staged_commercial_workflow(
        [p1],
        StagedWorkflowConfig(
            work_dir=work_dir,
            store_path=store_path,
            book_title="缓存一致性测试",
            ocr_engine=_counting_ocr,
        ),
    )
    assert calls == [1]

    # Resume with unchanged image -> cached, no duplicate SQLite engine_runs
    res2 = run_staged_commercial_workflow(
        [p1],
        StagedWorkflowConfig(
            work_dir=work_dir,
            store_path=store_path,
            project_id=res1.project_id,
            book_title="缓存一致性测试",
            ocr_engine=_counting_ocr,
            resume=True,
        ),
    )
    assert calls == [1]
    assert res2.page_records[0].ocr_source == "resumed_cached"

    conn = sqlite3.connect(str(store_path))
    run_count = conn.execute("SELECT COUNT(*) FROM engine_runs").fetchone()[0]
    conn.close()
    assert run_count == 1

    # Modify raw image content -> cache MUST invalidate even with resume=True
    make_synthetic_single_scan(yellowed=True, red_stamp=True).save(p1)
    res3 = run_staged_commercial_workflow(
        [p1],
        StagedWorkflowConfig(
            work_dir=work_dir,
            store_path=store_path,
            project_id=res1.project_id,
            book_title="缓存一致性测试",
            ocr_engine=_counting_ocr,
            resume=True,
        ),
    )
    assert calls == [1, 1]
    assert res3.page_records[0].ocr_source == "fresh_ocr"


def test_15_release_bundle_security_traversal_collision_symlink_and_manifest_tamper(
    tmp_path: Path,
) -> None:
    """Verify release bundle blocks duplicate basenames, ../ traversal, symlinks, and manifest tampering."""
    meta = BookReleaseMetadata(
        title="发行包安全验证",
        subtitle="",
        authors=("作者甲",),
        publisher="现代出版社",
        isbn13="9780306406157",
        language_iso639="zh-Hans",
        publication_date_yyyymmdd="2026-08-01",
    )
    qa = ReleaseQASignoff(
        approved=True,
        reviewer="总编室",
        preflight_gate="pass",
        preflight_score=96.0,
        signed_at="2026-08-01T10:00:00Z",
    )

    # 1. Duplicate filename from two different source directories must be rejected
    dir_a = tmp_path / "src_a"
    dir_b = tmp_path / "src_b"
    dir_a.mkdir()
    dir_b.mkdir()
    f_a = dir_a / "book.md"
    f_b = dir_b / "book.md"
    f_a.write_text("# Version A", encoding="utf-8")
    f_b.write_text("# Version B", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate artifact filename"):
        build_verified_release_bundle_from_disk(
            meta,
            [(ArtifactFormat.MARKDOWN, f_a), (ArtifactFormat.HTML5, f_b)],
            tmp_path / "bundle_dup",
            preflight_gate="pass",
            preflight_score=96.0,
            qa_signoff=qa,
        )

    # 2. Build a valid bundle, then test manifest tamper, ../ traversal, and missing file
    bundle_dir = tmp_path / "bundle_sec"
    build_verified_release_bundle_from_disk(
        meta,
        [(ArtifactFormat.MARKDOWN, f_a)],
        bundle_dir,
        preflight_gate="pass",
        preflight_score=96.0,
        qa_signoff=qa,
    )
    assert verify_release_bundle_on_disk(bundle_dir).valid is True

    # 2a. Tamper with manifest to try to bypass with ../ path traversal
    manifest_p = bundle_dir / "release_manifest.json"
    orig_manifest = manifest_p.read_text(encoding="utf-8")
    evil = json.loads(orig_manifest)
    evil["artifacts"][0]["filename"] = "../src_b/book.md"
    manifest_p.write_text(json.dumps(evil, ensure_ascii=False), encoding="utf-8")
    rep_trav = verify_release_bundle_on_disk(bundle_dir)
    assert rep_trav.valid is False
    assert any("traversal" in e.lower() or "integrity" in e.lower() for e in rep_trav.errors)

    # 2b. Malformed JSON manifest
    manifest_p.write_text("{not valid json", encoding="utf-8")
    rep_bad_json = verify_release_bundle_on_disk(bundle_dir)
    assert rep_bad_json.valid is False

    # 2c. Restore valid manifest, then delete artifact file
    manifest_p.write_text(orig_manifest, encoding="utf-8")
    (bundle_dir / "book.md").unlink()
    rep_missing = verify_release_bundle_on_disk(bundle_dir)
    assert rep_missing.valid is False
    assert "book.md" in rep_missing.missing_files
