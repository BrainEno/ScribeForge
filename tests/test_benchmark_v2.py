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
    MIN_REPEATS_FOR_PERF_CLAIM,
    SCHEMA_VERSION,
    DatasetValidationError,
    OCRSampleEvaluationInput,
    ProofingPairRecord,
    aggregate_repeated_performance,
    append_history_jsonl,
    character_omission_rate,
    compare_reports,
    compute_dataset_fingerprint,
    compute_dataset_sha256,
    evaluate_document_structure,
    evaluate_epub_quality,
    evaluate_ocr_accuracy,
    evaluate_performance_from_telemetry,
    evaluate_proofing_risk,
    init_sample_scaffold,
    inspect_live_scribeforge_processes,
    load_dataset_manifest,
    load_history_jsonl,
    load_report_json,
    migrate_report_dict,
    paragraph_completeness_score,
    render_comparison_markdown,
    render_report_markdown,
    run_level1_ci,
    run_level2_hardware,
    run_level3_quality,
    run_stability_recovery_suite,
    save_report_json,
    validate_dataset_files,
    validate_sample_fixture_authenticity,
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
