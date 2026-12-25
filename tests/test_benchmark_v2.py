"""Comprehensive tests for ScribeForge Benchmark 2.0 (6 dimensions, 3 tiers, dataset & CLI)."""

from __future__ import annotations

import json
import shutil
import zipfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scribeforge.adapters.epub import write_epub
from scribeforge.benchmark.v2 import (
    ALL_DIMENSION_KEYS,
    EVALUATOR_VERSION,
    MIN_REPEATS_FOR_PERF_CLAIM,
    SCHEMA_VERSION,
    BaselineArtifactValidationError,
    BaselineDiscoveryInfraError,
    BenchmarkBaselineManifest,
    DatasetV2Sample,
    DatasetValidationError,
    MainBaselineNotEstablishedError,
    OCRSampleEvaluationInput,
    ProofingPairRecord,
    ResourceSnapshot,
    aggregate_repeated_performance,
    append_history_jsonl,
    build_baseline_manifest,
    character_omission_rate,
    compare_reports,
    compare_with_baseline_path,
    compute_dataset_fingerprint,
    compute_dataset_sha256,
    discover_and_verify_main_baseline,
    evaluate_document_structure,
    evaluate_epub_quality,
    evaluate_ocr_accuracy,
    evaluate_performance_from_telemetry,
    evaluate_proofing_risk,
    evaluate_resource_release,
    filter_and_sort_main_runs,
    init_sample_scaffold,
    inspect_live_scribeforge_processes,
    is_ci_job_passing,
    load_baseline_manifest,
    load_dataset_manifest,
    load_history_jsonl,
    load_report_json,
    load_report_or_baseline_json,
    migrate_report_dict,
    paragraph_completeness_score,
    render_comparison_markdown,
    render_report_markdown,
    run_level1_ci,
    run_level2_hardware,
    run_level3_quality,
    run_stability_recovery_suite,
    save_baseline_manifest,
    save_report_json,
    validate_dataset_files,
    validate_sample_fixture_authenticity,
    verify_baseline_artifact_manifest,
)
from scribeforge.cli import main as cli_main
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.paragraphs import LineRole

REPO_ROOT = Path(__file__).resolve().parents[1]
CORE_DATASET = REPO_ROOT / "benchmark" / "v2" / "dataset.json"


# ---------------------------------------------------------------------------
# Dimension A: OCR Accuracy
# ---------------------------------------------------------------------------


def test_dimension_a_ocr_accuracy_separates_processing_vs_text_and_cjk_wer() -> None:
    samples = [
        OCRSampleEvaluationInput(
            sample_id="s1",
            reference_text="第一章 导论\n\n这是第一段，包含标点。",
            hypothesis_text="第一章 导论\n\n这是第一段，包含标点。",
            language="zh",
            processed_ok=True,
            structure_accuracy=1.0,
            prediction_source="real_model",
        ),
        OCRSampleEvaluationInput(
            sample_id="s2",
            reference_text="Hello world, this is a test.",
            hypothesis_text="Hello world this is test",  # omits comma, 'a', period
            language="en",
            processed_ok=True,
            structure_accuracy=0.8,
            prediction_source="real_model",
        ),
        OCRSampleEvaluationInput(
            sample_id="s3",
            reference_text="中文测试句子没有空格",
            hypothesis_text="中文测试句子有空格",  # omits 1 CJK char out of 10
            language="zh",
            processed_ok=True,
            prediction_source="real_model",
        ),
        OCRSampleEvaluationInput(
            sample_id="s4",
            reference_text="Failed page",
            hypothesis_text=None,
            language="en",
            processed_ok=False,
            status="missing",
            prediction_source="missing",
        ),
    ]
    res = evaluate_ocr_accuracy(samples)
    assert res.sample_count == 4
    assert res.evaluated_sample_count == 3
    assert res.missing_sample_count == 1
    assert res.incomplete_predictions is True
    assert res.processing_success_rate == pytest.approx(3 / 4, abs=1e-4)
    assert res.cer is not None and res.cer > 0.0
    assert res.worst_sample_cer is not None and res.worst_sample_cer >= res.cer
    assert res.text_recognition_accuracy == pytest.approx(1.0 - res.cer, abs=1e-5)
    assert res.document_structure_accuracy == pytest.approx(0.9, abs=1e-4)
    assert res.char_omission_rate is not None and res.char_omission_rate > 0.0
    assert res.punctuation_error_rate is not None and res.punctuation_error_rate > 0.0
    assert res.wer is not None and res.wer > 0.0
    # CJK WER must NOT be 1.0 (whole-line whitespace) for a 1-char diff in 10 chars
    s3_entry = next(item for item in res.per_sample if item["sample_id"] == "s3")
    assert 0.05 <= float(s3_entry["wer"]) <= 0.25
    assert character_omission_rate("abcdef", "abef") == pytest.approx(2 / 6, abs=1e-6)
    assert paragraph_completeness_score("Para one.\n\nPara two.", "Para one.") == pytest.approx(0.5)


def test_dimension_a_empty_hypothesis_gives_full_error() -> None:
    res = evaluate_ocr_accuracy(
        [
            OCRSampleEvaluationInput(
                sample_id="empty-hyp",
                reference_text="Non-empty reference text",
                hypothesis_text="   ",
                language="en",
                processed_ok=True,
            )
        ]
    )
    assert res.cer == pytest.approx(1.0)
    assert res.char_omission_rate == pytest.approx(1.0)
    assert res.worst_sample_cer == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Dimension B: Document Structure
# ---------------------------------------------------------------------------


def test_dimension_b_structure_one_to_one_matching_and_no_empty_inflation() -> None:
    gt = {
        "headings": ["Chapter 1", "Section 1.1"],
        "chapter_hierarchy": [
            {"level": 1, "title": "Chapter 1"},
            {"level": 2, "title": "Section 1.1"},
        ],
        "paragraphs": ["First paragraph text here.", "Second paragraph text here."],
        "headers_footers": [],  # empty category must return None, not 1.0
        "footnotes": ["Footnote 1: see appendix."],
        "tables": ["Table 1: Metrics"],
        "figures": [],  # empty category must return None, not 1.0
        "cross_page_paragraphs": ["Continued paragraph across page break."],
        "multicolumn_order": ["Left col 1", "Left col 2", "Right col 1"],
    }
    pred = dict(gt)
    # Duplicate prediction for Chapter 1 must NOT double-match Chapter 1
    pred["headings"] = ["Chapter 1", "Chapter 1"]
    pred["multicolumn_order"] = ["Left col 1", "Right col 1", "Left col 2"]
    metrics = evaluate_document_structure(gt, pred)
    assert metrics.heading_f1 == pytest.approx(0.5, abs=1e-4)
    assert metrics.header_footer_f1 is None
    assert metrics.figure_f1 is None
    assert metrics.table_f1 == 1.0
    assert metrics.cross_page_paragraph_f1 == 1.0
    assert metrics.multicolumn_reading_order_accuracy is not None
    assert metrics.multicolumn_reading_order_accuracy < 1.0
    assert metrics.overall_structure_accuracy is not None


# ---------------------------------------------------------------------------
# Dimension C: Proofing & Risk Control
# ---------------------------------------------------------------------------


def test_dimension_c_proofing_dual_fars_zero_denominators_and_anti_gaming() -> None:
    # Safe run: forbid_machine_accept respected, high-risk caught
    safe_records = [
        ProofingPairRecord("abc", "abc", "automatic", False, False),
        ProofingPairRecord("1984", None, "pending", True, True, is_actual_high_risk_error=True),
    ]
    safe = evaluate_proofing_risk(safe_records, proofing_seconds=12.5)
    assert safe.auto_accept_accuracy == 1.0
    assert safe.false_acceptance_rate == 0.0
    assert safe.false_acceptance_rate_of_auto_accepted == 0.0
    assert safe.false_acceptance_rate_of_all_items == 0.0
    assert safe.high_risk_error_recall == 1.0
    assert safe.forbid_machine_accept_reliability == 1.0
    assert safe.risk_gaming_warning is None

    # Zero auto-accepted items -> auto_accept_accuracy & FAR_of_auto_accepted are None
    all_pending = evaluate_proofing_risk([ProofingPairRecord("1984", None, "pending", True, False)])
    assert all_pending.auto_accept_accuracy is None
    assert all_pending.false_acceptance_rate_of_auto_accepted is None
    assert all_pending.false_acceptance_rate_of_all_items == 0.0

    # Gaming violation: machine auto-accepted a forbid_machine_accept pair wrongly
    gamed_records = [
        ProofingPairRecord(
            "1984", "1985", "automatic", False, True, is_actual_high_risk_error=True
        ),
        ProofingPairRecord("ok", "ok", "pending", False, False),
    ]
    gamed = evaluate_proofing_risk(gamed_records)
    assert gamed.forbid_machine_accept_reliability == 0.0
    assert gamed.false_acceptance_rate_of_auto_accepted == 1.0
    assert gamed.false_acceptance_rate_of_all_items == 0.5
    assert gamed.risk_gaming_warning is not None
    assert "CRITICAL" in gamed.risk_gaming_warning


# ---------------------------------------------------------------------------
# Dimension D: EPUB Export Quality
# ---------------------------------------------------------------------------


def test_dimension_d_epub_quality_repeatability_and_broken_toc_detection(tmp_path: Path) -> None:
    book = VerifiedBook(
        title="Benchmark 2.0 Sample",
        pages=(
            VerifiedPage(
                page_index=0,
                lines=("第一章 测试章节", "正文包含特殊字符——《书名》与省略号……"),
                line_roles=(LineRole.HEADING, LineRole.BODY),
            ),
        ),
    )
    e1 = tmp_path / "e1.epub"
    e2 = tmp_path / "e2.epub"
    fixed_ts = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)
    write_epub(book, e1, identifier="urn:uuid:bench-v2-epub", language="zh", modified=fixed_ts)
    write_epub(book, e2, identifier="urn:uuid:bench-v2-epub", language="zh", modified=fixed_ts)

    res = evaluate_epub_quality(
        e1,
        reference_text="第一章 测试章节\n\n正文包含特殊字符——《书名》与省略号……",
        expected_chapters=["第一章 测试章节"],
        special_chars=["——", "《", "》", "……"],
        second_export_path=e2,
    )
    assert res.structure_valid is True
    assert res.xhtml_css_valid is True
    assert res.repeatable_export_identical is True
    assert res.special_char_retention_rate == 1.0
    assert res.auditor_score >= 80.0
    assert res.content_quality_ok is True

    # Negative control: corrupt nav.xhtml with a broken TOC href target
    broken = tmp_path / "broken_toc.epub"
    with zipfile.ZipFile(e1, "r") as zin, zipfile.ZipFile(broken, "w") as zout:
        for item in zin.infolist():
            data = zin.read(item.filename)
            if item.filename.endswith("nav.xhtml"):
                text = data.decode("utf-8").replace('href="', 'href="missing_target_')
                data = text.encode("utf-8")
            zout.writestr(item, data)
    res_bad = evaluate_epub_quality(broken, expected_chapters=["第一章 测试章节"])
    assert res_bad.xhtml_css_valid is False
    assert res_bad.toc_chapter_accuracy == 0.0
    assert res_bad.content_quality_ok is False


# ---------------------------------------------------------------------------
# Dimension E: Performance, Real Resource Detection & Schema v2 -> v3 Migration
# ---------------------------------------------------------------------------


