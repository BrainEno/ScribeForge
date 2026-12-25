"""Three-tier Benchmark 2.0 execution runner (Level 1 CI, Level 2 Hardware, Level 3 Quality).

All three tiers emit a unified ``BenchmarkV2Report`` (schema_version=3) with strict
separation between:
- ``oracle_self_check`` (evaluator self-testing, NEVER real model accuracy)
- ``simulated_predictions`` (synthetic perturbation testing, NEVER real model accuracy)
- ``real_predictions`` (actual OCR model outputs scored against Ground Truth)
- ``hardware_telemetry`` (local GPU/RAM/VRAM execution telemetry)
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from scribeforge.adapters.epub import write_epub
from scribeforge.benchmark.v2.dataset import (
    DatasetV2Manifest,
    compute_dataset_fingerprint,
    load_dataset_manifest,
    validate_dataset_files,
)
from scribeforge.benchmark.v2.evaluators import (
    OCRSampleEvaluationInput,
    ProofingPairRecord,
    capture_resource_snapshot,
    evaluate_document_structure,
    evaluate_epub_quality,
    evaluate_ocr_accuracy,
    evaluate_performance_from_telemetry,
    evaluate_proofing_risk,
    evaluate_resource_release,
    load_proofing_evaluation_records,
    run_stability_recovery_suite,
)
from scribeforge.benchmark.v2.models import (
    SCHEMA_VERSION,
    BenchmarkV2Report,
    DimensionStatus,
    EvaluationMode,
    PerformanceResourceMetrics,
    ProofingRiskMetrics,
    ReportStatus,
    ResourceReleaseEvidence,
    ResourceReleaseStatus,
    ResourceSnapshot,
    StructureMetrics,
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
    baseline_establishment: bool = False,
) -> BenchmarkV2Report:
    """Level 1: Fast, deterministic, CPU-only CI Regression Benchmark.

    Runs in explicit ``oracle_self_check`` mode (``is_real_model_accuracy=False``):
    verifies dataset & PDF fixture authenticity, evaluator correctness, proofing/risk
    anti-gaming guardrails, EPUB export repeatability & auditing (plus EPUBCheck when
    provided), all 8 automated stability & recovery checks, and live OS process cleanup.
    """

    started = time.perf_counter()
    root = dataset_manifest.parent
    manifest: DatasetV2Manifest = load_dataset_manifest(dataset_manifest)
    problems = validate_dataset_files(manifest, root, check_fixtures=True)
    errors: list[str] = list(problems)
    dataset_sha = compute_dataset_fingerprint(manifest, root)

    # Dimension A & B: Evaluator self-check over verified samples (explicitly oracle_self_check)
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
                hypothesis_text=ref_text,
                language=sample.language,
                processed_ok=True,
                structure_accuracy=struct_acc,
                prediction_source="oracle_reference",
                status="evaluated",
            )
        )

    ocr_metrics = evaluate_ocr_accuracy(ocr_inputs, prediction_mode="oracle_self_check")
    struct_metrics = replace(
        evaluate_document_structure(combined_gt_struct, combined_gt_struct),
        status="not_measured",
        evaluated_sample_count=len(ocr_inputs),
    )

    # Dimension C: Deterministic proofing & risk guardrail verification (explicit synthetic self-check)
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
    proofing_metrics = evaluate_proofing_risk(
        proofing_records,
        proofing_seconds=0.01,
        data_source="synthetic_self_check",
    )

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
        if epubcheck_jar is not None and epub_metrics.epubcheck_status != "passed":
            errors.append(
                f"EPUBCheck failed (status={epub_metrics.epubcheck_status}, "
                f"errors={epub_metrics.epubcheck_errors})"
            )

    # Dimension F: Real stability & recovery suite wrapped in paired before/after resource probes
    before_snap = capture_resource_snapshot(phase="before", probe_gpu=False)
    stability_metrics = run_stability_recovery_suite()
    after_snap = capture_resource_snapshot(phase="after", probe_gpu=False)
    if stability_metrics.pass_rate < 1.0:
        failed_names = [
            name
            for name, info in stability_metrics.checks.items()
            if info.get("status") != "passed"
        ]
        errors.append(f"stability checks failed: {', '.join(failed_names)}")

    rel_evidence = evaluate_resource_release(before_snap, after_snap)
    rel_status: ResourceReleaseStatus = rel_evidence.resource_release_status
    leftover = after_snap.leftover_worker_processes
    if rel_status == "failed":
        errors.append(f"leftover OCR worker processes detected after Level 1 CI: {leftover}")

    elapsed = round(time.perf_counter() - started, 3)
    perf_metrics = PerformanceResourceMetrics(
        run_mode="single",
        repeat_count=1,
        effective_runs=1,
        cold_start_seconds=None,
        warm_page_p50_seconds=None,
        warm_page_p95_seconds=None,
        warm_page_p99_seconds=None,
        total_elapsed_seconds=elapsed,
        stage_timings_seconds={"level1_ci_total": elapsed},
        leftover_worker_processes=leftover,
        resource_release_status=rel_status,
        vram_release_status=rel_evidence.vram_release_status,
        resource_release_verified=(rel_status == "verified"),
        process_audit=rel_evidence.to_dict(),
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
        parameters={
            "level": "level1_ci",
            "evaluation_mode": "oracle_self_check",
            "samples": len(manifest.samples),
            "baseline_establishment": baseline_establishment,
        },
        repo_root=repo_root,
        probe_gpu=False,
    )

    notes = [
        (
            "Level 1 CI runs in explicit oracle_self_check mode (is_real_model_accuracy=False); "
            "OCR/structure/proofing metrics validate evaluator logic, NOT live OCR or user proofing."
        )
    ]
    if baseline_establishment:
        notes.append(
            "Baseline establishment run: no prior main-branch Benchmark 2.0 baseline was compared."
        )

    dim_statuses: dict[str, DimensionStatus] = {
        "ocr_accuracy": "not_measured",
        "structure": "not_measured",
        "proofing_risk": "not_measured",
        "epub_quality": (
            "failed"
            if (epubcheck_jar is not None and epub_metrics.epubcheck_status != "passed")
            else "measured"
        ),
        "performance": "not_measured",
        "stability": "measured" if stability_metrics.pass_rate >= 1.0 else "failed",
    }
    dim_sources = {
        "ocr_accuracy": "oracle_self_check",
        "structure": "oracle_self_check",
        "proofing_risk": "synthetic_self_check",
        "epub_quality": "real_epub_export_and_audit",
        "performance": "ci_self_check_timing_only",
        "stability": "fault_injection_recovery_suite",
    }
    report_status: ReportStatus = (
        "failed" if (errors or any(s == "failed" for s in dim_statuses.values())) else "passed"
    )

    return BenchmarkV2Report(
        schema_version=SCHEMA_VERSION,
        level="level1_ci",
        provenance=provenance,
        evaluation_mode="oracle_self_check",
        is_real_model_accuracy=False,
        baseline_establishment=baseline_establishment,
        report_status=report_status,
        dimension_statuses=dim_statuses,
        dimension_sources=dim_sources,
        ocr_accuracy=ocr_metrics,
        structure=struct_metrics,
        proofing_risk=proofing_metrics,
        epub_quality=epub_metrics,
        performance=perf_metrics,
        stability=stability_metrics,
        errors=tuple(errors),
        notes=tuple(notes),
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
    probe_live_resources: bool = False,
    baseline_vram_mib: int | None = None,
    before_snapshot: ResourceSnapshot | None = None,
    tracked_worker_pids: Sequence[int] = (),
) -> BenchmarkV2Report:
    """Level 2: Hardware benchmark from real local execution telemetry directory.

    When ingesting historical telemetry (``probe_live_resources=False``), process cleanup
    and VRAM release MUST be reported as ``not_measured`` unless verified paired before/after
    probe evidence is explicitly present. Never hardcodes ``leftover_worker_processes=0``.
    """

    if not telemetry_dir.is_dir():
        raise FileNotFoundError(f"telemetry directory does not exist: {telemetry_dir}")

    events_candidates = sorted(telemetry_dir.glob("*.events.jsonl"))
    if not events_candidates:
        raise FileNotFoundError(f"no *.events.jsonl file found in {telemetry_dir}")
    events_path = events_candidates[0]
    metrics_csv = telemetry_dir / "metrics.csv"

    leftover: int | None = None
    rel_status: ResourceReleaseStatus = "not_measured"
    vram_status: ResourceReleaseStatus = "not_measured"
    process_audit: dict[str, Any] = {
        "measurement_source": "historical_telemetry_import_no_live_probe",
        "resource_release_status": "not_measured",
        "vram_release_status": "not_measured",
    }
    if probe_live_resources:
        after_snap = capture_resource_snapshot(
            phase="after",
            tracked_worker_pids=tracked_worker_pids,
            probe_gpu=True,
        )
        # Paired before+after snapshots are required to mark VRAM/resource release verified
        rel_evidence = evaluate_resource_release(
            before_snapshot,
            after_snap,
            tracked_worker_pids=tracked_worker_pids,
        )
        leftover = after_snap.leftover_worker_processes
        rel_status = rel_evidence.resource_release_status
        vram_status = rel_evidence.vram_release_status
        process_audit = rel_evidence.to_dict()
        if baseline_vram_mib is not None:
            process_audit["external_baseline_vram_mib"] = baseline_vram_mib

    perf = evaluate_performance_from_telemetry(
        events_path=events_path,
        metrics_csv_path=metrics_csv if metrics_csv.is_file() else None,
        workers=workers,
        engine_profile=engine_profile,
        leftover_worker_processes=leftover,
        resource_release_status=rel_status,
        vram_release_status=vram_status,
        process_audit=process_audit,
    )

    epub_metrics = None
    errors: list[str] = []
    if epub_path is not None and epub_path.is_file():
        epub_metrics = evaluate_epub_quality(epub_path, epubcheck_jar=epubcheck_jar)
        if epubcheck_jar is not None and epub_metrics.epubcheck_status != "passed":
            errors.append(
                f"EPUBCheck failed (status={epub_metrics.epubcheck_status}, "
                f"errors={epub_metrics.epubcheck_errors})"
            )

    provenance = build_provenance(
        dataset_id=dataset_id,
        dataset_sha256=dataset_sha256,
        engine_versions=engine_versions
        or {"mineru": "4.1.7-directml-persistent", "paddleocr": "cuda-persistent"},
        model_hashes=model_hashes or {},
        parameters={
            "level": "level2_hardware",
            "evaluation_mode": "hardware_telemetry",
            "workers": workers,
            "engine_profile": engine_profile,
            "telemetry_source": str(events_path.name),
            "probe_live_resources": probe_live_resources,
        },
        repo_root=repo_root,
        probe_gpu=True,
    )

    notes = [
        (
            f"Telemetry ingested from verified local directory {telemetry_dir.name}; "
            "processing success rate does not substitute for Ground Truth OCR accuracy."
        )
    ]
    if not probe_live_resources:
        notes.append(
            "Historical telemetry import: live process cleanup and VRAM release are marked "
            "not_measured because no live paired pre/post probe was executed for this historical run."
        )
    elif before_snapshot is None:
        notes.append(
            "Single post-run probe without paired pre-run snapshot: resource/VRAM release "
            "remains not_measured because a single reading cannot prove release."
        )

    dim_statuses: dict[str, DimensionStatus] = {
        "ocr_accuracy": "not_measured",
        "structure": "not_measured",
        "proofing_risk": "not_measured",
        "epub_quality": (
            "not_measured"
            if epub_metrics is None
            else (
                "failed"
                if (epubcheck_jar is not None and epub_metrics.epubcheck_status != "passed")
                else "measured"
            )
        ),
        "performance": "failed"
        if (rel_status == "failed" or vram_status == "failed")
        else "measured",
        "stability": "not_measured",
    }
    dim_sources = {
        "ocr_accuracy": "not_evaluated_in_level2",
        "structure": "not_evaluated_in_level2",
        "proofing_risk": "not_evaluated_in_level2",
        "epub_quality": "real_epub_audit" if epub_metrics is not None else "missing",
        "performance": "hardware_telemetry",
        "stability": "not_evaluated_in_level2",
    }
    if rel_status == "failed" or vram_status == "failed":
        errors.append(
            f"resource release verification failed (process={rel_status}, vram={vram_status})"
        )
    report_status: ReportStatus = (
        "failed" if (errors or any(s == "failed" for s in dim_statuses.values())) else "passed"
    )

    return BenchmarkV2Report(
        schema_version=SCHEMA_VERSION,
        level="level2_hardware",
        provenance=provenance,
        evaluation_mode="hardware_telemetry",
        is_real_model_accuracy=False,
        report_status=report_status,
        dimension_statuses=dim_statuses,
        dimension_sources=dim_sources,
        epub_quality=epub_metrics,
        performance=perf,
        errors=tuple(errors),
        notes=tuple(notes),
    )


_STRUCTURE_LIST_FIELDS: tuple[str, ...] = (
    "headings",
    "paragraphs",
    "headers_footers",
    "footnotes",
    "tables",
    "figures",
    "cross_page_paragraphs",
    "multicolumn_order",
)


def _validate_structure_prediction_payload(payload: Any) -> str | None:
    """Validate structure prediction JSON object; return error description or None."""

    if not isinstance(payload, dict):
        return f"expected JSON object, got {type(payload).__name__}"
    for key in _STRUCTURE_LIST_FIELDS:
        if key in payload and not isinstance(payload[key], list):
            return f"field {key!r} must be a list, got {type(payload[key]).__name__}"
    if "chapter_hierarchy" in payload:
        ch = payload["chapter_hierarchy"]
        if not isinstance(ch, list) or any(not isinstance(item, dict) for item in ch):
            return "field 'chapter_hierarchy' must be a list of objects"
    return None


def _is_empty_structure_payload(payload: dict[str, Any]) -> bool:
    for key in (*_STRUCTURE_LIST_FIELDS, "chapter_hierarchy"):
        val = payload.get(key)
        if isinstance(val, list) and len(val) > 0:
            return False
    return True


def run_level3_quality(
    *,
    dataset_manifest: Path,
    predictions_dir: Path | None = None,
    evaluation_mode: EvaluationMode = "real_predictions",
    proofing_records_path: Path | None = None,
    epub_path: Path | None = None,
    second_epub_path: Path | None = None,
    epubcheck_jar: Path | None = None,
    engine_versions: dict[str, str] | None = None,
    model_hashes: dict[str, str] | None = None,
    repo_root: Path | None = None,
    probe_live_resources: bool = False,
    baseline_vram_mib: int | None = None,
    before_snapshot: ResourceSnapshot | None = None,
    tracked_worker_pids: Sequence[int] = (),
) -> BenchmarkV2Report:
    """Level 3: Fail-closed Ground Truth quality benchmark over OCR, structure, proofing & EPUB.

    Enforces strict fail-closed and anti-self-scoring rules:
    - Default ``evaluation_mode='real_predictions'`` REQUIRES ``predictions_dir``; passing
      ``predictions_dir=None`` raises ``ValueError`` instead of silently self-scoring GT.
    - ``evaluation_mode='oracle_self_check'`` must be requested explicitly and always emits
      ``is_real_model_accuracy=False`` with ``ocr_accuracy``/``structure`` marked ``not_measured``.
    - Missing text or structure predictions preserve partial evaluation metrics for valid samples
      while marking the affected dimension and overall ``report_status`` as ``incomplete``.
    - Empty prediction files are explicitly distinguished (``empty_prediction`` / ``empty_structure``)
      from missing files (``missing_text`` / ``missing_structure``) and valid predictions.
    - Malformed JSON or unparseable structure predictions mark the report ``failed`` without
      silently downgrading to empty dicts or zero scores.
    """

    if evaluation_mode in {"real_predictions", "simulated_predictions"}:
        if predictions_dir is None:
            raise ValueError(
                "Level 3 quality evaluation requires predictions_dir when evaluation_mode="
                f"{evaluation_mode!r}; refusing to self-score Ground Truth. Use "
                "evaluation_mode='oracle_self_check' explicitly for evaluator self-testing."
            )
        if not predictions_dir.is_dir():
            raise FileNotFoundError(f"predictions_dir does not exist: {predictions_dir}")
    elif evaluation_mode != "oracle_self_check":
        raise ValueError(f"unsupported evaluation_mode for level3_quality: {evaluation_mode!r}")

    started = time.perf_counter()
    pre_snap: ResourceSnapshot | None = before_snapshot
    if probe_live_resources and pre_snap is None:
        pre_snap = capture_resource_snapshot(
            phase="before",
            tracked_worker_pids=tracked_worker_pids,
            probe_gpu=True,
        )

    root = dataset_manifest.parent
    manifest = load_dataset_manifest(dataset_manifest)
    problems = validate_dataset_files(manifest, root, check_fixtures=True)
    errors: list[str] = list(problems)
    dataset_sha = compute_dataset_fingerprint(manifest, root)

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
    missing_text_samples: list[str] = []
    empty_text_samples: list[str] = []
    missing_struct_samples: list[str] = []
    empty_struct_samples: list[str] = []
    invalid_struct_samples: list[str] = []
    struct_per_sample: list[dict[str, Any]] = []
    struct_gt_sample_count = 0
    struct_evaluated_count = 0

    for sample in manifest.samples:
        if not sample.ground_truth_text_path:
            notes.append(f"skipped {sample.sample_id}: pending human ground truth")
            continue
        gt_file = (root / sample.ground_truth_text_path).resolve()
        if not gt_file.is_file():
            errors.append(f"missing ground truth file for {sample.sample_id}: {gt_file}")
            continue
        ref_text = gt_file.read_text(encoding="utf-8")

        hyp_text: str | None = None
        pred_source = "missing_text"
        status = "missing_text"
        if evaluation_mode == "oracle_self_check":
            hyp_text = ref_text
            pred_source = "oracle_reference"
            status = "evaluated"
        else:
            assert predictions_dir is not None
            pred_txt = predictions_dir / f"{sample.sample_id}.txt"
            if pred_txt.is_file():
                try:
                    raw_hyp = pred_txt.read_text(encoding="utf-8")
                except UnicodeDecodeError as exc:
                    status = "invalid_encoding"
                    pred_source = str(pred_txt)
                    errors.append(
                        f"invalid UTF-8 text prediction for {sample.sample_id} ({pred_txt.name}): {exc}"
                    )
                else:
                    hyp_text = raw_hyp
                    pred_source = str(pred_txt)
                    if not raw_hyp.strip():
                        status = "empty_prediction"
                        empty_text_samples.append(sample.sample_id)
                    else:
                        status = "evaluated"
            else:
                missing_text_samples.append(sample.sample_id)
                pred_source = f"missing:{pred_txt.name}"
                status = "missing_text"

        struct_acc: float | None = None
        if sample.ground_truth_structure_path:
            st_file = (root / sample.ground_truth_structure_path).resolve()
            if st_file.is_file():
                struct_gt_sample_count += 1
                gt_st = json.loads(st_file.read_text(encoding="utf-8"))
                gt_has_items = not _is_empty_structure_payload(gt_st)
                if evaluation_mode == "oracle_self_check":
                    pred_st: dict[str, Any] = gt_st
                    struct_evaluated_count += 1
                    for key, bucket in gt_struct_agg.items():
                        bucket.extend(gt_st.get(key, []))
                        pred_struct_agg[key].extend(pred_st.get(key, []))
                    st_eval = evaluate_document_structure(gt_st, pred_st)
                    struct_acc = st_eval.overall_structure_accuracy
                    struct_per_sample.append(
                        {
                            "sample_id": sample.sample_id,
                            "status": "oracle_self_check",
                            "overall_structure_accuracy": struct_acc,
                        }
                    )
                else:
                    assert predictions_dir is not None
                    pred_st_file = predictions_dir / f"{sample.sample_id}.structure.json"
                    if not pred_st_file.is_file():
                        missing_struct_samples.append(sample.sample_id)
                        struct_per_sample.append(
                            {
                                "sample_id": sample.sample_id,
                                "status": "missing_structure",
                                "prediction_source": f"missing:{pred_st_file.name}",
                                "overall_structure_accuracy": None,
                            }
                        )
                    else:
                        raw_st_text = pred_st_file.read_text(encoding="utf-8")
                        if not raw_st_text.strip():
                            empty_struct_samples.append(sample.sample_id)
                            struct_per_sample.append(
                                {
                                    "sample_id": sample.sample_id,
                                    "status": "empty_structure",
                                    "prediction_source": str(pred_st_file),
                                    "overall_structure_accuracy": None,
                                }
                            )
                        else:
                            try:
                                parsed_st = json.loads(raw_st_text)
                            except json.JSONDecodeError as exc:
                                invalid_struct_samples.append(sample.sample_id)
                                errors.append(
                                    f"invalid JSON in structure prediction for {sample.sample_id} "
                                    f"({pred_st_file.name}): {exc}"
                                )
                                struct_per_sample.append(
                                    {
                                        "sample_id": sample.sample_id,
                                        "status": "invalid_json",
                                        "prediction_source": str(pred_st_file),
                                        "error": str(exc),
                                        "overall_structure_accuracy": None,
                                    }
                                )
                            else:
                                schema_err = _validate_structure_prediction_payload(parsed_st)
                                if schema_err is not None:
                                    invalid_struct_samples.append(sample.sample_id)
                                    errors.append(
                                        f"unparseable structure prediction for {sample.sample_id} "
                                        f"({pred_st_file.name}): {schema_err}"
                                    )
                                    struct_per_sample.append(
                                        {
                                            "sample_id": sample.sample_id,
                                            "status": "unparseable_structure",
                                            "prediction_source": str(pred_st_file),
                                            "error": schema_err,
                                            "overall_structure_accuracy": None,
                                        }
                                    )
                                elif gt_has_items and _is_empty_structure_payload(parsed_st):
                                    empty_struct_samples.append(sample.sample_id)
                                    struct_per_sample.append(
                                        {
                                            "sample_id": sample.sample_id,
                                            "status": "empty_structure",
                                            "prediction_source": str(pred_st_file),
                                            "overall_structure_accuracy": None,
                                        }
                                    )
                                else:
                                    struct_evaluated_count += 1
                                    for key, bucket in gt_struct_agg.items():
                                        bucket.extend(gt_st.get(key, []))
                                        pred_struct_agg[key].extend(parsed_st.get(key, []))
                                    st_eval = evaluate_document_structure(gt_st, parsed_st)
                                    struct_acc = st_eval.overall_structure_accuracy
                                    struct_per_sample.append(
                                        {
                                            "sample_id": sample.sample_id,
                                            "status": "evaluated",
                                            "prediction_source": str(pred_st_file),
                                            "overall_structure_accuracy": struct_acc,
                                        }
                                    )

        ocr_inputs.append(
            OCRSampleEvaluationInput(
                sample_id=sample.sample_id,
                reference_text=ref_text,
                hypothesis_text=hyp_text,
                language=sample.language,
                processed_ok=hyp_text is not None,
                structure_accuracy=struct_acc,
                prediction_source=pred_source,
                status=status,
            )
        )

    if missing_text_samples:
        notes.append(
            f"INCOMPLETE_TEXT_PREDICTIONS: missing text prediction files for "
            f"{len(missing_text_samples)} sample(s): {', '.join(missing_text_samples)}"
        )
    if empty_text_samples:
        notes.append(
            f"EMPTY_TEXT_PREDICTIONS: empty text prediction file(s) detected (distinct from missing) "
            f"for {len(empty_text_samples)} sample(s): {', '.join(empty_text_samples)}"
        )
    if missing_struct_samples:
        notes.append(
            f"INCOMPLETE_STRUCTURE_PREDICTIONS: missing structure prediction files for "
            f"{len(missing_struct_samples)} sample(s): {', '.join(missing_struct_samples)}"
        )
    if empty_struct_samples:
        notes.append(
            f"EMPTY_STRUCTURE_PREDICTIONS: empty structure prediction files (not treated as valid "
            f"zero structure) for {len(empty_struct_samples)} sample(s): {', '.join(empty_struct_samples)}"
        )

    ocr_metrics = evaluate_ocr_accuracy(ocr_inputs, prediction_mode=evaluation_mode)

    # Determine honest Dimension B status
    if struct_gt_sample_count == 0 or evaluation_mode == "oracle_self_check":
        struct_status: DimensionStatus = "not_measured"
    elif invalid_struct_samples:
        struct_status = "failed"
    elif missing_struct_samples or empty_struct_samples:
        struct_status = "incomplete"
    elif evaluation_mode == "simulated_predictions":
        struct_status = "not_measured"
    else:
        struct_status = "measured"

    if struct_evaluated_count > 0:
        base_struct = evaluate_document_structure(gt_struct_agg, pred_struct_agg)
    else:
        base_struct = StructureMetrics()
    struct_metrics = replace(
        base_struct,
        status=struct_status,
        evaluated_sample_count=struct_evaluated_count,
        missing_sample_count=len(missing_struct_samples),
        empty_sample_count=len(empty_struct_samples),
        invalid_sample_count=len(invalid_struct_samples),
        per_sample=tuple(struct_per_sample),
    )

    # Dimension C: Optional offline proofing records import
    proofing_metrics: ProofingRiskMetrics | None = None
    proofing_status: DimensionStatus = "not_measured"
    proofing_source = "missing"
    if proofing_records_path is not None:
        try:
            p_records, p_data_source = load_proofing_evaluation_records(proofing_records_path)
        except (OSError, ValueError, TypeError) as exc:
            errors.append(f"failed to load proofing records ({proofing_records_path}): {exc}")
            proofing_status = "failed"
            proofing_source = f"invalid:{proofing_records_path.name}"
        else:
            proofing_metrics = evaluate_proofing_risk(p_records, data_source=p_data_source)
            proofing_status = proofing_metrics.status
            proofing_source = p_data_source

    epub_metrics = None
    if epub_path is not None and epub_path.is_file():
        epub_metrics = evaluate_epub_quality(
            epub_path,
            second_export_path=second_epub_path,
            epubcheck_jar=epubcheck_jar,
        )
        if epubcheck_jar is not None and epub_metrics.epubcheck_status != "passed":
            errors.append(
                f"EPUBCheck failed (status={epub_metrics.epubcheck_status}, "
                f"errors={epub_metrics.epubcheck_errors})"
            )

    leftover: int | None = None
    rel_status: ResourceReleaseStatus = "not_measured"
    vram_status: ResourceReleaseStatus = "not_measured"
    rel_evidence: ResourceReleaseEvidence | None = None
    process_audit: dict[str, Any] = {
        "measurement_source": "quality_eval_no_live_probe",
        "resource_release_status": "not_measured",
        "vram_release_status": "not_measured",
    }
    if probe_live_resources:
        post_snap = capture_resource_snapshot(
            phase="after",
            tracked_worker_pids=tracked_worker_pids,
            probe_gpu=True,
        )
        rel_evidence = evaluate_resource_release(
            pre_snap,
            post_snap,
            tracked_worker_pids=tracked_worker_pids,
        )
        leftover = post_snap.leftover_worker_processes
        rel_status = rel_evidence.resource_release_status
        vram_status = rel_evidence.vram_release_status
        process_audit = rel_evidence.to_dict()
        if baseline_vram_mib is not None:
            process_audit["external_baseline_vram_mib"] = baseline_vram_mib
        if rel_status == "failed" or vram_status == "failed":
            errors.append(
                f"resource release verification failed (process={rel_status}, vram={vram_status})"
            )

    elapsed = round(time.perf_counter() - started, 3)
    is_real = evaluation_mode == "real_predictions"
    if not is_real:
        notes.append(
            f"Non-production evaluation_mode={evaluation_mode!r}: results are NOT real OCR model accuracy."
        )

    # Determine honest Dimension A status
    if ocr_metrics.invalid_prediction_count > 0:
        ocr_status: DimensionStatus = "failed"
    elif ocr_metrics.missing_sample_count > 0:
        ocr_status = "incomplete"
    elif (
        evaluation_mode in {"oracle_self_check", "simulated_predictions"}
        or ocr_metrics.sample_count == 0
    ):
        ocr_status = "not_measured"
    else:
        ocr_status = "measured"

    dim_statuses: dict[str, DimensionStatus] = {
        "ocr_accuracy": ocr_status,
        "structure": struct_status,
        "proofing_risk": proofing_status,
        "epub_quality": (
            "not_measured"
            if epub_metrics is None
            else (
                "failed"
                if (epubcheck_jar is not None and epub_metrics.epubcheck_status != "passed")
                else "measured"
            )
        ),
        "performance": (
            "failed"
            if (rel_status == "failed" or vram_status == "failed")
            else ("measured" if probe_live_resources else "not_measured")
        ),
        "stability": "not_measured",
    }
    dim_sources = {
        "ocr_accuracy": evaluation_mode,
        "structure": (
            evaluation_mode if struct_gt_sample_count > 0 else "no_structure_ground_truth"
        ),
        "proofing_risk": proofing_source,
        "epub_quality": "real_epub_audit" if epub_metrics is not None else "missing",
        "performance": "live_resource_probe" if probe_live_resources else "not_evaluated_in_level3",
        "stability": "not_evaluated_in_level3",
    }

    if errors or any(s == "failed" for s in dim_statuses.values()):
        report_status: ReportStatus = "failed"
    elif any(s == "incomplete" for s in dim_statuses.values()):
        report_status = "incomplete"
    elif all(s == "not_measured" for s in dim_statuses.values()):
        report_status = "not_measured"
    else:
        report_status = "passed"

    provenance = build_provenance(
        dataset_id=manifest.dataset_id,
        dataset_sha256=dataset_sha,
        engine_versions=engine_versions or {"evaluation_mode": evaluation_mode},
        model_hashes=model_hashes or {},
        parameters={
            "level": "level3_quality",
            "evaluation_mode": evaluation_mode,
            "predictions_dir": str(predictions_dir) if predictions_dir else None,
            "proofing_records_path": str(proofing_records_path) if proofing_records_path else None,
        },
        repo_root=repo_root,
        probe_gpu=True,
    )
    return BenchmarkV2Report(
        schema_version=SCHEMA_VERSION,
        level="level3_quality",
        provenance=provenance,
        evaluation_mode=evaluation_mode,
        is_real_model_accuracy=is_real,
        report_status=report_status,
        dimension_statuses=dim_statuses,
        dimension_sources=dim_sources,
        ocr_accuracy=ocr_metrics,
        structure=struct_metrics,
        proofing_risk=proofing_metrics,
        epub_quality=epub_metrics,
        performance=PerformanceResourceMetrics(
            run_mode="single",
            repeat_count=1,
            effective_runs=1,
            cold_start_seconds=None,
            warm_page_p50_seconds=None,
            warm_page_p95_seconds=None,
            warm_page_p99_seconds=None,
            total_elapsed_seconds=elapsed,
            leftover_worker_processes=leftover,
            resource_release_status=rel_status,
            vram_release_status=vram_status,
            resource_release_verified=(rel_status == "verified"),
            process_audit=process_audit,
            pages_processed=len(ocr_inputs),
            pages_failed=sum(1 for item in ocr_inputs if not item.processed_ok),
            workers=1,
            engine_profile="quality-eval",
        ),
        errors=tuple(errors),
        notes=tuple(notes),
    )
