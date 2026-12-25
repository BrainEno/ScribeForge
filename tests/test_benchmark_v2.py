"""Comprehensive tests for ScribeForge Benchmark 2.0 (6 dimensions, 3 tiers, dataset & CLI)."""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from scribeforge.adapters.epub import write_epub
from scribeforge.benchmark.v2 import (
    SCHEMA_VERSION,
    DatasetValidationError,
    OCRSampleEvaluationInput,
    ProofingPairRecord,
    aggregate_repeated_performance,
    append_history_jsonl,
    character_omission_rate,
    compare_reports,
    compute_dataset_sha256,
    evaluate_document_structure,
    evaluate_epub_quality,
    evaluate_ocr_accuracy,
    evaluate_performance_from_telemetry,
    evaluate_proofing_risk,
    init_sample_scaffold,
    load_dataset_manifest,
    load_history_jsonl,
    load_report_json,
    paragraph_completeness_score,
    render_comparison_markdown,
    render_report_markdown,
    run_level1_ci,
    run_level2_hardware,
    run_level3_quality,
    run_stability_recovery_suite,
    save_report_json,
    validate_dataset_files,
)
from scribeforge.cli import main as cli_main
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.paragraphs import LineRole

REPO_ROOT = Path(__file__).resolve().parents[1]
CORE_DATASET = REPO_ROOT / "benchmark" / "v2" / "dataset.json"


def test_dimension_a_ocr_accuracy_separates_processing_vs_text_and_omission() -> None:
    samples = [
        OCRSampleEvaluationInput(
            sample_id="s1",
            reference_text="第一章 导论\n\n这是第一段，包含标点。",
            hypothesis_text="第一章 导论\n\n这是第一段，包含标点。",
            language="zh",
            processed_ok=True,
            structure_accuracy=1.0,
        ),
        OCRSampleEvaluationInput(
            sample_id="s2",
            reference_text="Hello world, this is a test.",
            hypothesis_text="Hello world this is test",  # omits comma, 'a', period
            language="en",
            processed_ok=True,
            structure_accuracy=0.8,
        ),
        OCRSampleEvaluationInput(
            sample_id="s3",
            reference_text="Failed page",
            hypothesis_text=None,
            language="en",
            processed_ok=False,
        ),
    ]
    res = evaluate_ocr_accuracy(samples)
    assert res.sample_count == 3
    assert res.processing_success_rate == pytest.approx(2 / 3, abs=1e-4)
    assert res.cer is not None and res.cer > 0.0
    assert res.text_recognition_accuracy == pytest.approx(1.0 - res.cer, abs=1e-5)
    assert res.document_structure_accuracy == pytest.approx(0.9, abs=1e-4)
    assert res.char_omission_rate is not None and res.char_omission_rate > 0.0
    assert res.punctuation_error_rate is not None and res.punctuation_error_rate > 0.0
    assert res.wer is not None and res.wer > 0.0
    assert character_omission_rate("abcdef", "abef") == pytest.approx(2 / 6, abs=1e-6)
    assert paragraph_completeness_score("Para one.\n\nPara two.", "Para one.") == pytest.approx(0.5)


def test_dimension_b_structure_evaluation() -> None:
    gt = {
        "headings": ["Chapter 1", "Section 1.1"],
        "chapter_hierarchy": [
            {"level": 1, "title": "Chapter 1"},
            {"level": 2, "title": "Section 1.1"},
        ],
        "paragraphs": ["First paragraph text here.", "Second paragraph text here."],
        "headers_footers": ["Running Header 1"],
        "footnotes": ["Footnote 1: see appendix."],
        "tables": ["Table 1: Metrics"],
        "figures": ["Figure 1: Pipeline"],
        "cross_page_paragraphs": ["Continued paragraph across page break."],
        "multicolumn_order": ["Left col 1", "Left col 2", "Right col 1"],
    }
    pred = dict(gt)
    pred["multicolumn_order"] = ["Left col 1", "Right col 1", "Left col 2"]
    metrics = evaluate_document_structure(gt, pred)
    assert metrics.heading_f1 == 1.0
    assert metrics.chapter_hierarchy_accuracy == 1.0
    assert metrics.table_f1 == 1.0
    assert metrics.figure_f1 == 1.0
    assert metrics.cross_page_paragraph_f1 == 1.0
    assert metrics.multicolumn_reading_order_accuracy is not None
    assert metrics.multicolumn_reading_order_accuracy < 1.0
    assert metrics.overall_structure_accuracy is not None