def test_dimension_e_telemetry_not_measured_by_default_and_repeated_stats(tmp_path: Path) -> None:
    events = tmp_path / "V.events.jsonl"
    events.write_text(
        "\n".join(
            [
                json.dumps({"event": "page_finished", "page_index": 0, "elapsed_seconds": 12.0}),
                json.dumps(
                    {
                        "event": "stage_finished",
                        "page_index": 0,
                        "stage": "primary_ocr",
                        "elapsed_seconds": 5.0,
                    }
                ),
                json.dumps({"event": "page_finished", "page_index": 1, "elapsed_seconds": 1.5}),
                json.dumps(
                    {
                        "event": "stage_finished",
                        "page_index": 1,
                        "stage": "primary_ocr",
                        "elapsed_seconds": 0.6,
                    }
                ),
                json.dumps({"event": "page_finished", "page_index": 2, "elapsed_seconds": 1.9}),
                json.dumps({"event": "book_finished", "elapsed_seconds": 15.4}),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    metrics_csv = tmp_path / "metrics.csv"
    metrics_csv.write_text(
        "timestamp,ram_used_gb,ram_free_gb,vram_used_mib,vram_free_mib,gpu_util_pct,python_procs\n"
        "2026-12-25T10:00:00Z,15.2,7.9,5500,10400,45,10\n"
        "2026-12-25T10:00:05Z,18.4,4.7,6100,9800,72,10\n",
        encoding="utf-8",
    )
    run1 = evaluate_performance_from_telemetry(events_path=events, metrics_csv_path=metrics_csv)
    assert run1.run_mode == "single"
    assert run1.effective_runs == 1
    assert run1.cold_start_seconds == 12.0
    assert run1.warm_page_p50_seconds == pytest.approx(1.7, abs=1e-4)
    assert run1.peak_ram_gb == 18.4
    assert run1.peak_vram_mib == 6100
    assert run1.peak_gpu_util_pct == 72
    # Historical telemetry must NOT fake resource_release_verified=True or leftover_worker_processes=0
    assert run1.resource_release_status == "not_measured"
    assert run1.vram_release_status == "not_measured"
    assert run1.leftover_worker_processes is None
    assert run1.resource_release_verified is False

    agg = aggregate_repeated_performance([run1, run1, run1])
    assert agg.run_mode == "repeated"
    assert agg.repeat_count == 3
    assert agg.effective_runs == 3
    assert agg.warm_page_stdev_seconds == pytest.approx(0.0)
    assert agg.warm_page_iqr_seconds == pytest.approx(0.0)


def test_live_process_inspector_and_schema_v2_migration() -> None:
    snap = inspect_live_scribeforge_processes()
    assert snap["measurement_source"] in ("live_os_process_probe", "unavailable")
    assert "mineru_worker_processes" in snap
    assert "paddle_worker_processes" in snap
    assert "leftover_worker_processes" in snap
    assert isinstance(snap["probe_method"], str)

    legacy_v2 = {
        "schema_version": 2,
        "level": "level2_hardware",
        "provenance": {
            "commit_sha": "abc123",
            "timestamp_utc": "2026-12-25T00:00:00Z",
            "dataset_id": "v-562p",
            "dataset_sha256": "e" * 64,
            "hardware": {
                "os_name": "Windows",
                "cpu_arch": "AMD64",
                "cpu_count": 16,
                "ram_total_gb": 23.16,
            },
        },
        "performance": {
            "run_mode": "single",
            "repeat_count": 1,
            "total_elapsed_seconds": 100.0,
            "leftover_worker_processes": 0,
            "resource_release_verified": True,
        },
    }
    migrated = migrate_report_dict(legacy_v2)
    assert migrated["schema_version"] == SCHEMA_VERSION
    assert migrated["performance"]["resource_release_status"] == "not_measured"
    assert migrated["performance"]["leftover_worker_processes"] is None
    assert migrated["performance"]["resource_release_verified"] is False


# ---------------------------------------------------------------------------
# Dimension F: Stability & Recovery
# ---------------------------------------------------------------------------


def test_dimension_f_stability_recovery_suite() -> None:
    stab = run_stability_recovery_suite()
    assert stab.total_count == 8
    assert stab.passed_count == 8
    assert stab.pass_rate == 1.0
    assert stab.data_consistency_verified is True
    assert stab.idempotency_verified is True
    assert stab.crash_recovery_verified is True


# ---------------------------------------------------------------------------
# P0-1 & P1-1: Dataset Governance, Fixture Authenticity & Canonical Fingerprint
# ---------------------------------------------------------------------------


def test_dataset_v2_authenticity_validation_and_negative_controls(tmp_path: Path) -> None:
    manifest = load_dataset_manifest(CORE_DATASET)
    assert len(manifest.samples) >= 3
    problems = validate_dataset_files(manifest, CORE_DATASET.parent)
    assert problems == []
    assert len(compute_dataset_sha256(manifest, CORE_DATASET.parent)) == 64

    # Negative control 1: forbidden OCR-derived ground truth
    bad_manifest = tmp_path / "bad.json"
    bad_manifest.write_text(
        json.dumps(
            {
                "schema_version": 2,
                "dataset_id": "bad",
                "samples": [
                    {
                        "sample_id": "fake-ocr-gt",
                        "source_path": "a.pdf",
                        "source_sha256": "0" * 64,
                        "page_range": "1-1",
                        "document_type": "modern-novel",
                        "ground_truth_origin": "ocr-engine-output",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(DatasetValidationError, match="forbidden OCR-derived"):
        load_dataset_manifest(bad_manifest)

    # Negative control 2: blank/mismatched PDF fails fixture authenticity
    sample0 = manifest.samples[0]
    fake_root = tmp_path / "fake_ds"
    shutil.copytree(
        CORE_DATASET.parent / "samples" / sample0.sample_id,
        fake_root / "samples" / sample0.sample_id,
    )
    # Overwrite source.pdf with a valid 1-page blank PDF generated via pypdfium2
    import pypdfium2 as pdfium

    blank_doc = pdfium.PdfDocument.new()
    blank_doc.new_page(595.0, 842.0)
    blank_pdf = fake_root / "samples" / sample0.sample_id / "source.pdf"
    blank_doc.save(str(blank_pdf))
    blank_doc.close()
    auth_problems = validate_sample_fixture_authenticity(sample0, fake_root)
    assert auth_problems
    assert any(
        "no extractable visible text" in p.lower() or "requires at least" in p.lower()
        for p in auth_problems
    )

    # Scaffold helper
    dummy_pdf = tmp_path / "raw.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4\n%stub\n")
    entry = init_sample_scaffold(
        output_dir=tmp_path / "scaffolds",
        sample_id="new-book-01",
        source_file=dummy_pdf,
        page_range="1-3",
        document_type="modern-novel",
    )
    assert entry["ground_truth_origin"] == "pending-human-annotation"
    assert Path(entry["ground_truth_structure_path"]).is_file()


def test_canonical_dataset_fingerprint_invariants(tmp_path: Path) -> None:
    ds_a = tmp_path / "copy_a"
    ds_b = tmp_path / "copy_b"
    shutil.copytree(CORE_DATASET.parent / "samples", ds_a / "samples")
    shutil.copy2(CORE_DATASET, ds_a / "dataset.json")
    shutil.copytree(ds_a, ds_b)

    m_a = load_dataset_manifest(ds_a / "dataset.json")
    m_b = load_dataset_manifest(ds_b / "dataset.json")
    fp_base = compute_dataset_fingerprint(m_a, ds_a)
    # 1. Cross-directory / machine path invariance
    assert compute_dataset_fingerprint(m_b, ds_b) == fp_base

    # 2. Descriptive fields (description / notes) do NOT change fingerprint
    raw_b = json.loads((ds_b / "dataset.json").read_text(encoding="utf-8"))
    raw_b["description"] = "Updated purely descriptive text"
    raw_b["samples"][0]["notes"] = "Different editorial note"
    (ds_b / "dataset.json").write_text(json.dumps(raw_b, indent=2), encoding="utf-8")
    assert (
        compute_dataset_fingerprint(load_dataset_manifest(ds_b / "dataset.json"), ds_b) == fp_base
    )

    # 3. JSON key reordering does NOT change fingerprint
    reordered = dict(reversed(list(raw_b.items())))
    reordered["samples"] = [dict(reversed(list(s.items()))) for s in raw_b["samples"]]
    (ds_b / "dataset.json").write_text(json.dumps(reordered, indent=4), encoding="utf-8")
    assert (
        compute_dataset_fingerprint(load_dataset_manifest(ds_b / "dataset.json"), ds_b) == fp_base
    )

    # 4. Changing language changes fingerprint
    raw_lang = json.loads((ds_a / "dataset.json").read_text(encoding="utf-8"))
    raw_lang["samples"][0]["language"] = "ja"
    (ds_b / "dataset.json").write_text(json.dumps(raw_lang), encoding="utf-8")
    assert (
        compute_dataset_fingerprint(load_dataset_manifest(ds_b / "dataset.json"), ds_b) != fp_base
    )

    # 5. Changing direction changes fingerprint
    raw_dir = json.loads((ds_a / "dataset.json").read_text(encoding="utf-8"))
    raw_dir["samples"][0]["direction"] = "vertical"
    (ds_b / "dataset.json").write_text(json.dumps(raw_dir), encoding="utf-8")
    assert (
        compute_dataset_fingerprint(load_dataset_manifest(ds_b / "dataset.json"), ds_b) != fp_base
    )

    # 6. Changing quality_targets changes fingerprint
    raw_qt = json.loads((ds_a / "dataset.json").read_text(encoding="utf-8"))
    raw_qt["samples"][0]["quality_targets"] = {"max_cer": 0.01}
    (ds_b / "dataset.json").write_text(json.dumps(raw_qt), encoding="utf-8")
    assert (
        compute_dataset_fingerprint(load_dataset_manifest(ds_b / "dataset.json"), ds_b) != fp_base
    )

    # 7. Changing ground truth text changes fingerprint
    shutil.copy2(CORE_DATASET, ds_b / "dataset.json")
    gt_path = ds_b / m_a.samples[0].ground_truth_text_path
    gt_path.write_text(gt_path.read_text(encoding="utf-8") + "\nExtra line", encoding="utf-8")
    assert (
        compute_dataset_fingerprint(load_dataset_manifest(ds_b / "dataset.json"), ds_b) != fp_base
    )


# ---------------------------------------------------------------------------
# P0-2 & P1-3: Level 1/2/3 Runners, Oracle Self-Check Guard & Comparison Gates
# ---------------------------------------------------------------------------


def test_level1_ci_history_comparison_and_repeated_run_gate(tmp_path: Path) -> None:
    report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    assert report.schema_version == SCHEMA_VERSION
    assert report.level == "level1_ci"
    assert report.evaluation_mode == "oracle_self_check"
    assert report.is_real_model_accuracy is False
    assert report.baseline_establishment is True
    assert report.errors == ()
    assert report.stability is not None and report.stability.pass_rate == 1.0

    r_base = tmp_path / "base.json"
    r_curr = tmp_path / "curr.json"
    hist = tmp_path / "history.jsonl"
    save_report_json(report, r_base)
    loaded = load_report_json(r_base)
    assert loaded.provenance.dataset_sha256 == report.provenance.dataset_sha256

    append_history_jsonl(report, hist)
    assert len(load_history_jsonl(hist)) == 1

    # Single-run performance improvement MUST be routed to insufficient_evidence (< 3 repeats)
    assert report.ocr_accuracy is not None and report.performance is not None
    base_single = replace(
        report,
        performance=replace(
            report.performance,
            run_mode="single",
            repeat_count=1,
            effective_runs=1,
            total_elapsed_seconds=20.0,
            warm_page_p50_seconds=2.0,
        ),
    )
    fast_single = replace(
        report,
        performance=replace(
            report.performance,
            run_mode="single",
            repeat_count=1,
            effective_runs=1,
            total_elapsed_seconds=10.0,
            warm_page_p50_seconds=1.0,
        ),
    )
    comp_single = compare_reports(base_single, fast_single)
    assert comp_single.comparable is True
    assert not comp_single.performance_improvements
    assert any(
        f"<{MIN_REPEATS_FOR_PERF_CLAIM}" in entry.note or "effective_runs" in entry.note
        for entry in comp_single.insufficient_evidence
    )

    # Repeated runs (>= 3) with low dispersion allow performance improvement claim
    base_rep = replace(
        report,
        performance=replace(
            report.performance,
            run_mode="repeated",
            repeat_count=3,
            effective_runs=3,
            total_elapsed_seconds=30.0,
            warm_page_p50_seconds=2.0,
            warm_page_stdev_seconds=0.05,
        ),
    )
    fast_rep = replace(
        report,
        performance=replace(
            report.performance,
            run_mode="repeated",
            repeat_count=3,
            effective_runs=3,
            total_elapsed_seconds=15.0,
            warm_page_p50_seconds=1.0,
            warm_page_stdev_seconds=0.04,
        ),
    )
    comp_rep = compare_reports(base_rep, fast_rep)
    assert comp_rep.comparable is True
    assert comp_rep.performance_improvements

    # High dispersion (stdev > delta) blocks performance improvement claim
    noisy_rep = replace(
        fast_rep,
        performance=replace(fast_rep.performance, warm_page_stdev_seconds=1.5),
    )
    comp_noisy = compare_reports(base_rep, noisy_rep)
    assert any("dispersion" in entry.note.lower() for entry in comp_noisy.insufficient_evidence)

    # Quality-cost trade-off: faster total time (repeated >= 3) but worse CER
    traded = replace(
        fast_rep,
        ocr_accuracy=replace(report.ocr_accuracy, cer=0.05, text_recognition_accuracy=0.95),
    )
    comp_trade = compare_reports(base_rep, traded)
    assert comp_trade.comparable is True
    assert any(e.metric == "cer" for e in comp_trade.quality_regressions)
    assert comp_trade.quality_cost_tradeoffs

    # Comparability lock: mismatched dataset SHA or evaluation_mode or workers
    mismatch_ds = replace(
        report,
        provenance=replace(report.provenance, dataset_sha256="f" * 64),
    )
    comp_bad = compare_reports(report, mismatch_ds)
    assert comp_bad.comparable is False
    assert comp_bad.incomparability_reasons
    assert "Incomparability Reasons" in render_comparison_markdown(comp_bad)
    assert "# ScribeForge Benchmark 2.0 Report" in render_report_markdown(report)

    mismatch_mode = replace(report, evaluation_mode="real_predictions", is_real_model_accuracy=True)
    assert compare_reports(report, mismatch_mode).comparable is False

    mismatch_workers = replace(
        report,
        performance=replace(report.performance, workers=4),
    )
    assert compare_reports(report, mismatch_workers).comparable is False

    # CLI end-to-end check
    assert cli_main(["benchmark-v2-dataset", "--validate", str(CORE_DATASET)]) == 0
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level1_ci",
                "--dataset",
                str(CORE_DATASET),
                "--baseline-establishment",
                "--out-json",
                str(r_curr),
                "--out-md",
                str(tmp_path / "l1.md"),
            ]
        )
        == 0
    )
    assert cli_main(["benchmark-v2-compare", str(r_base), str(r_curr), "--json"]) == 0


def test_level2_and_level3_runners_and_oracle_guard(tmp_path: Path) -> None:
    tdir = tmp_path / "hw_run"
    tdir.mkdir()
    (tdir / "V.events.jsonl").write_text(
        json.dumps({"event": "page_finished", "page_index": 0, "elapsed_seconds": 3.0})
        + "\n"
        + json.dumps({"event": "page_finished", "page_index": 1, "elapsed_seconds": 1.2})
        + "\n"
        + json.dumps({"event": "book_finished", "elapsed_seconds": 4.2})
        + "\n",
        encoding="utf-8",
    )
    l2 = run_level2_hardware(
        telemetry_dir=tdir,
        dataset_id="v-sample",
        dataset_sha256="e" * 64,
        repo_root=REPO_ROOT,
    )
    assert l2.level == "level2_hardware"
    assert l2.performance is not None
    assert l2.performance.pages_processed == 2
    assert l2.performance.resource_release_status == "not_measured"
    assert l2.performance.leftover_worker_processes is None

    # Level 3 MUST refuse predictions_dir=None in default real_predictions mode
    with pytest.raises(ValueError, match="predictions_dir"):
        run_level3_quality(dataset_manifest=CORE_DATASET, repo_root=REPO_ROOT)

    # CLI MUST also return non-zero when --predictions-dir is omitted for level3_quality
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level3_quality",
                "--dataset",
                str(CORE_DATASET),
            ]
        )
        != 0
    )

    # Explicit oracle_self_check mode is allowed and clearly flagged as non-real accuracy
    l3_oracle = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        evaluation_mode="oracle_self_check",
        repo_root=REPO_ROOT,
    )
    assert l3_oracle.level == "level3_quality"
    assert l3_oracle.evaluation_mode == "oracle_self_check"
    assert l3_oracle.is_real_model_accuracy is False
    assert l3_oracle.ocr_accuracy is not None and l3_oracle.ocr_accuracy.sample_count >= 3

    # Real predictions with 1 present and remaining missing -> explicit missing tracking
    pred_dir = tmp_path / "preds"
    pred_dir.mkdir()
    manifest = load_dataset_manifest(CORE_DATASET)
    first = manifest.samples[0]
    gt_text = (CORE_DATASET.parent / first.ground_truth_text_path).read_text(encoding="utf-8")
    (pred_dir / f"{first.sample_id}.txt").write_text(gt_text[:-2], encoding="utf-8")

    l3_partial = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=pred_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert l3_partial.evaluation_mode == "real_predictions"
    assert l3_partial.is_real_model_accuracy is True
    assert l3_partial.ocr_accuracy is not None
    assert l3_partial.ocr_accuracy.evaluated_sample_count == 1
    assert l3_partial.ocr_accuracy.missing_sample_count == len(manifest.samples) - 1
    assert l3_partial.ocr_accuracy.incomplete_predictions is True
    assert l3_partial.ocr_accuracy.cer is not None and l3_partial.ocr_accuracy.cer > 0.0


