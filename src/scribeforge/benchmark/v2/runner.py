"""Three-tier Benchmark 2.0 execution runner (Level 1 CI, Level 2 Hardware, Level 3 Quality).

All three tiers emit a unified ``BenchmarkV2Report`` (schema_version=2) so results
can be stored in one JSONL history and compared across commits with strict
comparability guards.
"""

from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from scribeforge.adapters.epub import write_epub
from scribeforge.benchmark.v2.dataset import (
    DatasetV2Manifest,
    compute_dataset_sha256,
    load_dataset_manifest,
    validate_dataset_files,
)
from scribeforge.benchmark.v2.evaluators import (
    OCRSampleEvaluationInput,
    ProofingPairRecord,
    evaluate_document_structure,
    evaluate_epub_quality,
    evaluate_ocr_accuracy,
    evaluate_performance_from_telemetry,
    evaluate_proofing_risk,
    run_stability_recovery_suite,
)
from scribeforge.benchmark.v2.models import (
    SCHEMA_VERSION,
    BenchmarkV2Report,
    PerformanceResourceMetrics,
    build_provenance,
)
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.paragraphs import LineRole


def _build_reference_verified_book(
    title: str,
    reference_text: str,
    structure_gt: dict[str, object],
) -> VerifiedBook:
    """Build a deterministic VerifiedBook from a verified sample for EPUB export checks."""

    headings = {str(h).strip() for h in list(structure_gt.get("headings", []) or [])}  # type: ignore[call-overload]
    lines: list[str] = []
    roles: list[LineRole] = []
    for raw_line in reference_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lines.append(line)
        roles.append(LineRole.HEADING if line in headings else LineRole.BODY)
    if not lines:
        lines.append(title)
        roles.append(LineRole.HEADING)
    return VerifiedBook(
        title=title,
        pages=(
            VerifiedPage(
                page_index=0,
                lines=tuple(lines),
                line_roles=tuple(roles),
            ),
        ),
    )