def test_dimension_c_proofing_risk_and_anti_gaming_guard() -> None:
    # Safe run: forbid_machine_accept respected, high-risk caught
    safe_records = [
        ProofingPairRecord("abc", "abc", "automatic", False, False),
        ProofingPairRecord("1984", None, "pending", True, True, is_actual_high_risk_error=True),
    ]
    safe = evaluate_proofing_risk(safe_records, proofing_seconds=12.5)
    assert safe.auto_accept_accuracy == 1.0
    assert safe.false_acceptance_rate == 0.0
    assert safe.high_risk_error_recall == 1.0
    assert safe.forbid_machine_accept_reliability == 1.0
    assert safe.risk_gaming_warning is None

    # Gaming violation: machine auto-accepted a forbid_machine_accept pair wrongly
    gamed_records = [
        ProofingPairRecord("1984", "1985", "automatic", False, True, is_actual_high_risk_error=True)
    ]
    gamed = evaluate_proofing_risk(gamed_records)
    assert gamed.forbid_machine_accept_reliability == 0.0
    assert gamed.false_acceptance_rate == 1.0
    assert gamed.risk_gaming_warning is not None
    assert "CRITICAL" in gamed.risk_gaming_warning


def test_dimension_d_epub_quality_and_repeatability(tmp_path: Path) -> None:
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


def test_dimension_e_telemetry_and_repeated_aggregation(tmp_path: Path) -> None:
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
    assert run1.cold_start_seconds == 12.0
    assert run1.warm_page_p50_seconds == pytest.approx(1.7, abs=1e-4)
    assert run1.peak_ram_gb == 18.4
    assert run1.peak_vram_mib == 6100
    assert run1.peak_gpu_util_pct == 72

    agg = aggregate_repeated_performance([run1, run1])
    assert agg.run_mode == "repeated"
    assert agg.repeat_count == 2


def test_dimension_f_stability_recovery_suite() -> None:
    stab = run_stability_recovery_suite()
    assert stab.total_count == 8
    assert stab.passed_count == 8
    assert stab.pass_rate == 1.0
    assert stab.data_consistency_verified is True
    assert stab.idempotency_verified is True
    assert stab.crash_recovery_verified is True


def test_dataset_v2_rejects_ocr_ground_truth_and_validates_core(tmp_path: Path) -> None:
    manifest = load_dataset_manifest(CORE_DATASET)
    assert len(manifest.samples) >= 3
    problems = validate_dataset_files(manifest, CORE_DATASET.parent)
    assert problems == []
    assert len(compute_dataset_sha256(manifest, CORE_DATASET.parent)) == 64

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


def test_level1_ci_history_comparison_and_cli_end_to_end(tmp_path: Path) -> None:
    report = run_level1_ci(dataset_manifest=CORE_DATASET, repo_root=REPO_ROOT)
    assert report.schema_version == SCHEMA_VERSION
    assert report.level == "level1_ci"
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

    # Simulate a quality-cost trade-off: faster total time but worse CER
    assert report.ocr_accuracy is not None and report.performance is not None
    traded = replace(
        report,
        ocr_accuracy=replace(report.ocr_accuracy, cer=0.05, text_recognition_accuracy=0.95),
        performance=replace(
            report.performance,
            run_mode="repeated",
            repeat_count=3,
            total_elapsed_seconds=max(0.1, report.performance.total_elapsed_seconds - 5.0),
        ),
    )
    base_rep = replace(
        report,
        performance=replace(
            report.performance,
            run_mode="repeated",
            repeat_count=3,
            total_elapsed_seconds=report.performance.total_elapsed_seconds + 10.0,
        ),
    )
    comp = compare_reports(base_rep, traded)
    assert comp.comparable is True
    assert any(e.metric == "cer" for e in comp.regressed)
    assert comp.quality_cost_tradeoffs

    # Comparability lock: mismatched dataset SHA must refuse direct comparison
    mismatch = replace(
        report,
        provenance=replace(report.provenance, dataset_sha256="f" * 64),
    )
    comp_bad = compare_reports(report, mismatch)
    assert comp_bad.comparable is False
    assert comp_bad.incomparability_reasons
    assert "Incomparability Reasons" in render_comparison_markdown(comp_bad)
    assert "# ScribeForge Benchmark 2.0 Report" in render_report_markdown(report)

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
                "--out-json",
                str(r_curr),
                "--out-md",
                str(tmp_path / "l1.md"),
            ]
        )
        == 0
    )
    assert cli_main(["benchmark-v2-compare", str(r_base), str(r_curr), "--json"]) == 0


def test_level2_and_level3_runners(tmp_path: Path) -> None:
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
    assert l2.performance is not None and l2.performance.pages_processed == 2

    l3 = run_level3_quality(dataset_manifest=CORE_DATASET, repo_root=REPO_ROOT)
    assert l3.level == "level3_quality"
    assert l3.ocr_accuracy is not None and l3.ocr_accuracy.sample_count >= 3