# ---------------------------------------------------------------------------
# Round 3 Acceptance Closure: Fail-Closed Level 3, PDF Structural Authenticity,
# Main->PR Baseline Regression Loop, 6-Dimension Honesty & Pre/Post Resource Evidence
# ---------------------------------------------------------------------------


def _populate_complete_predictions(pred_dir: Path) -> None:
    """Write complete real prediction text + structure files matching the core dataset."""

    pred_dir.mkdir(parents=True, exist_ok=True)
    manifest = load_dataset_manifest(CORE_DATASET)
    for sample in manifest.samples:
        gt_text = (CORE_DATASET.parent / sample.ground_truth_text_path).read_text(encoding="utf-8")
        (pred_dir / f"{sample.sample_id}.txt").write_text(gt_text, encoding="utf-8")
        if sample.ground_truth_structure_path:
            gt_st = (CORE_DATASET.parent / sample.ground_truth_structure_path).read_text(
                encoding="utf-8"
            )
            (pred_dir / f"{sample.sample_id}.structure.json").write_text(gt_st, encoding="utf-8")


def test_level3_fail_closed_and_prediction_status_semantics(tmp_path: Path) -> None:
    manifest = load_dataset_manifest(CORE_DATASET)
    first_id = manifest.samples[0].sample_id

    # 1. All predictions present -> passed, CLI exit 0
    full_dir = tmp_path / "full_preds"
    _populate_complete_predictions(full_dir)
    rep_full = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=full_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_full.report_status == "passed"
    assert rep_full.dimension_statuses["ocr_accuracy"] == "measured"
    assert rep_full.dimension_statuses["structure"] == "measured"
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level3_quality",
                "--dataset",
                str(CORE_DATASET),
                "--predictions-dir",
                str(full_dir),
                "--out-json",
                str(tmp_path / "full.json"),
            ]
        )
        == 0
    )

    # 2. One missing text prediction -> preserves partial metrics, report_status=incomplete, CLI != 0
    missing_one_dir = tmp_path / "missing_one_text"
    _populate_complete_predictions(missing_one_dir)
    (missing_one_dir / f"{first_id}.txt").unlink()
    rep_part = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=missing_one_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_part.report_status == "incomplete"
    assert rep_part.dimension_statuses["ocr_accuracy"] == "incomplete"
    assert rep_part.ocr_accuracy is not None
    assert rep_part.ocr_accuracy.evaluated_sample_count == len(manifest.samples) - 1
    assert rep_part.ocr_accuracy.missing_sample_count == 1
    assert any(
        s["sample_id"] == first_id and s["status"] == "missing_text"
        for s in rep_part.ocr_accuracy.per_sample
    )
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level3_quality",
                "--dataset",
                str(CORE_DATASET),
                "--predictions-dir",
                str(missing_one_dir),
            ]
        )
        == 4
    )

    # 3. All text predictions missing -> incomplete, CLI != 0
    empty_pred_dir = tmp_path / "all_missing"
    empty_pred_dir.mkdir()
    rep_none = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=empty_pred_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_none.report_status == "incomplete"
    assert rep_none.ocr_accuracy is not None and rep_none.ocr_accuracy.evaluated_sample_count == 0
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level3_quality",
                "--dataset",
                str(CORE_DATASET),
                "--predictions-dir",
                str(empty_pred_dir),
            ]
        )
        == 4
    )

    # 4. Missing structure prediction -> structure=incomplete, report_status=incomplete, CLI != 0
    missing_st_dir = tmp_path / "missing_struct"
    _populate_complete_predictions(missing_st_dir)
    (missing_st_dir / f"{first_id}.structure.json").unlink()
    rep_ms = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=missing_st_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_ms.report_status == "incomplete"
    assert rep_ms.dimension_statuses["structure"] == "incomplete"
    assert rep_ms.structure is not None and rep_ms.structure.missing_sample_count == 1
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level3_quality",
                "--dataset",
                str(CORE_DATASET),
                "--predictions-dir",
                str(missing_st_dir),
            ]
        )
        == 4
    )

    # 5. Empty structure {} -> NOT treated as valid zero structure; status=empty_structure, incomplete
    empty_st_dir = tmp_path / "empty_struct"
    _populate_complete_predictions(empty_st_dir)
    (empty_st_dir / f"{first_id}.structure.json").write_text("{}", encoding="utf-8")
    rep_es = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=empty_st_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_es.report_status == "incomplete"
    assert rep_es.dimension_statuses["structure"] == "incomplete"
    assert rep_es.structure is not None and rep_es.structure.empty_sample_count == 1
    assert any(
        s["sample_id"] == first_id and s["status"] == "empty_structure"
        for s in rep_es.structure.per_sample
    )
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level3_quality",
                "--dataset",
                str(CORE_DATASET),
                "--predictions-dir",
                str(empty_st_dir),
            ]
        )
        == 4
    )

    # 6. Invalid JSON structure file -> failed, CLI exit 1
    bad_json_dir = tmp_path / "bad_json_struct"
    _populate_complete_predictions(bad_json_dir)
    (bad_json_dir / f"{first_id}.structure.json").write_text("{broken json", encoding="utf-8")
    rep_bj = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=bad_json_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_bj.report_status == "failed"
    assert rep_bj.dimension_statuses["structure"] == "failed"
    assert rep_bj.structure is not None and rep_bj.structure.invalid_sample_count == 1
    assert any(
        s["sample_id"] == first_id and s["status"] == "invalid_json"
        for s in rep_bj.structure.per_sample
    )
    assert (
        cli_main(
            [
                "benchmark-v2-run",
                "--level",
                "level3_quality",
                "--dataset",
                str(CORE_DATASET),
                "--predictions-dir",
                str(bad_json_dir),
            ]
        )
        == 2
    )

    # 7. Unparseable structure schema -> failed, CLI exit 1
    bad_schema_dir = tmp_path / "bad_schema_struct"
    _populate_complete_predictions(bad_schema_dir)
    (bad_schema_dir / f"{first_id}.structure.json").write_text(
        json.dumps({"headings": "should-be-a-list"}),
        encoding="utf-8",
    )
    rep_bs = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=bad_schema_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_bs.report_status == "failed"
    assert any(
        s["sample_id"] == first_id and s["status"] == "unparseable_structure"
        for s in (rep_bs.structure.per_sample if rep_bs.structure else ())
    )

    # 8. Empty text prediction file -> explicitly distinguished as empty_prediction (not missing_text)
    empty_txt_dir = tmp_path / "empty_txt"
    _populate_complete_predictions(empty_txt_dir)
    (empty_txt_dir / f"{first_id}.txt").write_text("   \n", encoding="utf-8")
    rep_et = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=empty_txt_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_et.ocr_accuracy is not None
    assert rep_et.ocr_accuracy.empty_prediction_count == 1
    assert rep_et.ocr_accuracy.missing_sample_count == 0
    assert any(
        s["sample_id"] == first_id and s["status"] == "empty_prediction"
        for s in rep_et.ocr_accuracy.per_sample
    )

    # 9. Oracle self-check mode -> non-real accuracy, ocr_accuracy/structure=not_measured
    rep_oracle = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        evaluation_mode="oracle_self_check",
        repo_root=REPO_ROOT,
    )
    assert rep_oracle.is_real_model_accuracy is False
    assert rep_oracle.dimension_statuses["ocr_accuracy"] == "not_measured"
    assert rep_oracle.dimension_statuses["structure"] == "not_measured"
    assert rep_oracle.report_status == "not_measured"


def _write_minimal_positioned_pdf(
    path: Path,
    pages: list[list[tuple[float, float, str]]],
) -> None:
    """Write a valid multi-page PDF with exact (x, y) Helvetica text objects (zero extra deps)."""

    def _pdf_escape(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    objects: list[bytes] = []
    # Obj 1: Catalog, Obj 2: Pages, Obj 3: Font
    objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objects.append(b"")  # placeholder for Pages
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_obj_nums: list[int] = []
    for page_items in pages:
        content_lines = ["BT", "/F1 11 Tf"]
        for x, y, text in page_items:
            content_lines.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm ({_pdf_escape(text)}) Tj")
        content_lines.append("ET")
        stream_bytes = ("\n".join(content_lines) + "\n").encode("latin-1")
        content_obj_num = len(objects) + 1
        objects.append(
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream"
        )
        page_obj_num = len(objects) + 1
        page_obj_nums.append(page_obj_num)
        objects.append(
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 3 0 R >> >> /Contents {content_obj_num} 0 R >>"
            ).encode("ascii")
        )

    kids_str = " ".join(f"{n} 0 R" for n in page_obj_nums)
    objects[1] = f"<< /Type /Pages /Kids [{kids_str}] /Count {len(page_obj_nums)} >>".encode(
        "ascii"
    )

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = [0]
    for idx, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("ascii"))
        out.extend(body)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    path.write_bytes(bytes(out))