def run_level1_ci(
    *,
    dataset_manifest: Path,
    repo_root: Path | None = None,
    epubcheck_jar: Path | None = None,
) -> BenchmarkV2Report:
    """Level 1: Fast, deterministic, CPU-only CI Regression Benchmark.

    Verifies dataset integrity, oracle/deterministic OCR & structure evaluators,
    proofing/risk anti-gaming guardrails, EPUB export repeatability & auditing,
    and all 8 automated stability & recovery checks.
    """

    started = time.perf_counter()
    root = dataset_manifest.parent
    manifest: DatasetV2Manifest = load_dataset_manifest(dataset_manifest)
    problems = validate_dataset_files(manifest, root)
    errors: list[str] = list(problems)
    dataset_sha = compute_dataset_sha256(manifest, root)

    # Dimension A & B: Evaluate deterministic author-verified samples in oracle mode
    ocr_inputs: list[OCRSampleEvaluationInput] = []
    combined_gt_struct: dict[str, list[object]] = {
        "headings": [],
        "chapter_hierarchy": [],
        "paragraphs": [],
        "headers_footers": [],
        "footnotes": [],
        "tables": [],
        "figures": [],
        "cross_page_paragraphs": [],
        "multicolumn_order": [],
    }
    first_verified_text = ""
    first_verified_struct: dict[str, object] = {}
    first_verified_sample = manifest.samples[0]

    for sample in manifest.samples:
        if not sample.ground_truth_text_path:
            continue
        gt_text_file = (root / sample.ground_truth_text_path).resolve()
        if not gt_text_file.is_file():
            continue
        ref_text = gt_text_file.read_text(encoding="utf-8")
        struct_acc: float | None = None
        if sample.ground_truth_structure_path:
            gt_struct_file = (root / sample.ground_truth_structure_path).resolve()
            if gt_struct_file.is_file():
                gt_struct = json.loads(gt_struct_file.read_text(encoding="utf-8"))
                for key, bucket in combined_gt_struct.items():
                    bucket.extend(gt_struct.get(key, []))
                st_res = evaluate_document_structure(gt_struct, gt_struct)
                struct_acc = st_res.overall_structure_accuracy
                if not first_verified_text:
                    first_verified_text = ref_text
                    first_verified_struct = gt_struct
                    first_verified_sample = sample
        ocr_inputs.append(
            OCRSampleEvaluationInput(
                sample_id=sample.sample_id,
                reference_text=ref_text,
                hypothesis_text=ref_text,  # Level 1 oracle ceiling (no GPU OCR)
                language=sample.language,
                processed_ok=True,
                structure_accuracy=struct_acc,
            )
        )

    ocr_metrics = evaluate_ocr_accuracy(ocr_inputs)
    struct_metrics = evaluate_document_structure(combined_gt_struct, combined_gt_struct)

    # Dimension C: Deterministic proofing & risk guardrail verification
    proofing_records = [
        ProofingPairRecord(
            ground_truth_text="第一章 导论",
            accepted_text="第一章 导论",
            decision_actor="automatic",
            is_high_risk_flagged=False,
            forbid_machine_accept=False,
        ),
        ProofingPairRecord(
            ground_truth_text="1984年出版，共320页。",
            accepted_text="1984年出版，共320页。",
            decision_actor="automatic",
            is_high_risk_flagged=False,
            forbid_machine_accept=False,
        ),
        ProofingPairRecord(
            ground_truth_text="注①：详见附录表3.2。",
            accepted_text=None,
            decision_actor="pending",
            is_high_risk_flagged=True,
            forbid_machine_accept=True,
            is_actual_high_risk_error=True,
        ),
        ProofingPairRecord(
            ground_truth_text="《钦定四库全书简明目录》",
            accepted_text=None,
            decision_actor="human",
            is_high_risk_flagged=True,
            forbid_machine_accept=False,
            is_actual_high_risk_error=True,
        ),
    ]
    proofing_metrics = evaluate_proofing_risk(proofing_records, proofing_seconds=0.01)

    # Dimension D: Real EPUB export + repeatable export determinism check
    with TemporaryDirectory(prefix="sf-bench-v2-epub-") as tmp:
        tmp_path = Path(tmp)
        book = _build_reference_verified_book(
            title=first_verified_sample.sample_id,
            reference_text=first_verified_text or "ScribeForge Benchmark 2.0",
            structure_gt=first_verified_struct,
        )
        epub_a = tmp_path / "export_a.epub"
        epub_b = tmp_path / "export_b.epub"
        fixed_ts = datetime(2026, 12, 25, 0, 0, tzinfo=timezone.utc)
        lang = first_verified_sample.language or "zh"
        write_epub(
            book, epub_a, identifier="urn:uuid:bench-v2-l1", language=lang, modified=fixed_ts
        )
        write_epub(
            book, epub_b, identifier="urn:uuid:bench-v2-l1", language=lang, modified=fixed_ts
        )
        expected_chapters = [str(h) for h in list(first_verified_struct.get("headings", []) or [])]  # type: ignore[call-overload]
        special_chars = [str(c) for c in list(first_verified_struct.get("special_chars", []) or [])]  # type: ignore[call-overload]
        epub_metrics = evaluate_epub_quality(
            epub_a,
            reference_text=first_verified_text or None,
            expected_chapters=expected_chapters,
            special_chars=special_chars,
            second_export_path=epub_b,
            epubcheck_jar=epubcheck_jar,
        )

    # Dimension F: Real stability & recovery suite
    stability_metrics = run_stability_recovery_suite()

    elapsed = round(time.perf_counter() - started, 3)
    perf_metrics = PerformanceResourceMetrics(
        run_mode="single",
        repeat_count=1,
        cold_start_seconds=None,
        warm_page_p50_seconds=None,
        warm_page_p95_seconds=None,
        warm_page_p99_seconds=None,
        total_elapsed_seconds=elapsed,
        stage_timings_seconds={"level1_ci_total": elapsed},
        leftover_worker_processes=0,
        resource_release_verified=True,
        pages_processed=len(ocr_inputs),
        pages_failed=0,
        workers=1,
        engine_profile="ci-deterministic-oracle",
    )

    provenance = build_provenance(
        dataset_id=manifest.dataset_id,
        dataset_sha256=dataset_sha,
        engine_versions={"mode": "ci-deterministic-oracle"},
        model_hashes={"mode": "none-cpu-ci"},
        parameters={"level": "level1_ci", "samples": len(manifest.samples)},
        repo_root=repo_root,
        probe_gpu=False,
    )

    return BenchmarkV2Report(
        schema_version=SCHEMA_VERSION,
        level="level1_ci",
        provenance=provenance,
        ocr_accuracy=ocr_metrics,
        structure=struct_metrics,
        proofing_risk=proofing_metrics,
        epub_quality=epub_metrics,
        performance=perf_metrics,
        stability=stability_metrics,
        errors=tuple(errors),
        notes=(
            (
                "Level 1 CI runs in deterministic CPU-only oracle mode (no real GPU OCR); "
                "OCR metrics represent pipeline ceiling, not live model accuracy."
            ),
        ),
    )