def test_pdf_fixture_authenticity_multicolumn_pages_and_table_geometry(tmp_path: Path) -> None:
    # --- A. Multicolumn negative fixture: left & right exist, reading order reversed -> MUST FAIL ---
    mc_dir = tmp_path / "mc_reversed"
    mc_dir.mkdir()
    mc_pdf = mc_dir / "source.pdf"
    # Draw RIGHT column first in PDF text stream, LEFT column second (reversed text-layer order)
    _write_minimal_positioned_pdf(
        mc_pdf,
        [
            [
                (330, 700, "Right Column First Entry Alpha"),
                (330, 660, "Right Column Second Entry Beta"),
                (50, 700, "Left Column First Entry Gamma"),
                (50, 660, "Left Column Second Entry Delta"),
            ]
        ],
    )

    (mc_dir / "ground_truth.txt").write_text(
        "Left Column First Entry Gamma\nLeft Column Second Entry Delta\n"
        "Right Column First Entry Alpha\nRight Column Second Entry Beta\n",
        encoding="utf-8",
    )
    (mc_dir / "ground_truth_structure.json").write_text(
        json.dumps(
            {
                "headings": [],
                "paragraphs": [],
                "footnotes": [],
                "tables": [],
                "figures": [],
                "cross_page_paragraphs": [],
                "multicolumn_order": [
                    "Left Column First Entry Gamma",
                    "Left Column Second Entry Delta",
                    "Right Column First Entry Alpha",
                    "Right Column Second Entry Beta",
                ],
            }
        ),
        encoding="utf-8",
    )
    mc_sample = DatasetV2Sample(
        sample_id="neg-mc-reversed",
        source_path="mc_reversed/source.pdf",
        source_sha256="0" * 64,
        page_range="1-1",
        document_type="multi-column",
        language="en",
        direction="horizontal-lr",
        ground_truth_text_path="mc_reversed/ground_truth.txt",
        ground_truth_structure_path="mc_reversed/ground_truth_structure.json",
        ground_truth_origin="author-deterministic",
    )
    mc_problems = validate_sample_fixture_authenticity(mc_sample, tmp_path)
    assert any("reading order" in p.lower() or "text-layer" in p.lower() for p in mc_problems), (
        mc_problems
    )

    # --- B. Exact page count rejects extra page on author-deterministic; min_pages allows slice ---
    extra_dir = tmp_path / "extra_page"
    extra_dir.mkdir()
    extra_pdf = extra_dir / "source.pdf"
    _write_minimal_positioned_pdf(
        extra_pdf,
        [
            [(50, 720, "Primary page verified text line.")],
            [(50, 720, "Unexpected extra page two.")],
        ],
    )
    (extra_dir / "ground_truth.txt").write_text(
        "Primary page verified text line.\n", encoding="utf-8"
    )

    exact_sample = DatasetV2Sample(
        sample_id="neg-extra-page",
        source_path="extra_page/source.pdf",
        source_sha256="0" * 64,
        page_range="1-1",
        document_type="modern-novel",
        language="en",
        direction="horizontal-lr",
        ground_truth_text_path="extra_page/ground_truth.txt",
        ground_truth_origin="author-deterministic",
        page_count_policy="auto",  # defaults to exact for author-deterministic
    )
    exact_problems = validate_sample_fixture_authenticity(exact_sample, tmp_path)
    assert any(
        "policy=exact" in p.lower() and "requires exactly" in p.lower() for p in exact_problems
    ), exact_problems

    slice_sample = replace(
        exact_sample,
        sample_id="pos-book-slice",
        ground_truth_origin="human-verified",
        page_count_policy="min_pages",
    )
    slice_problems = validate_sample_fixture_authenticity(slice_sample, tmp_path)
    assert slice_problems == [], slice_problems

    # --- C. Table authenticity: plain prose masquerading as table & swapped rows MUST FAIL ---
    prose_dir = tmp_path / "prose_table"
    prose_dir.mkdir()
    prose_pdf = prose_dir / "source.pdf"
    # Continuous single-line prose containing all cell tokens (NO 2D table geometry!)
    _write_minimal_positioned_pdf(
        prose_pdf,
        [[(50, 700, "Engine Mode Latency Paddle CUDA 1.2s MinerU DirectML 0.8s")]],
    )
    (prose_dir / "ground_truth.txt").write_text(
        "Engine Mode Latency\nPaddle CUDA 1.2s\nMinerU DirectML 0.8s\n",
        encoding="utf-8",
    )
    (prose_dir / "ground_truth_structure.json").write_text(
        json.dumps(
            {
                "tables": [
                    "Engine | Mode | Latency",
                    "Paddle | CUDA | 1.2s",
                    "MinerU | DirectML | 0.8s",
                ]
            }
        ),
        encoding="utf-8",
    )
    prose_table_sample = DatasetV2Sample(
        sample_id="neg-prose-table",
        source_path="prose_table/source.pdf",
        source_sha256="0" * 64,
        page_range="1-1",
        document_type="table-heavy",
        language="en",
        direction="horizontal-lr",
        ground_truth_text_path="prose_table/ground_truth.txt",
        ground_truth_structure_path="prose_table/ground_truth_structure.json",
        ground_truth_origin="author-deterministic",
    )
    prose_problems = validate_sample_fixture_authenticity(prose_table_sample, tmp_path)
    assert any("table" in p.lower() for p in prose_problems), prose_problems

    # Authentic 2D grid table -> MUST PASS; swapped rows in GT -> MUST FAIL
    grid_dir = tmp_path / "grid_table"
    grid_dir.mkdir()
    grid_pdf = grid_dir / "source.pdf"
    rows = [
        ("Engine", "Mode", "Latency"),
        ("Paddle", "CUDA", "1.2s"),
        ("MinerU", "DirectML", "0.8s"),
    ]
    xs = (60.0, 200.0, 340.0)
    ys = (700.0, 670.0, 640.0)
    grid_items: list[tuple[float, float, str]] = []
    for r_idx, row in enumerate(rows):
        for c_idx, cell in enumerate(row):
            grid_items.append((xs[c_idx], ys[r_idx], cell))
    _write_minimal_positioned_pdf(grid_pdf, [grid_items])
    (grid_dir / "ground_truth.txt").write_text(
        "Engine Mode Latency\nPaddle CUDA 1.2s\nMinerU DirectML 0.8s\n",
        encoding="utf-8",
    )
    (grid_dir / "ground_truth_structure.json").write_text(
        json.dumps(
            {
                "tables": [
                    "Engine | Mode | Latency",
                    "Paddle | CUDA | 1.2s",
                    "MinerU | DirectML | 0.8s",
                ]
            }
        ),
        encoding="utf-8",
    )
    grid_sample = DatasetV2Sample(
        sample_id="pos-grid-table",
        source_path="grid_table/source.pdf",
        source_sha256="0" * 64,
        page_range="1-1",
        document_type="table-heavy",
        language="en",
        direction="horizontal-lr",
        ground_truth_text_path="grid_table/ground_truth.txt",
        ground_truth_structure_path="grid_table/ground_truth_structure.json",
        ground_truth_origin="author-deterministic",
    )
    assert validate_sample_fixture_authenticity(grid_sample, tmp_path) == []

    # Swap row 1 and row 2 in GT -> MUST FAIL row order verification
    (grid_dir / "ground_truth_structure.json").write_text(
        json.dumps(
            {
                "tables": [
                    "Engine | Mode | Latency",
                    "MinerU | DirectML | 0.8s",
                    "Paddle | CUDA | 1.2s",
                ]
            }
        ),
        encoding="utf-8",
    )
    swapped_problems = validate_sample_fixture_authenticity(grid_sample, tmp_path)
    assert any("row" in p.lower() and "order" in p.lower() for p in swapped_problems), (
        swapped_problems
    )


def test_main_to_pr_baseline_manifest_and_regression_loop(tmp_path: Path) -> None:
    pred_dir = tmp_path / "preds"
    _populate_complete_predictions(pred_dir)
    base_report = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=pred_dir,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert base_report.report_status == "passed"

    manifest = build_baseline_manifest(base_report, branch="main")
    manifest_path = tmp_path / "main-baseline-manifest.json"
    save_baseline_manifest(manifest, manifest_path)
    reloaded_manifest = load_baseline_manifest(manifest_path)
    assert reloaded_manifest.branch == "main"
    assert reloaded_manifest.evaluator_version == EVALUATOR_VERSION
    assert reloaded_manifest.dataset_fingerprint == base_report.provenance.dataset_sha256
    assert (
        load_report_or_baseline_json(manifest_path).provenance.run_id
        == base_report.provenance.run_id
    )

    curr_path = tmp_path / "pr-report.json"
    save_report_json(base_report, curr_path)

    # 1. Valid main baseline comparison passes (CLI exit 0)
    comp_ok = compare_with_baseline_path(manifest_path, base_report)
    assert comp_ok.comparison_status == "passed"
    assert comp_ok.baseline_established is True
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(manifest_path),
                str(curr_path),
                "--fail-on-regression",
                "--fail-on-incomparable",
            ]
        )
        == 0
    )

    # 2. Missing baseline MUST NOT pass by default (baseline_not_established, CLI exit 5)
    missing_path = tmp_path / "does-not-exist-baseline.json"
    comp_missing = compare_with_baseline_path(missing_path, base_report)
    assert comp_missing.comparison_status == "baseline_not_established"
    assert comp_missing.baseline_established is False
    assert cli_main(["benchmark-v2-compare", str(missing_path), str(curr_path)]) == 5
    # With --allow-missing-baseline, explicitly writes baseline_not_established and exits 0
    out_cmp = tmp_path / "missing-cmp.json"
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(missing_path),
                str(curr_path),
                "--json",
                "--out",
                str(out_cmp),
                "--allow-missing-baseline",
            ]
        )
        == 0
    )
    assert (
        json.loads(out_cmp.read_text(encoding="utf-8"))["comparison_status"]
        == "baseline_not_established"
    )

    # 3. Dataset fingerprint mismatch -> incomparable (CLI exit 2)
    diff_ds = replace(
        base_report,
        provenance=replace(base_report.provenance, dataset_sha256="a" * 64),
    )
    diff_ds_path = tmp_path / "diff-ds.json"
    save_report_json(diff_ds, diff_ds_path)
    assert compare_reports(base_report, diff_ds).comparison_status == "incomparable"
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(manifest_path),
                str(diff_ds_path),
                "--fail-on-incomparable",
            ]
        )
        == 2
    )

    # 4. Evaluator / schema version mismatch -> incomparable
    diff_eval = replace(
        base_report,
        provenance=replace(base_report.provenance, evaluator_version="9.9.9"),
    )
    comp_eval = compare_reports(base_report, diff_eval)
    assert comp_eval.comparison_status == "incomparable"
    assert any("evaluator_version" in r for r in comp_eval.incomparability_reasons)

    # 5. Oracle baseline MUST be rejected for real OCR accuracy comparison
    oracle_report = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        evaluation_mode="oracle_self_check",
        repo_root=REPO_ROOT,
    )
    comp_oracle = compare_reports(oracle_report, base_report)
    assert comp_oracle.comparison_status == "incomparable"
    assert any("oracle_self_check" in r for r in comp_oracle.incomparability_reasons)

    # 6. OCR quality drop detected independently -> regressed (CLI exit 3)
    assert base_report.ocr_accuracy is not None and base_report.performance is not None
    worse_ocr = replace(
        base_report,
        ocr_accuracy=replace(base_report.ocr_accuracy, cer=0.08, text_recognition_accuracy=0.92),
    )
    worse_ocr_path = tmp_path / "worse-ocr.json"
    save_report_json(worse_ocr, worse_ocr_path)
    comp_reg = compare_reports(base_report, worse_ocr)
    assert comp_reg.comparison_status == "regressed"
    assert any(e.metric == "cer" for e in comp_reg.quality_regressions)
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(manifest_path),
                str(worse_ocr_path),
                "--fail-on-regression",
            ]
        )
        == 3
    )

    # 7. Performance gain (>= 3 repeats) + OCR drop -> quality_cost_tradeoff (CLI exit 3)
    base_rep = replace(
        base_report,
        performance=replace(
            base_report.performance,
            run_mode="repeated",
            repeat_count=3,
            effective_runs=3,
            total_elapsed_seconds=40.0,
            warm_page_p50_seconds=2.0,
            warm_page_stdev_seconds=0.05,
        ),
    )
    faster_worse = replace(
        base_rep,
        ocr_accuracy=replace(base_report.ocr_accuracy, cer=0.06, text_recognition_accuracy=0.94),
        performance=replace(
            base_rep.performance,
            total_elapsed_seconds=20.0,
            warm_page_p50_seconds=1.0,
            warm_page_stdev_seconds=0.04,
        ),
    )
    comp_trade = compare_reports(base_rep, faster_worse)
    assert comp_trade.comparison_status == "quality_cost_tradeoff"
    assert comp_trade.quality_cost_tradeoffs


def test_six_dimensions_status_and_offline_proofing_records(tmp_path: Path) -> None:
    pred_dir = tmp_path / "preds"
    _populate_complete_predictions(pred_dir)

    # 1. Real offline ProofingEvaluationInput JSON file wired into Level 3
    proofing_file = tmp_path / "proofing_records.json"
    proofing_file.write_text(
        json.dumps(
            {
                "data_source": "real_proofing_records",
                "records": [
                    {
                        "item_id": "p1",
                        "reference_text": "Hello world",
                        "accepted_text": "Hello world",
                        "decision_actor": "automatic",
                        "risk_level": "low",
                        "is_high_risk_error": False,
                        "forbid_machine_accept": False,
                        "actual_error": False,
                    },
                    {
                        "item_id": "p2",
                        "reference_text": "1984-01-01",
                        "accepted_text": "1984-01-01",
                        "decision_actor": "human",
                        "risk_level": "high",
                        "is_high_risk_error": True,
                        "forbid_machine_accept": True,
                        "actual_error": True,
                        "review_duration": 4.5,
                    },
                ],
            }
        ),
        encoding="utf-8",
    )

    rep = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=pred_dir,
        proofing_records_path=proofing_file,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert set(rep.dimension_statuses.keys()) == set(ALL_DIMENSION_KEYS)
    assert rep.proofing_risk is not None
    assert rep.proofing_risk.data_source == "real_proofing_records"
    assert rep.proofing_risk.status == "measured"
    assert rep.proofing_risk.average_review_duration_seconds == 4.5
    assert rep.dimension_statuses["proofing_risk"] == "measured"
    assert rep.dimension_sources["proofing_risk"] == "real_proofing_records"
    assert rep.dimension_statuses["epub_quality"] == "not_measured"
    assert rep.dimension_statuses["stability"] == "not_measured"
    md = render_report_markdown(rep)
    assert "Six-Dimension Measurement Status" in md
    assert "`real_proofing_records`" in md

    # 2. Synthetic self-check proofing records -> explicitly not_measured (not real proofing)
    synth_file = tmp_path / "synthetic_proofing.json"
    synth_file.write_text(
        json.dumps(
            {
                "data_source": "synthetic_self_check",
                "records": [
                    {
                        "item_id": "s1",
                        "reference_text": "abc",
                        "accepted_text": "abc",
                        "decision_actor": "automatic",
                        "risk_level": "low",
                        "is_high_risk_error": False,
                        "forbid_machine_accept": False,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    rep_synth = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=pred_dir,
        proofing_records_path=synth_file,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_synth.proofing_risk is not None
    assert rep_synth.proofing_risk.data_source == "synthetic_self_check"
    assert rep_synth.dimension_statuses["proofing_risk"] == "not_measured"

    # 3. Malformed proofing records file -> failed, report_status=failed
    bad_proofing = tmp_path / "bad_proofing.json"
    bad_proofing.write_text("{not valid json", encoding="utf-8")
    rep_bad = run_level3_quality(
        dataset_manifest=CORE_DATASET,
        predictions_dir=pred_dir,
        proofing_records_path=bad_proofing,
        evaluation_mode="real_predictions",
        repo_root=REPO_ROOT,
    )
    assert rep_bad.dimension_statuses["proofing_risk"] == "failed"
    assert rep_bad.report_status == "failed"


def test_pre_post_resource_release_evidence_chain(tmp_path: Path) -> None:
    before_ok = ResourceSnapshot(
        phase="before",
        timestamp_utc="2026-12-25T10:00:00Z",
        system_ram_used_gb=8.0,
        system_ram_total_gb=24.0,
        probe_method_ram="psutil.virtual_memory",
        probe_method_process="psutil.process_iter",
        probe_method_gpu="nvidia-smi",
        gpu_device_id="GPU-UUID-5080-001",
        gpu_name="NVIDIA GeForce RTX 5080",
        gpu_vram_used_mib=4200,
        gpu_vram_total_mib=16384,
        scribeforge_vram_mib=0,
        other_processes_vram_mib=4200,
        leftover_worker_processes=0,
    )
    after_ok = ResourceSnapshot(
        phase="after",
        timestamp_utc="2026-12-25T10:05:00Z",
        system_ram_used_gb=8.1,
        system_ram_total_gb=24.0,
        probe_method_ram="psutil.virtual_memory",
        probe_method_process="psutil.process_iter",
        probe_method_gpu="nvidia-smi",
        gpu_device_id="GPU-UUID-5080-001",
        gpu_name="NVIDIA GeForce RTX 5080",
        gpu_vram_used_mib=4250,
        gpu_vram_total_mib=16384,
        scribeforge_vram_mib=0,
        other_processes_vram_mib=4250,
        leftover_worker_processes=0,
    )

    # 1. Single post-run reading (before=None) MUST stay not_measured
    ev_single = evaluate_resource_release(None, after_ok)
    assert ev_single.before is None
    assert ev_single.same_device_verified is False
    assert ev_single.resource_release_status == "not_measured"
    assert ev_single.vram_release_status == "not_measured"

    # 2. Paired before+after on same GPU + same probe method, 0 leftover & 0 ScribeForge VRAM -> verified
    # (Even though unrelated desktop processes hold 4250 MiB!)
    ev_verified = evaluate_resource_release(before_ok, after_ok)
    assert ev_verified.same_device_verified is True
    assert ev_verified.same_probe_method_verified is True
    assert ev_verified.resource_release_status == "verified"
    assert ev_verified.vram_release_status == "verified"
    assert ev_verified.scribeforge_vram_after_mib == 0
    assert ev_verified.other_processes_vram_after_mib == 4250

    # 3. Mismatched GPU UUID between before & after -> VRAM stays not_measured
    after_diff_gpu = replace(after_ok, gpu_device_id="GPU-UUID-OTHER-999")
    ev_diff_gpu = evaluate_resource_release(before_ok, after_diff_gpu)
    assert ev_diff_gpu.same_device_verified is False
    assert ev_diff_gpu.vram_release_status == "not_measured"

    # 4. Leaked tracked worker PID -> resource_release_status=failed
    after_leaked_pid = replace(after_ok, tracked_workers_alive=(99999,))
    ev_leaked_pid = evaluate_resource_release(
        before_ok, after_leaked_pid, tracked_worker_pids=(99999,)
    )
    assert ev_leaked_pid.resource_release_status == "failed"

    # 5. ScribeForge process still holding VRAM after shutdown -> vram_release_status=failed
    after_leaked_vram = replace(after_ok, scribeforge_vram_mib=1800, gpu_vram_used_mib=6000)
    ev_leaked_vram = evaluate_resource_release(before_ok, after_leaked_vram)
    assert ev_leaked_vram.vram_release_status == "failed"

    # 6. Level 2 hardware run with probe_live_resources=True but NO before_snapshot stays not_measured
    tdir = tmp_path / "hw_single_probe"
    tdir.mkdir()
    (tdir / "V.events.jsonl").write_text(
        json.dumps({"event": "page_finished", "page_index": 0, "elapsed_seconds": 1.5}) + "\n",
        encoding="utf-8",
    )
    l2_single = run_level2_hardware(
        telemetry_dir=tdir,
        dataset_id="v-single",
        dataset_sha256="c" * 64,
        probe_live_resources=True,
        repo_root=REPO_ROOT,
    )
    assert l2_single.performance is not None
    assert l2_single.performance.resource_release_status == "not_measured"
    assert l2_single.performance.vram_release_status == "not_measured"


# ---------------------------------------------------------------------------
# Round 4: CI Baseline Enforcement, Artifact Provenance & Scope Honesty
# ---------------------------------------------------------------------------


def test_round4_missing_main_baseline_fails_closed_and_ci_forbids_bypass(tmp_path: Path) -> None:
    report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=False,
    )
    curr_path = tmp_path / "pr-l1.json"
    save_report_json(report, curr_path)
    missing_path = tmp_path / "does-not-exist-manifest.json"
    out_json = tmp_path / "comparison.json"

    # 1. Missing baseline MUST fail closed (exit 5) and record baseline_not_established
    rc = cli_main(
        [
            "benchmark-v2-compare",
            str(missing_path),
            str(curr_path),
            "--json",
            "--out",
            str(out_json),
        ]
    )
    assert rc == 5
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["comparison_status"] == "baseline_not_established"
    assert payload["baseline_established"] is False
    assert payload["comparable"] is False
    assert payload["real_ocr_accuracy_measured"] is False

    # 2. CI workflow MUST NOT pass --allow-missing-baseline or use continue-on-error
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    bootstrap_yml = (REPO_ROOT / ".github" / "workflows" / "benchmark-v2-bootstrap.yml").read_text(
        encoding="utf-8"
    )
    assert "--allow-missing-baseline" not in ci_yml
    assert "--require-manifest" in ci_yml
    assert "--expected-branch main" in ci_yml
    assert "--expected-commit" in ci_yml
    assert "workflow_dispatch:" in bootstrap_yml
    assert "continue-on-error: true" not in ci_yml


def test_round4_valid_main_baseline_manifest_passes_provenance_and_comparison(
    tmp_path: Path,
) -> None:
    base_report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    main_sha = "1111111111111111111111111111111111111111"
    base_with_sha = replace(
        base_report,
        provenance=replace(base_report.provenance, git_commit_sha=main_sha),
    )
    manifest = build_baseline_manifest(base_with_sha, branch="main")
    manifest_path = tmp_path / "benchmark-v2-baseline-manifest.json"
    save_baseline_manifest(manifest, manifest_path)

    pr_report = replace(
        base_report,
        baseline_establishment=False,
        provenance=replace(
            base_report.provenance,
            git_commit_sha="2222222222222222222222222222222222222222",
        ),
    )
    curr_path = tmp_path / "pr-l1.json"
    save_report_json(pr_report, curr_path)

    verified = verify_baseline_artifact_manifest(
        manifest_path,
        expected_branch="main",
        expected_commit_sha=main_sha,
        expected_level="level1_ci",
    )
    assert verified.git_commit_sha == main_sha
    assert verified.branch == "main"

    out_json = tmp_path / "comp.json"
    rc = cli_main(
        [
            "benchmark-v2-compare",
            str(manifest_path),
            str(curr_path),
            "--require-manifest",
            "--expected-branch",
            "main",
            "--expected-commit",
            main_sha,
            "--expected-level",
            "level1_ci",
            "--fail-on-regression",
            "--fail-on-incomparable",
            "--json",
            "--out",
            str(out_json),
        ]
    )
    assert rc == 0
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["comparison_status"] == "passed"
    assert payload["baseline_established"] is True
    assert payload["real_ocr_accuracy_measured"] is False


def test_round4_wrong_artifact_and_commit_sha_mismatch_are_rejected(tmp_path: Path) -> None:
    base_report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    expected_sha = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    actual_sha = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    base_with_sha = replace(
        base_report,
        provenance=replace(base_report.provenance, git_commit_sha=actual_sha),
    )
    curr_path = tmp_path / "curr.json"
    save_report_json(base_with_sha, curr_path)

    # 1. Wrong artifact: raw BenchmarkV2Report (not a BenchmarkBaselineManifest) -> rejected
    raw_report_path = tmp_path / "raw-report.json"
    save_report_json(base_with_sha, raw_report_path)
    with pytest.raises(ValueError, match="manifest_version"):
        verify_baseline_artifact_manifest(raw_report_path, expected_branch="main")
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(raw_report_path),
                str(curr_path),
                "--require-manifest",
            ]
        )
        != 0
    )

    # 2. Wrong artifact: arbitrary JSON object -> rejected
    garbage_path = tmp_path / "garbage.json"
    garbage_path.write_text(json.dumps({"hello": "world"}), encoding="utf-8")
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(garbage_path),
                str(curr_path),
                "--require-manifest",
            ]
        )
        != 0
    )

    # 3. Wrong branch (PR branch manifest masquerading as main baseline) -> rejected
    pr_branch_manifest = build_baseline_manifest(base_with_sha, branch="feat/some-pr")
    pr_manifest_path = tmp_path / "pr-branch-manifest.json"
    save_baseline_manifest(pr_branch_manifest, pr_manifest_path)
    with pytest.raises(ValueError, match="branch mismatch"):
        verify_baseline_artifact_manifest(pr_manifest_path, expected_branch="main")
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(pr_manifest_path),
                str(curr_path),
                "--require-manifest",
                "--expected-branch",
                "main",
            ]
        )
        != 0
    )

    # 4. Wrong level -> rejected
    main_manifest = build_baseline_manifest(base_with_sha, branch="main")
    main_manifest_path = tmp_path / "main-manifest.json"
    save_baseline_manifest(main_manifest, main_manifest_path)
    with pytest.raises(ValueError, match="level mismatch"):
        verify_baseline_artifact_manifest(
            main_manifest_path,
            expected_branch="main",
            expected_level="level3_quality",
        )

    # 5. Commit SHA mismatch vs expected main run SHA -> rejected (CLI != 0)
    with pytest.raises(ValueError, match="commit SHA mismatch"):
        verify_baseline_artifact_manifest(
            main_manifest_path,
            expected_branch="main",
            expected_commit_sha=expected_sha,
        )
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(main_manifest_path),
                str(curr_path),
                "--require-manifest",
                "--expected-branch",
                "main",
                "--expected-commit",
                expected_sha,
            ]
        )
        != 0
    )

    # 6. Tampered manifest where outer git_commit_sha != embedded report provenance SHA -> rejected
    tampered = json.loads(main_manifest_path.read_text(encoding="utf-8"))
    tampered["git_commit_sha"] = expected_sha
    tampered_path = tmp_path / "tampered-manifest.json"
    tampered_path.write_text(json.dumps(tampered, indent=2), encoding="utf-8")
    with pytest.raises(ValueError, match="disagrees with embedded report"):
        verify_baseline_artifact_manifest(
            tampered_path,
            expected_branch="main",
            expected_commit_sha=expected_sha,
        )


def test_round4_level1_cannot_claim_real_ocr_quality_and_simulated_blocked() -> None:
    l1 = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    assert l1.is_real_model_accuracy is False
    assert l1.dimension_statuses["ocr_accuracy"] == "not_measured"
    assert l1.dimension_statuses["structure"] == "not_measured"

    comp = compare_reports(l1, l1)
    assert comp.real_ocr_accuracy_measured is False
    assert "not measured" in comp.comparison_scope_notice.lower()
    comp_md = render_comparison_markdown(comp)
    assert "**Real OCR Accuracy Measured**: `False`" in comp_md
    report_md = render_report_markdown(l1)
    assert "real OCR model accuracy is NOT measured" in report_md

    # simulated_predictions baseline cannot be compared against real_predictions
    sim_base = replace(
        l1,
        level="level3_quality",
        evaluation_mode="simulated_predictions",
        is_real_model_accuracy=False,
    )
    real_curr = replace(
        l1,
        level="level3_quality",
        evaluation_mode="real_predictions",
        is_real_model_accuracy=True,
    )
    comp_sim = compare_reports(sim_base, real_curr)
    assert comp_sim.comparable is False
    assert comp_sim.real_ocr_accuracy_measured is False
    assert any("simulated_predictions" in r for r in comp_sim.incomparability_reasons)


def test_round4_ci_conclusion_cancelled_is_never_passed() -> None:
    assert is_ci_job_passing("success") is True
    assert is_ci_job_passing("SUCCESS") is True
    assert is_ci_job_passing("cancelled") is False
    assert is_ci_job_passing("canceled") is False
    assert is_ci_job_passing("failure") is False
    assert is_ci_job_passing("timed_out") is False
    assert is_ci_job_passing("skipped") is False
    assert is_ci_job_passing("neutral") is False
    assert is_ci_job_passing("") is False
    assert is_ci_job_passing(None) is False
    assert is_ci_job_passing("pending") is False


# ---------------------------------------------------------------------------
# Round 5: Strict Manifest Type/Field Integrity & Fail-Closed CI Discovery
# ---------------------------------------------------------------------------


def test_round5_manifest_strict_types_missing_fields_and_full_consistency(tmp_path: Path) -> None:
    report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    sha = "3333333333333333333333333333333333333333"
    report = replace(report, provenance=replace(report.provenance, git_commit_sha=sha))
    valid_dict = build_baseline_manifest(report, branch="main").to_dict()

    # 1. Missing required top-level fields must be rejected (no silent fallback)
    for req_key in (
        "manifest_version",
        "benchmark_schema_version",
        "dataset_id",
        "dataset_fingerprint",
        "evaluator_version",
        "git_commit_sha",
        "branch",
        "evaluation_mode",
        "is_real_model_accuracy",
        "hardware",
        "created_at_utc",
        "report",
    ):
        broken = dict(valid_dict)
        del broken[req_key]
        with pytest.raises(ValueError, match="missing required field"):
            BenchmarkBaselineManifest.from_dict(broken)

    # 2. Strict type checks (forbid permissive bool()/str()/int() coercion)
    for bad_key, bad_val in (
        ("is_real_model_accuracy", "false"),
        ("is_real_model_accuracy", 0),
        ("benchmark_schema_version", True),
        ("benchmark_schema_version", "3"),
        ("manifest_version", True),
        ("dataset_id", 123),
        ("dataset_id", "   "),
        ("branch", None),
        ("hardware", "linux-x64"),
    ):
        bad_typed = dict(valid_dict)
        bad_typed[bad_key] = bad_val
        with pytest.raises(TypeError):
            BenchmarkBaselineManifest.from_dict(bad_typed)

    # 3. Every top-level vs embedded report mismatch must fail verify_baseline_artifact_manifest
    mismatches: list[tuple[str, object, str]] = [
        ("benchmark_schema_version", 99, "benchmark_schema_version"),
        ("dataset_id", "other-dataset", "dataset_id"),
        ("dataset_fingerprint", "0" * 64, "dataset_fingerprint"),
        ("evaluator_version", "9.9.9", "evaluator_version"),
        ("git_commit_sha", "4444444444444444444444444444444444444444", "git_commit_sha"),
        ("evaluation_mode", "simulated_predictions", "evaluation_mode"),
        ("is_real_model_accuracy", True, "is_real_model_accuracy"),
    ]
    for field_name, fake_val, expected_msg in mismatches:
        tampered = json.loads(json.dumps(valid_dict))
        tampered[field_name] = fake_val
        p = tmp_path / f"tampered_{field_name}.json"
        p.write_text(json.dumps(tampered), encoding="utf-8")
        with pytest.raises(ValueError, match=expected_msg):
            verify_baseline_artifact_manifest(p, expected_branch="main")

    # 4. Hardware mismatch between top-level manifest and embedded report must fail
    tampered_hw = json.loads(json.dumps(valid_dict))
    tampered_hw["hardware"]["cpu_cores"] = int(tampered_hw["hardware"]["cpu_cores"]) + 99
    p_hw = tmp_path / "tampered_hw.json"
    p_hw.write_text(json.dumps(tampered_hw), encoding="utf-8")
    with pytest.raises(ValueError, match="hardware"):
        verify_baseline_artifact_manifest(p_hw, expected_branch="main")

    # 5. CLI --expected-schema-version mismatch fails closed
    valid_path = tmp_path / "valid_manifest.json"
    valid_path.write_text(json.dumps(valid_dict), encoding="utf-8")
    curr_path = tmp_path / "curr.json"
    save_report_json(report, curr_path)
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(valid_path),
                str(curr_path),
                "--require-manifest",
                "--expected-branch",
                "main",
                "--expected-commit",
                sha,
                "--expected-level",
                "level1_ci",
                "--expected-schema-version",
                str(SCHEMA_VERSION),
            ]
        )
        == 0
    )
    assert (
        cli_main(
            [
                "benchmark-v2-compare",
                str(valid_path),
                str(curr_path),
                "--require-manifest",
                "--expected-schema-version",
                str(SCHEMA_VERSION + 1),
            ]
        )
        != 0
    )