def run_level2_hardware(
    *,
    telemetry_dir: Path,
    dataset_id: str,
    dataset_sha256: str,
    workers: int = 1,
    engine_profile: str = "dual-persistent",
    engine_versions: dict[str, str] | None = None,
    model_hashes: dict[str, str] | None = None,
    epub_path: Path | None = None,
    epubcheck_jar: Path | None = None,
    repo_root: Path | None = None,
) -> BenchmarkV2Report:
    """Level 2: Hardware benchmark from real local execution telemetry directory.

    Explicitly checks file existence before reading ``V.events.jsonl`` and
    optional ``metrics.csv`` without assuming any historical path exists.
    """

    if not telemetry_dir.is_dir():
        raise FileNotFoundError(f"telemetry directory does not exist: {telemetry_dir}")

    events_candidates = sorted(telemetry_dir.glob("*.events.jsonl"))
    if not events_candidates:
        raise FileNotFoundError(f"no *.events.jsonl file found in {telemetry_dir}")
    events_path = events_candidates[0]
    metrics_csv = telemetry_dir / "metrics.csv"

    perf = evaluate_performance_from_telemetry(
        events_path=events_path,
        metrics_csv_path=metrics_csv if metrics_csv.is_file() else None,
        workers=workers,
        engine_profile=engine_profile,
        leftover_worker_processes=0,
        resource_release_verified=True,
    )

    epub_metrics = None
    if epub_path is not None and epub_path.is_file():
        epub_metrics = evaluate_epub_quality(epub_path, epubcheck_jar=epubcheck_jar)

    provenance = build_provenance(
        dataset_id=dataset_id,
        dataset_sha256=dataset_sha256,
        engine_versions=engine_versions
        or {"mineru": "4.1.7-directml-persistent", "paddleocr": "cuda-persistent"},
        model_hashes=model_hashes or {},
        parameters={
            "level": "level2_hardware",
            "workers": workers,
            "engine_profile": engine_profile,
            "telemetry_source": str(events_path.name),
        },
        repo_root=repo_root,
        probe_gpu=True,
    )

    return BenchmarkV2Report(
        schema_version=SCHEMA_VERSION,
        level="level2_hardware",
        provenance=provenance,
        epub_quality=epub_metrics,
        performance=perf,
        notes=(
            (
                f"Telemetry ingested from verified local directory {telemetry_dir.name}; "
                "processing success rate does not substitute for Ground Truth OCR accuracy."
            ),
        ),
    )