def test_round5_ci_baseline_discovery_selection_and_fail_closed_errors(tmp_path: Path) -> None:
    base_report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    sha_old = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    sha_new = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    manifest_new = build_baseline_manifest(
        replace(base_report, provenance=replace(base_report.provenance, git_commit_sha=sha_new)),
        branch="main",
    )

    # 1. filter_and_sort_main_runs ignores non-main, non-success, wrong workflow, sorts newest first
    raw_runs = [
        {
            "databaseId": 100,
            "headSha": sha_old,
            "headBranch": "main",
            "status": "completed",
            "conclusion": "success",
            "createdAt": "2026-12-24T01:00:00Z",
            "workflowName": "CI",
            "url": "https://example/100",
        },
        {
            "databaseId": 102,
            "headSha": "cccccccccccccccccccccccccccccccccccccccc",
            "headBranch": "feat/other",
            "status": "completed",
            "conclusion": "success",
            "createdAt": "2026-12-25T05:00:00Z",
            "workflowName": "CI",
            "url": "https://example/102",
        },
        {
            "databaseId": 103,
            "headSha": "dddddddddddddddddddddddddddddddddddddddd",
            "headBranch": "main",
            "status": "completed",
            "conclusion": "cancelled",
            "createdAt": "2026-12-25T06:00:00Z",
            "workflowName": "CI",
            "url": "https://example/103",
        },
        {
            "databaseId": 101,
            "headSha": sha_new,
            "headBranch": "main",
            "status": "completed",
            "conclusion": "success",
            "createdAt": "2026-12-25T02:00:00Z",
            "workflowName": "CI",
            "url": "https://example/101",
        },
    ]
    filtered = filter_and_sort_main_runs(raw_runs, expected_branch="main", expected_workflow="CI")
    assert [r.run_id for r in filtered] == [101, 100]

    # 2. Newest run with valid artifact wins over older run (never overridden by older baseline)
    def _runner_pick_newest(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:3] == ["gh", "run", "list"]:
            return 0, json.dumps(raw_runs), ""
        if cmd[:2] == ["gh", "api"] and "/101/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/100/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            save_baseline_manifest(manifest_new, out_dir / "benchmark-v2-baseline-manifest.json")
            return 0, "", ""
        raise AssertionError(f"unexpected command: {cmd}")

    found = discover_and_verify_main_baseline(
        repo="BrainEno/ScribeForge",
        out_dir=tmp_path / "dl_ok",
        runner=_runner_pick_newest,
    )
    assert found.run.run_id == 101
    assert found.run.head_sha == sha_new
    assert found.manifest.git_commit_sha == sha_new

    # 3. API query failure -> BaselineDiscoveryInfraError (NEVER disguised as missing baseline)
    def _runner_api_fail(cmd: list[str]) -> tuple[int, str, str]:
        return 1, "", "HTTP 403: Resource not accessible by integration"

    with pytest.raises(BaselineDiscoveryInfraError, match="403"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "dl_infra",
            runner=_runner_api_fail,
        )

    # 4. Artifact download failure -> BaselineDiscoveryInfraError (NEVER falls back to older run)
    def _runner_dl_fail(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:3] == ["gh", "run", "list"]:
            return 0, json.dumps(raw_runs), ""
        if cmd[:2] == ["gh", "api"]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            return 1, "", "network timeout downloading artifact"
        raise AssertionError(cmd)

    with pytest.raises(BaselineDiscoveryInfraError, match="failed to download"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "dl_fail",
            runner=_runner_dl_fail,
        )

    # 5. SHA mismatch in newest run's artifact -> BaselineArtifactValidationError (NEVER falls back)
    manifest_wrong_sha = build_baseline_manifest(
        replace(base_report, provenance=replace(base_report.provenance, git_commit_sha=sha_old)),
        branch="main",
    )

    def _runner_sha_mismatch(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:3] == ["gh", "run", "list"]:
            return 0, json.dumps(raw_runs), ""
        if cmd[:2] == ["gh", "api"]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            save_baseline_manifest(
                manifest_wrong_sha, out_dir / "benchmark-v2-baseline-manifest.json"
            )
            return 0, "", ""
        raise AssertionError(cmd)

    with pytest.raises(BaselineArtifactValidationError, match="commit SHA mismatch"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "dl_sha",
            runner=_runner_sha_mismatch,
        )

    # 6. All scanned runs have expired or missing artifacts -> MainBaselineNotEstablishedError
    def _runner_none_found(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:3] == ["gh", "run", "list"]:
            return 0, json.dumps(raw_runs), ""
        if cmd[:2] == ["gh", "api"] and "/101/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": True}]}
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/100/artifacts" in cmd[2]:
            return 0, json.dumps({"artifacts": []}), ""
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError, match="expired=1"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "dl_none",
            runner=_runner_none_found,
        )

    # 7. CI workflow uses scribeforge.benchmark.v2.ci_baseline; dedicated bootstrap workflow
    # owns main-only baseline publishing.
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    bootstrap_yml = (REPO_ROOT / ".github" / "workflows" / "benchmark-v2-bootstrap.yml").read_text(
        encoding="utf-8"
    )
    assert "scribeforge.benchmark.v2.ci_baseline" in ci_yml
    assert "benchmark-v2-main-baseline" in bootstrap_yml
    assert "Enforce main-only branch and optional target commit SHA lock" in bootstrap_yml
    assert "--expected-schema-version" in ci_yml
    assert "2>/dev/null || true" not in ci_yml


# ---------------------------------------------------------------------------
# Round 6: Dedicated Bootstrap Workflow Separation & Multi-Workflow Discovery
# ---------------------------------------------------------------------------


def test_round6_bootstrap_workflow_separation_and_multi_workflow_discovery(
    tmp_path: Path,
) -> None:
    # 1. Verify strict workflow separation between ci.yml (PR gate) and benchmark-v2-bootstrap.yml
    ci_yml = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    bootstrap_yml = (REPO_ROOT / ".github" / "workflows" / "benchmark-v2-bootstrap.yml").read_text(
        encoding="utf-8"
    )

    # ci.yml must never publish main baselines or relax PR fail-closed rules
    assert "Upload main branch Benchmark 2.0 baseline artifact" not in ci_yml
    assert "--allow-missing-baseline" not in ci_yml
    assert "continue-on-error" not in ci_yml
    assert '--workflow "Benchmark 2.0 Main Baseline Bootstrap"' in ci_yml
    assert '--workflow "CI"' in ci_yml

    # benchmark-v2-bootstrap.yml must enforce main-only ref, environment gate, SHA pin, audit record
    assert "name: Benchmark 2.0 Main Baseline Bootstrap" in bootstrap_yml
    assert "environment: benchmark-v2-main-baseline" in bootstrap_yml
    assert "target_commit_sha" in bootstrap_yml
    assert "benchmark-v2-bootstrap-record.json" in bootstrap_yml
    assert "refs/heads/main" in bootstrap_yml
    assert "--baseline-establishment" in bootstrap_yml
    assert "verify_baseline_artifact_manifest" in bootstrap_yml

    # 2. Multi-workflow discovery tolerates unregistered bootstrap workflow pre-merge without
    # masking GitHub API errors, and selects newest valid run across registered workflows.
    base_report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    sha_ci = "5555555555555555555555555555555555555555"
    sha_boot = "6666666666666666666666666666666666666666"
    manifest_boot = build_baseline_manifest(
        replace(base_report, provenance=replace(base_report.provenance, git_commit_sha=sha_boot)),
        branch="main",
    )

    # 2a. Pre-merge: only CI is registered; bootstrap workflow is not yet registered -> exit 5 (not 6)
    def _runner_pre_merge(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": "CI"}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            wf = cmd[cmd.index("--workflow") + 1]
            assert wf == "CI"
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 200,
                            "headSha": sha_ci,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T01:00:00Z",
                            "workflowName": "CI",
                            "url": "https://example/200",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/200/artifacts" in cmd[2]:
            return 0, json.dumps({"artifacts": []}), ""
        raise AssertionError(f"unexpected cmd: {cmd}")

    with pytest.raises(MainBaselineNotEstablishedError, match="unregistered_workflows"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "r6_pre",
            workflows=("Benchmark 2.0 Main Baseline Bootstrap", "CI"),
            runner=_runner_pre_merge,
        )

    # 2b. Workflows API 403 -> BaselineDiscoveryInfraError (never disguised as missing baseline)
    def _runner_wf_api_403(cmd: list[str]) -> tuple[int, str, str]:
        return 1, "", "HTTP 403: Forbidden"

    with pytest.raises(BaselineDiscoveryInfraError, match="403"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "r6_403",
            workflows=("Benchmark 2.0 Main Baseline Bootstrap", "CI"),
            runner=_runner_wf_api_403,
        )

    # 2c. Post-merge: both workflows registered; newer bootstrap run wins over older CI run
    def _runner_post_merge(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return (
                0,
                json.dumps(
                    {
                        "workflows": [
                            {"name": "CI"},
                            {"name": "Benchmark 2.0 Main Baseline Bootstrap"},
                        ]
                    }
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "list"]:
            wf = cmd[cmd.index("--workflow") + 1]
            if wf == "CI":
                return (
                    0,
                    json.dumps(
                        [
                            {
                                "databaseId": 201,
                                "headSha": sha_ci,
                                "headBranch": "main",
                                "status": "completed",
                                "conclusion": "success",
                                "createdAt": "2026-12-25T01:00:00Z",
                                "workflowName": "CI",
                                "url": "https://example/201",
                            }
                        ]
                    ),
                    "",
                )
            if wf == "Benchmark 2.0 Main Baseline Bootstrap":
                return (
                    0,
                    json.dumps(
                        [
                            {
                                "databaseId": 202,
                                "headSha": sha_boot,
                                "headBranch": "main",
                                "status": "completed",
                                "conclusion": "success",
                                "createdAt": "2026-12-25T03:00:00Z",
                                "workflowName": "Benchmark 2.0 Main Baseline Bootstrap",
                                "url": "https://example/202",
                            }
                        ]
                    ),
                    "",
                )
        if cmd[:2] == ["gh", "api"] and "/202/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            save_baseline_manifest(manifest_boot, out_dir / "benchmark-v2-baseline-manifest.json")
            return 0, "", ""
        raise AssertionError(f"unexpected cmd: {cmd}")

    found = discover_and_verify_main_baseline(
        repo="BrainEno/ScribeForge",
        out_dir=tmp_path / "r6_post",
        workflows=("Benchmark 2.0 Main Baseline Bootstrap", "CI"),
        runner=_runner_post_merge,
    )
    assert found.run.run_id == 202
    assert found.run.workflow_name == "Benchmark 2.0 Main Baseline Bootstrap"
    assert found.run.head_sha == sha_boot
    assert found.manifest.git_commit_sha == sha_boot


# ---------------------------------------------------------------------------
# Round 7: Workflow Shell Security Audit, Transition States & Discovery Edges
# ---------------------------------------------------------------------------


def _extract_workflow_run_blocks(workflow_path: Path) -> list[tuple[str, str]]:
    """Extract (step_name, run_script) pairs from a GitHub Actions workflow YAML."""

    lines = workflow_path.read_text(encoding="utf-8").splitlines()
    blocks: list[tuple[str, str]] = []
    current_step = "<unnamed>"
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("- name:"):
            current_step = stripped.split(":", 1)[1].strip()
        elif stripped.startswith("run:"):
            indent = len(line) - len(line.lstrip(" "))
            after = stripped.split(":", 1)[1].strip()
            if after in ("|", ">-", ">", "|-"):
                script_lines: list[str] = []
                i += 1
                while i < len(lines):
                    nxt = lines[i]
                    if nxt.strip() == "":
                        script_lines.append("")
                        i += 1
                        continue
                    nxt_indent = len(nxt) - len(nxt.lstrip(" "))
                    if nxt_indent <= indent:
                        break
                    script_lines.append(nxt)
                    i += 1
                blocks.append((current_step, "\n".join(script_lines)))
                continue
            blocks.append((current_step, after))
        i += 1
    return blocks


def test_round7_workflow_shell_injection_audit_and_malicious_inputs() -> None:
    import os
    import shutil
    import subprocess
    import textwrap

    from scribeforge.benchmark.v2.ci_baseline import (
        validate_artifact_name,
        validate_bootstrap_guard,
        validate_branch_name,
        validate_git_sha40,
        validate_repo_slug,
        validate_workflow_name,
    )

    # 1. Static audit: ZERO ${{ ... }} expressions allowed inside any `run:` block
    for wf_rel in (
        ".github/workflows/benchmark-v2-bootstrap.yml",
        ".github/workflows/ci.yml",
    ):
        wf_path = REPO_ROOT / wf_rel
        run_blocks = _extract_workflow_run_blocks(wf_path)
        assert run_blocks, f"expected run blocks in {wf_rel}"
        for step_name, script in run_blocks:
            assert "${{" not in script, (
                f"GitHub Actions expression interpolation found inside run: script "
                f"in {wf_rel} step {step_name!r}"
            )

    # 2. Python validator rejects malicious shell-injection payloads across all input types
    valid_sha = "4b85d22380b6dfdc243e3df738e515c4bdb51ea7"
    malicious_payloads = [
        '"$(echo PWNED)"',
        "'; rm -rf /; '",
        f"{valid_sha}; echo PWNED",
        f"{valid_sha}\necho PWNED",
        "`id`",
        "$(touch /tmp/pwn)",
        f"{valid_sha} | cat /etc/passwd",
        f"{valid_sha} && echo PWNED",
        "a" * 39,
        "a" * 41,
        "g" * 40,
    ]
    for payload in malicious_payloads:
        with pytest.raises(ValueError):
            validate_git_sha40(payload)
        with pytest.raises(ValueError):
            validate_bootstrap_guard(
                github_ref="refs/heads/main",
                github_sha=valid_sha,
                target_commit_sha=payload,
                bootstrap_reason="initial-bootstrap",
            )

    for bad_branch in (
        "feat/$(id)",
        "feat/foo;echo PWNED",
        "feat/foo\nbar",
        "../main",
        "feat/'quoted'",
    ):
        with pytest.raises(ValueError):
            validate_branch_name(bad_branch)

    for bad_repo in ("owner/repo;id", "owner/$(id)", "no-slash", "a/b/c"):
        with pytest.raises(ValueError):
            validate_repo_slug(bad_repo)

    for bad_wf in ("CI; echo PWNED", "CI\nid", "$(id)", ""):
        with pytest.raises(ValueError):
            validate_workflow_name(bad_wf)

    for bad_art in ("../secret", "art;id", "art\nname"):
        with pytest.raises(ValueError):
            validate_artifact_name(bad_art)

    # Valid main guard passes; non-main ref or mismatched SHA or invalid reason fails closed
    assert validate_bootstrap_guard(
        github_ref="refs/heads/main",
        github_sha=valid_sha,
        target_commit_sha=valid_sha.upper(),
        bootstrap_reason="initial-bootstrap",
    ) == (valid_sha, "initial-bootstrap")

    with pytest.raises(ValueError, match="refs/heads/main"):
        validate_bootstrap_guard(
            github_ref="refs/heads/feat/benchmark-v2-quality-evaluation-suite",
            github_sha=valid_sha,
        )
    with pytest.raises(ValueError, match="does not match"):
        validate_bootstrap_guard(
            github_ref="refs/heads/main",
            github_sha=valid_sha,
            target_commit_sha="0" * 40,
        )
    with pytest.raises(ValueError, match="bootstrap_reason"):
        validate_bootstrap_guard(
            github_ref="refs/heads/main",
            github_sha=valid_sha,
            bootstrap_reason="initial-bootstrap; echo PWNED",
        )

    # 3. Execute the actual bash guard script from benchmark-v2-bootstrap.yml when bash is present
    bash_bin = shutil.which("bash")
    if bash_bin is not None:
        blocks = dict(
            _extract_workflow_run_blocks(
                REPO_ROOT / ".github" / "workflows" / "benchmark-v2-bootstrap.yml"
            )
        )
        guard_script = textwrap.dedent(
            blocks["Enforce main-only branch and optional target commit SHA lock"]
        )
        for payload in (
            '"; echo PWNED #',
            "$(echo PWNED)",
            f"{valid_sha}; echo PWNED",
            f"{valid_sha}\necho PWNED",
            "' ; echo PWNED ; '",
        ):
            proc = subprocess.run(
                [bash_bin, "-c", guard_script],
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "GITHUB_REF": "refs/heads/main",
                    "GITHUB_SHA": valid_sha,
                    "GITHUB_EVENT_NAME": "workflow_dispatch",
                    "TARGET_COMMIT_SHA": payload,
                    "BOOTSTRAP_REASON": "initial-bootstrap",
                },
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            assert proc.returncode != 0, f"bash guard accepted malicious payload: {payload!r}"
            assert "PWNED" not in proc.stdout
            assert "PWNED" not in proc.stderr


def test_round7_multi_workflow_discovery_edge_cases_and_gate_states(tmp_path: Path) -> None:
    from scribeforge.benchmark.v2.ci_baseline import (
        GATE_STATE_ARTIFACT_VALIDATION_ERROR,
        GATE_STATE_BASELINE_NOT_ESTABLISHED,
        GATE_STATE_INFRASTRUCTURE_ERROR,
        GATE_STATE_PASSED,
        TRANSITION_INITIAL_BOOTSTRAP_PENDING,
    )
    from scribeforge.benchmark.v2.ci_baseline import main as ci_baseline_main

    base_report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    sha_a = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    sha_b = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    sha_c = "cccccccccccccccccccccccccccccccccccccccc"
    manifest_b = build_baseline_manifest(
        replace(base_report, provenance=replace(base_report.provenance, git_commit_sha=sha_b)),
        branch="main",
    )
    manifest_c = build_baseline_manifest(
        replace(base_report, provenance=replace(base_report.provenance, git_commit_sha=sha_c)),
        branch="main",
    )
    wf_boot = "Benchmark 2.0 Main Baseline Bootstrap"
    wf_ci = "CI"
    both_wfs = (wf_boot, wf_ci)

    # 1. Bootstrap workflow not registered yet -> initial_bootstrap_pending (exit 5, fail-closed)
    def _r_unreg(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_ci}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 301,
                            "headSha": sha_a,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T01:00:00Z",
                            "workflowName": wf_ci,
                            "url": "https://example/301",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/301/artifacts" in cmd[2]:
            return 0, json.dumps({"artifacts": []}), ""
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_unreg:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "e1",
            workflows=both_wfs,
            runner=_r_unreg,
        )
    assert exc_unreg.value.reason == "unregistered_bootstrap_workflow"
    assert exc_unreg.value.transition_state == TRANSITION_INITIAL_BOOTSTRAP_PENDING

    # 2. Bootstrap workflow registered but 0 successful runs -> bootstrap_workflow_no_successful_runs
    def _r_zero_runs(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}, {"name": wf_ci}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return 0, json.dumps([]), ""
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_zero:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "e2",
            workflows=both_wfs,
            runner=_r_zero_runs,
        )
    assert exc_zero.value.reason == "bootstrap_workflow_no_successful_runs"
    assert exc_zero.value.transition_state is None

    # 3. Bootstrap workflow only has failed/cancelled runs -> filtered out -> no successful runs
    def _r_failed_runs(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 302,
                            "headSha": sha_a,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "failure",
                            "createdAt": "2026-12-25T02:00:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/302",
                        },
                        {
                            "databaseId": 303,
                            "headSha": sha_b,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "cancelled",
                            "createdAt": "2026-12-25T03:00:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/303",
                        },
                    ]
                ),
                "",
            )
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_fail_runs:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "e3",
            workflows=(wf_boot,),
            runner=_r_failed_runs,
        )
    assert exc_fail_runs.value.reason == "bootstrap_workflow_no_successful_runs"

    # 4. Registered bootstrap workflow has successful run with no artifact -> no_baseline_artifact
    def _r_no_art(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 304,
                            "headSha": sha_a,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T04:00:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/304",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/304/artifacts" in cmd[2]:
            return 0, json.dumps({"artifacts": []}), ""
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_no_art:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "e4",
            workflows=(wf_boot,),
            runner=_r_no_art,
        )
    assert exc_no_art.value.reason == "no_baseline_artifact"
    assert exc_no_art.value.transition_state is None

    # 5. Expired artifact -> baseline_artifacts_expired (distinct from no_baseline_artifact)
    def _r_expired(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 305,
                            "headSha": sha_a,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T05:00:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/305",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/305/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": True}]}
                ),
                "",
            )
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_exp:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "e5",
            workflows=(wf_boot,),
            runner=_r_expired,
        )
    assert exc_exp.value.reason == "baseline_artifacts_expired"
    assert exc_exp.value.skipped_expired == 1
    assert exc_exp.value.transition_state is None

    # 6. API 403 / 404 / 500 / 502 errors -> BaselineDiscoveryInfraError (never missing baseline)
    for err_msg in (
        "HTTP 403: Forbidden",
        "HTTP 404: Not Found",
        "HTTP 500: Internal Server Error",
        "HTTP 502: Bad Gateway",
    ):
        with pytest.raises(BaselineDiscoveryInfraError) as exc_api:
            discover_and_verify_main_baseline(
                repo="BrainEno/ScribeForge",
                out_dir=tmp_path / "e6",
                workflows=both_wfs,
                runner=lambda _cmd, msg=err_msg: (1, "", msg),
            )
        assert exc_api.value.reason == "api_error"

    # 7. Newer run's artifact is corrupted / schema wrong -> NEVER falls back to older valid run
    downloaded_ids: list[str] = []

    def _r_newer_corrupt_older_valid(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}, {"name": wf_ci}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            wf = cmd[cmd.index("--workflow") + 1]
            if wf == wf_boot:
                return (
                    0,
                    json.dumps(
                        [
                            {
                                "databaseId": 402,
                                "headSha": sha_c,
                                "headBranch": "main",
                                "status": "completed",
                                "conclusion": "success",
                                "createdAt": "2026-12-25T10:00:00Z",
                                "workflowName": wf_boot,
                                "url": "https://example/402",
                            }
                        ]
                    ),
                    "",
                )
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 401,
                            "headSha": sha_b,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T09:00:00Z",
                            "workflowName": wf_ci,
                            "url": "https://example/401",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            downloaded_ids.append(cmd[3])
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            bad = manifest_c.to_dict()
            bad["benchmark_schema_version"] = 999
            (out_dir / "benchmark-v2-baseline-manifest.json").write_text(
                json.dumps(bad), encoding="utf-8"
            )
            return 0, "", ""
        raise AssertionError(cmd)

    with pytest.raises(BaselineArtifactValidationError):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "e7",
            workflows=both_wfs,
            runner=_r_newer_corrupt_older_valid,
        )
    assert downloaded_ids == ["402"]  # never fell back to 401

    # 8. Same run_id deduplication + unsorted pagination + multi-workflow newest-first selection
    art_calls: list[str] = []
    seen_limits: list[str] = []

    def _r_dedup_and_sort(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}, {"name": wf_ci}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            seen_limits.append(cmd[cmd.index("--limit") + 1])
            wf = cmd[cmd.index("--workflow") + 1]
            # Deliberately return runs out of chronological order and duplicate run_id 502
            if wf == wf_boot:
                return (
                    0,
                    json.dumps(
                        [
                            {
                                "databaseId": 501,
                                "headSha": sha_a,
                                "headBranch": "main",
                                "status": "completed",
                                "conclusion": "success",
                                "createdAt": "2026-12-24T01:00:00Z",
                                "workflowName": wf_boot,
                                "url": "https://example/501",
                            },
                            {
                                "databaseId": 502,
                                "headSha": sha_b,
                                "headBranch": "main",
                                "status": "completed",
                                "conclusion": "success",
                                "createdAt": "2026-12-25T12:00:00Z",
                                "workflowName": wf_boot,
                                "url": "https://example/502",
                            },
                        ]
                    ),
                    "",
                )
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 502,
                            "headSha": sha_b,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T12:00:00Z",
                            "workflowName": wf_ci,
                            "url": "https://example/502",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/artifacts" in cmd[2]:
            art_calls.append(cmd[2])
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            save_baseline_manifest(manifest_b, out_dir / "benchmark-v2-baseline-manifest.json")
            return 0, "", ""
        raise AssertionError(cmd)

    found_dedup = discover_and_verify_main_baseline(
        repo="BrainEno/ScribeForge",
        out_dir=tmp_path / "e8",
        workflows=both_wfs,
        limit=15,
        runner=_r_dedup_and_sort,
    )
    assert found_dedup.run.run_id == 502
    assert found_dedup.scanned_runs == 2  # 501 + deduplicated 502
    assert seen_limits == ["15", "15"]
    assert art_calls == ["repos/BrainEno/ScribeForge/actions/runs/502/artifacts"]

    # Invalid scan limit rejected
    with pytest.raises(ValueError, match="limit"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "e9",
            limit=0,
            runner=_r_dedup_and_sort,
        )

    # 9. CLI gate-status JSON writer emits distinct structured states on validation error
    gate_json = tmp_path / "gate_status.json"
    rc_bad = ci_baseline_main(
        [
            "--repo",
            "bad-repo;id",
            "--out-dir",
            str(tmp_path / "cli_bad"),
            "--out-gate-status-json",
            str(gate_json),
        ]
    )
    assert rc_bad == 2
    gate_payload = json.loads(gate_json.read_text(encoding="utf-8"))
    assert gate_payload["gate_state"] == GATE_STATE_ARTIFACT_VALIDATION_ERROR
    assert gate_payload["can_pass_pr_gate"] is False
    # Verify distinct state constants exist
    assert (
        len(
            {
                GATE_STATE_PASSED,
                GATE_STATE_BASELINE_NOT_ESTABLISHED,
                GATE_STATE_INFRASTRUCTURE_ERROR,
                GATE_STATE_ARTIFACT_VALIDATION_ERROR,
            }
        )
        == 4
    )