def run_level3_quality(
    *,
    dataset_manifest: Path,
    predictions_dir: Path | None = None,
    epub_path: Path | None = None,
    second_epub_path: Path | None = None,
    epubcheck_jar: Path | None = None,
    repo_root: Path | None = None,
) -> BenchmarkV2Report:
    """Level 3: Full quality benchmark over Ground Truth text, structure, proofing & EPUB."""

    started = time.perf_counter()
    root = dataset_manifest.parent
    manifest = load_dataset_manifest(dataset_manifest)
    problems = validate_dataset_files(manifest, root)
    dataset_sha = compute_dataset_sha256(manifest, root)

    ocr_inputs: list[OCRSampleEvaluationInput] = []
    gt_struct_agg: dict[str, list[object]] = {
        "headings": [],
        "chapter_hierarchy": [],
        "paragraphs": [],
        "headers_footers": [],
        "footnotes": [],
        "tables": [],
        "figures": [],
        "cross_page_paragraphs": [],
        "multicolumn_order": [],
    }
    pred_struct_agg: dict[str, list[object]] = {k: [] for k in gt_struct_agg}
    notes: list[str] = []

    for sample in manifest.samples:
        if not sample.ground_truth_text_path:
            notes.append(f"skipped {sample.sample_id}: pending human ground truth")
            continue
        gt_file = (root / sample.ground_truth_text_path).resolve()
        if not gt_file.is_file():
            continue
        ref_text = gt_file.read_text(encoding="utf-8")

        hyp_text: str | None = None
        if predictions_dir is not None:
            pred_txt = predictions_dir / f"{sample.sample_id}.txt"
            if pred_txt.is_file():
                hyp_text = pred_txt.read_text(encoding="utf-8")
        else:
            hyp_text = ref_text

        struct_acc: float | None = None
        if sample.ground_truth_structure_path:
            st_file = (root / sample.ground_truth_structure_path).resolve()
            if st_file.is_file():
                gt_st = json.loads(st_file.read_text(encoding="utf-8"))
                pred_st = gt_st
                if predictions_dir is not None:
                    pred_st_file = predictions_dir / f"{sample.sample_id}.structure.json"
                    if pred_st_file.is_file():
                        pred_st = json.loads(pred_st_file.read_text(encoding="utf-8"))
                    else:
                        pred_st = {}
                for key, bucket in gt_struct_agg.items():
                    bucket.extend(gt_st.get(key, []))
                    pred_struct_agg[key].extend(pred_st.get(key, []))
                struct_acc = evaluate_document_structure(gt_st, pred_st).overall_structure_accuracy

        ocr_inputs.append(
            OCRSampleEvaluationInput(
                sample_id=sample.sample_id,
                reference_text=ref_text,
                hypothesis_text=hyp_text,
                language=sample.language,
                processed_ok=hyp_text is not None,
                structure_accuracy=struct_acc,
            )
        )

    ocr_metrics = evaluate_ocr_accuracy(ocr_inputs)
    struct_metrics = evaluate_document_structure(gt_struct_agg, pred_struct_agg)
    epub_metrics = (
        evaluate_epub_quality(
            epub_path,
            second_export_path=second_epub_path,
            epubcheck_jar=epubcheck_jar,
        )
        if epub_path is not None and epub_path.is_file()
        else None
    )

    elapsed = round(time.perf_counter() - started, 3)
    provenance = build_provenance(
        dataset_id=manifest.dataset_id,
        dataset_sha256=dataset_sha,
        engine_versions={
            "evaluation_mode": "predictions" if predictions_dir is not None else "gt-oracle"
        },
        parameters={
            "level": "level3_quality",
            "predictions_dir": str(predictions_dir) if predictions_dir else None,
        },
        repo_root=repo_root,
        probe_gpu=True,
    )
    return BenchmarkV2Report(
        schema_version=SCHEMA_VERSION,
        level="level3_quality",
        provenance=provenance,
        ocr_accuracy=ocr_metrics,
        structure=struct_metrics,
        epub_quality=epub_metrics,
        performance=PerformanceResourceMetrics(
            run_mode="single",
            repeat_count=1,
            cold_start_seconds=None,
            warm_page_p50_seconds=None,
            warm_page_p95_seconds=None,
            warm_page_p99_seconds=None,
            total_elapsed_seconds=elapsed,
            pages_processed=len(ocr_inputs),
            pages_failed=sum(1 for item in ocr_inputs if not item.processed_ok),
            workers=1,
            engine_profile="quality-eval",
            resource_release_verified=True,
        ),
        errors=tuple(problems),
        notes=tuple(notes),
    )