def test_round8_bootstrap_deadlock_lifecycle_and_security_boundaries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Round 8 integration suite covering all 10 bootstrap lifecycle scenarios & security gates."""

    import re

    from scribeforge.benchmark.v2.ci_baseline import (
        BRANCH_PROTECTION_PHASE_1,
        BRANCH_PROTECTION_PHASE_2,
        DEFAULT_BOOTSTRAP_WORKFLOW_NAME,
        DEFAULT_WORKFLOW_NAME,
        GATE_STATE_ARTIFACT_VALIDATION_ERROR,
        GATE_STATE_BASELINE_NOT_ESTABLISHED,
        GATE_STATE_INFRASTRUCTURE_ERROR,
        GATE_STATE_NOT_APPLICABLE,
        GATE_STATE_PASSED,
        GATE_STATE_REGRESSION,
        LIFECYCLE_FIRST_MAIN_BOOTSTRAP,
        LIFECYCLE_INTEGRATION_PROMOTION_TO_MAIN,
        LIFECYCLE_NORMAL_PR_POST_BOOTSTRAP,
        LIFECYCLE_ORDINARY_PR_PRE_BOOTSTRAP,
        TRANSITION_INITIAL_BOOTSTRAP_PENDING,
        BaselineArtifactValidationError,
        MainBaselineNotEstablishedError,
        _verify_safe_downloaded_manifest_path,
        classify_bootstrap_lifecycle,
        discover_and_verify_main_baseline,
        validate_bootstrap_guard,
    )
    from scribeforge.benchmark.v2.ci_baseline import (
        main as ci_baseline_main,
    )

    repo_root = Path(__file__).resolve().parents[1]
    boot_text = (repo_root / ".github" / "workflows" / "benchmark-v2-bootstrap.yml").read_text(
        encoding="utf-8"
    )
    ci_text = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    # Security audit: least-privilege permissions on both workflows (no PyYAML dependency)
    boot_perm_match = re.search(r"permissions:\s*\n((?:\s{6}[a-z-]+:\s*[a-z]+\s*\n)+)", boot_text)
    assert boot_perm_match is not None
    boot_perms = dict(re.findall(r"([a-z-]+):\s*([a-z]+)", boot_perm_match.group(1)))
    assert boot_perms == {"contents": "read"}

    ci_bench_section = ci_text.split("benchmark-v2-ci:", 1)[1]
    ci_perm_match = re.search(
        r"permissions:\s*\n((?:\s{6}[a-z-]+:\s*[a-z]+\s*\n)+)", ci_bench_section
    )
    assert ci_perm_match is not None
    ci_perms = dict(re.findall(r"([a-z-]+):\s*([a-z]+)", ci_perm_match.group(1)))
    assert ci_perms == {"contents": "read", "actions": "read"}

    wf_boot = DEFAULT_BOOTSTRAP_WORKFLOW_NAME
    wf_ci = DEFAULT_WORKFLOW_NAME
    both_wfs = (wf_boot, wf_ci)
    sha_main_1 = "1" * 40
    sha_main_2 = "2" * 40

    base_report = run_level1_ci(
        dataset_manifest=CORE_DATASET,
        repo_root=REPO_ROOT,
        baseline_establishment=True,
    )
    manifest_1 = build_baseline_manifest(
        replace(base_report, provenance=replace(base_report.provenance, git_commit_sha=sha_main_1)),
        branch="main",
    )
    manifest_2 = build_baseline_manifest(
        replace(base_report, provenance=replace(base_report.provenance, git_commit_sha=sha_main_2)),
        branch="main",
    )

    # Scenario 1: Bootstrap workflow not registered on main (ordinary PR vs promotion PR)
    lc_ord = classify_bootstrap_lifecycle(
        event_name="pull_request",
        pr_base_ref="feat/commercial-maturity-v2-desktop-pipeline-export-ux",
        pr_head_ref="feat/benchmark-v2-quality-evaluation-suite",
        bootstrap_workflow_registered=False,
        baseline_established=False,
    )
    assert lc_ord["lifecycle_stage"] == LIFECYCLE_ORDINARY_PR_PRE_BOOTSTRAP
    assert lc_ord["branch_protection_phase"] == BRANCH_PROTECTION_PHASE_1
    assert lc_ord["admin_intervention_required"] is True
    assert lc_ord["can_publish_main_baseline"] is False

    # Scenario 9: Controlled admin promotion PR targeting main before bootstrap
    lc_promo = classify_bootstrap_lifecycle(
        event_name="pull_request",
        pr_base_ref="main",
        pr_head_ref="feat/commercial-maturity-v2-desktop-pipeline-export-ux",
        bootstrap_workflow_registered=False,
        baseline_established=False,
    )
    assert lc_promo["lifecycle_stage"] == LIFECYCLE_INTEGRATION_PROMOTION_TO_MAIN
    assert lc_promo["branch_protection_phase"] == BRANCH_PROTECTION_PHASE_1
    assert lc_promo["admin_intervention_required"] is True
    assert lc_promo["can_publish_main_baseline"] is False

    # Scenario 2: Bootstrap workflow registered on main with 0 successful runs
    def _r_zero_runs(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}, {"name": wf_ci}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return 0, "[]", ""
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_zero:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "s2",
            workflows=both_wfs,
            runner=_r_zero_runs,
        )
    assert exc_zero.value.reason == "bootstrap_workflow_no_successful_runs"
    assert exc_zero.value.transition_state is None

    # Scenario 3: First baseline establishment failed (conclusion=failure filtered out)
    def _r_failed_bootstrap(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 701,
                            "headSha": sha_main_1,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "failure",
                            "createdAt": "2026-12-25T15:00:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/701",
                        }
                    ]
                ),
                "",
            )
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_fail:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "s3",
            workflows=both_wfs,
            runner=_r_failed_bootstrap,
        )
    assert exc_fail.value.reason == "bootstrap_workflow_no_successful_runs"
    assert exc_fail.value.scanned_runs == 0

    # Scenario 4: First baseline establishment succeeded on refs/heads/main
    lc_first_boot = classify_bootstrap_lifecycle(
        event_name="push",
        pr_base_ref="main",
        pr_head_ref="",
        bootstrap_workflow_registered=True,
        baseline_established=False,
    )
    assert lc_first_boot["lifecycle_stage"] == LIFECYCLE_FIRST_MAIN_BOOTSTRAP
    assert lc_first_boot["can_publish_main_baseline"] is True

    def _r_boot_success(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}, {"name": wf_ci}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            wf = cmd[cmd.index("--workflow") + 1]
            if wf == wf_boot:
                return (
                    0,
                    json.dumps(
                        [
                            {
                                "databaseId": 702,
                                "headSha": sha_main_2,
                                "headBranch": "main",
                                "status": "completed",
                                "conclusion": "success",
                                "createdAt": "2026-12-25T15:10:00Z",
                                "workflowName": wf_boot,
                                "url": "https://example/702",
                            }
                        ]
                    ),
                    "",
                )
            return 0, "[]", ""
        if cmd[:2] == ["gh", "api"] and "/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            save_baseline_manifest(manifest_2, out_dir / "benchmark-v2-baseline-manifest.json")
            return 0, "", ""
        raise AssertionError(cmd)

    found_ok = discover_and_verify_main_baseline(
        repo="BrainEno/ScribeForge",
        out_dir=tmp_path / "s4",
        workflows=both_wfs,
        runner=_r_boot_success,
    )
    assert found_ok.run.run_id == 702
    assert found_ok.manifest.git_commit_sha == sha_main_2

    # Scenario 5: Baseline artifact expired (>90 days)
    def _r_expired(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 703,
                            "headSha": sha_main_2,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-09-01T00:00:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/703",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": True}]}
                ),
                "",
            )
        raise AssertionError(cmd)

    with pytest.raises(MainBaselineNotEstablishedError) as exc_exp:
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "s5",
            workflows=both_wfs,
            runner=_r_expired,
        )
    assert exc_exp.value.reason == "baseline_artifacts_expired"
    assert exc_exp.value.skipped_expired == 1

    # Scenario 6: Baseline manifest corrupted (must fail exit 2 without falling back)
    def _r_corrupted(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 704,
                            "headSha": sha_main_2,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T15:20:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/704",
                        },
                        {
                            "databaseId": 702,
                            "headSha": sha_main_1,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T15:00:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/702",
                        },
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            (out_dir / "benchmark-v2-baseline-manifest.json").write_text(
                "{corrupted-json", encoding="utf-8"
            )
            return 0, "", ""
        raise AssertionError(cmd)

    with pytest.raises(BaselineArtifactValidationError):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "s6",
            workflows=both_wfs,
            runner=_r_corrupted,
        )

    # Scenario 7: main HEAD != artifact SHA (provenance mismatch, never falls back)
    def _r_sha_mismatch(cmd: list[str]) -> tuple[int, str, str]:
        if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows"):
            return 0, json.dumps({"workflows": [{"name": wf_boot}]}), ""
        if cmd[:3] == ["gh", "run", "list"]:
            return (
                0,
                json.dumps(
                    [
                        {
                            "databaseId": 705,
                            "headSha": sha_main_2,
                            "headBranch": "main",
                            "status": "completed",
                            "conclusion": "success",
                            "createdAt": "2026-12-25T15:30:00Z",
                            "workflowName": wf_boot,
                            "url": "https://example/705",
                        }
                    ]
                ),
                "",
            )
        if cmd[:2] == ["gh", "api"] and "/artifacts" in cmd[2]:
            return (
                0,
                json.dumps(
                    {"artifacts": [{"name": "benchmark-v2-main-baseline", "expired": False}]}
                ),
                "",
            )
        if cmd[:3] == ["gh", "run", "download"]:
            out_dir = Path(cmd[cmd.index("--dir") + 1])
            # Write manifest claiming sha_main_1 when run headSha is sha_main_2
            save_baseline_manifest(manifest_1, out_dir / "benchmark-v2-baseline-manifest.json")
            return 0, "", ""
        raise AssertionError(cmd)

    with pytest.raises(BaselineArtifactValidationError, match="commit SHA"):
        discover_and_verify_main_baseline(
            repo="BrainEno/ScribeForge",
            out_dir=tmp_path / "s7",
            workflows=both_wfs,
            runner=_r_sha_mismatch,
        )

    # Scenario 8: GitHub Environment not configured -> workflow code guard still blocks non-main
    with pytest.raises(ValueError, match="refs/heads/main"):
        validate_bootstrap_guard(
            github_ref="refs/heads/feat/benchmark-v2-quality-evaluation-suite",
            github_sha=sha_main_2,
            bootstrap_reason="initial-bootstrap",
        )
    assert validate_bootstrap_guard(
        github_ref="refs/heads/main",
        github_sha=sha_main_2.upper(),
        target_commit_sha=sha_main_2,
        bootstrap_reason="initial-bootstrap",
    ) == (sha_main_2, "initial-bootstrap")

    # Scenario 10: Normal PR post-bootstrap restores full 6-state regression gate
    lc_post = classify_bootstrap_lifecycle(
        event_name="pull_request",
        pr_base_ref="main",
        pr_head_ref="feat/some-feature",
        bootstrap_workflow_registered=True,
        baseline_established=True,
    )
    assert lc_post["lifecycle_stage"] == LIFECYCLE_NORMAL_PR_POST_BOOTSTRAP
    assert lc_post["branch_protection_phase"] == BRANCH_PROTECTION_PHASE_2
    assert lc_post["admin_intervention_required"] is False
    assert lc_post["can_publish_main_baseline"] is False
    assert (
        len(
            {
                GATE_STATE_PASSED,
                GATE_STATE_NOT_APPLICABLE,
                GATE_STATE_BASELINE_NOT_ESTABLISHED,
                GATE_STATE_INFRASTRUCTURE_ERROR,
                GATE_STATE_ARTIFACT_VALIDATION_ERROR,
                GATE_STATE_REGRESSION,
            }
        )
        == 6
    )

    # Security boundary: oversized manifest rejected
    big_dir = tmp_path / "big_art"
    big_dir.mkdir()
    big_file = big_dir / "benchmark-v2-baseline-manifest.json"
    big_file.write_bytes(b"x" * 1024)
    with pytest.raises(BaselineArtifactValidationError) as exc_big:
        _verify_safe_downloaded_manifest_path(
            big_dir, "benchmark-v2-baseline-manifest.json", max_bytes=512
        )
    assert exc_big.value.reason == "artifact_too_large"

    # Security boundary: symlink manifest rejected (when OS permits symlink creation)
    sym_dir = tmp_path / "sym_art"
    sym_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    sym_target = sym_dir / "benchmark-v2-baseline-manifest.json"
    try:
        sym_target.symlink_to(outside)
    except OSError:
        # Windows without Developer Mode may disallow symlink creation; test path containment
        pass
    else:
        with pytest.raises(BaselineArtifactValidationError) as exc_sym:
            _verify_safe_downloaded_manifest_path(sym_dir, "benchmark-v2-baseline-manifest.json")
        assert exc_sym.value.reason == "unsafe_artifact_path"

    # CLI gate-status JSON integration check on promotion PR pre-bootstrap
    monkeypatch.setattr(
        "scribeforge.benchmark.v2.ci_baseline._default_command_runner",
        lambda cmd: (
            (0, json.dumps({"workflows": [{"name": wf_ci}]}), "")
            if cmd[:2] == ["gh", "api"] and cmd[2].endswith("/actions/workflows")
            else (0, "[]", "")
        ),
    )
    promo_status = tmp_path / "promo_gate_status.json"
    rc_promo = ci_baseline_main(
        [
            "--repo",
            "BrainEno/ScribeForge",
            "--out-dir",
            str(tmp_path / "promo_dl"),
            "--pr-base-ref",
            "main",
            "--pr-head-ref",
            "feat/commercial-maturity-v2-desktop-pipeline-export-ux",
            "--out-gate-status-json",
            str(promo_status),
        ]
    )
    assert rc_promo == 5
    payload = json.loads(promo_status.read_text(encoding="utf-8"))
    assert payload["gate_state"] == GATE_STATE_BASELINE_NOT_ESTABLISHED
    assert payload["transition_state"] == TRANSITION_INITIAL_BOOTSTRAP_PENDING
    assert payload["lifecycle_stage"] == LIFECYCLE_INTEGRATION_PROMOTION_TO_MAIN
    assert payload["branch_protection_phase"] == BRANCH_PROTECTION_PHASE_1
    assert payload["admin_intervention_required"] is True
    assert payload["can_pass_pr_gate"] is False
    assert payload["can_publish_main_baseline"] is False
