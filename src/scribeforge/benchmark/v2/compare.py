"""Benchmark 2.0 commit-to-commit comparator and Markdown/JSON dashboard renderer.

Enforces strict comparability & statistical rigor rules:
- Refuses direct comparison across mismatched benchmark level, evaluation_mode,
  canonical dataset fingerprint, model hashes, engine versions, workers config,
  engine profile, or hardware/driver/runtime fingerprint (for hardware runs).
- Requires >= 3 repeated effective runs on BOTH baseline and current to claim
  any performance improvement; single/2-run deltas are reported as observation-only
  under ``insufficient_evidence``.
- Separates quality regressions, performance improvements, resource changes,
  and quality-cost trade-offs so speedups never hide quality or risk regressions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

from scribeforge.benchmark.v2.models import (
    ALL_DIMENSION_KEYS,
    BenchmarkBaselineManifest,
    BenchmarkV2Report,
    load_baseline_manifest,
    load_report_or_baseline_json,
)

ComparisonStatus = Literal[
    "passed",
    "regressed",
    "quality_cost_tradeoff",
    "incomparable",
    "baseline_not_established",
]

MIN_REPEATS_FOR_PERF_CLAIM = 3

#: (section, field, higher_is_better, tolerance, category)
_COMPARED_METRICS: tuple[tuple[str, str, bool, float, str], ...] = (
    # Dimension A: OCR Accuracy
    ("ocr_accuracy", "processing_success_rate", True, 0.001, "quality"),
    ("ocr_accuracy", "text_recognition_accuracy", True, 0.002, "quality"),
    ("ocr_accuracy", "cer", False, 0.002, "quality"),
    ("ocr_accuracy", "worst_sample_cer", False, 0.005, "quality"),
    ("ocr_accuracy", "wer", False, 0.005, "quality"),
    ("ocr_accuracy", "char_omission_rate", False, 0.002, "quality"),
    ("ocr_accuracy", "punctuation_error_rate", False, 0.005, "quality"),
    ("ocr_accuracy", "paragraph_completeness", True, 0.01, "quality"),
    ("ocr_accuracy", "reading_order_accuracy", True, 0.005, "quality"),
    # Dimension B: Structure
    ("structure", "overall_structure_accuracy", True, 0.01, "quality"),
    ("structure", "heading_f1", True, 0.01, "quality"),
    ("structure", "paragraph_segmentation_f1", True, 0.01, "quality"),
    ("structure", "footnote_f1", True, 0.01, "quality"),
    ("structure", "table_f1", True, 0.01, "quality"),
    # Dimension C: Proofing & Risk Control
    ("proofing_risk", "auto_accept_accuracy", True, 0.005, "risk"),
    ("proofing_risk", "high_risk_error_recall", True, 0.005, "risk"),
    ("proofing_risk", "false_acceptance_rate_of_auto_accepted", False, 0.002, "risk"),
    ("proofing_risk", "false_acceptance_rate_of_all_items", False, 0.002, "risk"),
    ("proofing_risk", "forbid_machine_accept_reliability", True, 0.0001, "risk"),
    ("proofing_risk", "human_review_ratio", False, 0.02, "cost"),
    # Dimension D: EPUB Quality
    ("epub_quality", "auditor_score", True, 0.5, "quality"),
    ("epub_quality", "text_consistency_score", True, 0.002, "quality"),
    ("epub_quality", "special_char_retention_rate", True, 0.005, "quality"),
    ("epub_quality", "toc_chapter_accuracy", True, 0.01, "quality"),
    # Dimension E: Performance & Resources
    ("performance", "warm_page_p50_seconds", False, 0.05, "performance"),
    ("performance", "warm_page_p95_seconds", False, 0.10, "performance"),
    ("performance", "total_elapsed_seconds", False, 1.0, "performance"),
    ("performance", "peak_ram_gb", False, 0.5, "resource"),
    ("performance", "peak_vram_mib", False, 128.0, "resource"),
    # Dimension F: Stability & Recovery
    ("stability", "pass_rate", True, 0.001, "stability"),
)


@dataclass(frozen=True)
class MetricComparisonEntry:
    section: str
    metric: str
    category: str
    baseline: float | None
    current: float | None
    delta: float | None
    higher_is_better: bool
    status: str  # improved | regressed | unchanged | insufficient_evidence
    note: str = ""


@dataclass(frozen=True)
class BenchmarkV2Comparison:
    baseline_commit: str
    current_commit: str
    comparable: bool
    incomparability_reasons: tuple[str, ...]
    improved: tuple[MetricComparisonEntry, ...]
    regressed: tuple[MetricComparisonEntry, ...]
    unchanged: tuple[MetricComparisonEntry, ...]
    insufficient_evidence: tuple[MetricComparisonEntry, ...]
    quality_cost_tradeoffs: tuple[str, ...]
    quality_regressions: tuple[MetricComparisonEntry, ...] = ()
    performance_improvements: tuple[MetricComparisonEntry, ...] = ()
    resource_changes: tuple[MetricComparisonEntry, ...] = ()
    comparison_status: ComparisonStatus = "passed"
    baseline_established: bool = True
    baseline_level: str = "unknown"
    current_level: str = "unknown"
    real_ocr_accuracy_measured: bool = False
    comparison_scope_notice: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def is_ci_job_passing(conclusion: str | None) -> bool:
    """Return True strictly when a GitHub Actions job conclusion is ``success``.

    Explicitly treats ``cancelled``, ``skipped``, ``failure``, ``timed_out``,
    ``neutral``, and missing conclusions as non-passing so runner-capacity
    cancellations (e.g. macOS arm64) are never reported as passed.
    """

    return (conclusion or "").strip().lower() == "success"


def _build_comparison_scope_notice(
    baseline: BenchmarkV2Report | None,
    current: BenchmarkV2Report,
) -> tuple[bool, str]:
    """Return ``(real_ocr_accuracy_measured, scope_notice)`` for a comparison."""

    if current.level == "level1_ci":
        return (
            False,
            (
                "Level 1 CI comparison verifies deterministic dataset/fixture authenticity, "
                "EPUBCheck, stability, and evaluator contracts only; real OCR model accuracy "
                "is NOT measured (ocr_accuracy=not_measured). Use Level 3 (real_predictions) "
                "to verify real OCR model accuracy."
            ),
        )
    if current.level == "level2_hardware":
        return (
            False,
            (
                "Level 2 hardware comparison verifies latency and resource telemetry under "
                "comparable hardware/driver/workers only; real OCR model accuracy is NOT measured."
            ),
        )
    if (
        current.level == "level3_quality"
        and current.evaluation_mode == "real_predictions"
        and current.is_real_model_accuracy
        and (
            baseline is None
            or (baseline.evaluation_mode == "real_predictions" and baseline.is_real_model_accuracy)
        )
    ):
        return (
            True,
            (
                "Level 3 real quality comparison evaluates real OCR model predictions against "
                "human-verified Ground Truth text and structure."
            ),
        )
    return (
        False,
        (
            f"Non-real evaluation mode ({current.evaluation_mode}); cannot be used to prove "
            "real OCR model accuracy has not regressed."
        ),
    )


def verify_baseline_artifact_manifest(
    path: Path,
    *,
    expected_branch: str | None = None,
    expected_commit_sha: str | None = None,
    expected_level: str | None = None,
    expected_schema_version: int | None = None,
) -> BenchmarkBaselineManifest:
    """Strictly validate a downloaded CI baseline artifact manifest.

    Rejects raw reports, non-manifest JSON, missing or wrongly typed fields,
    internal metadata/report provenance contradictions across all top-level
    fields, branch/commit/level/schema mismatches, and non-real modes claiming
    real OCR model accuracy.
    """

    manifest = load_baseline_manifest(path)
    report = manifest.report

    if manifest.benchmark_schema_version != report.schema_version:
        raise ValueError(
            f"baseline manifest benchmark_schema_version ({manifest.benchmark_schema_version}) "
            f"disagrees with embedded report schema_version ({report.schema_version})"
        )
    if manifest.dataset_id != report.provenance.dataset_id:
        raise ValueError(
            f"baseline manifest dataset_id ({manifest.dataset_id!r}) disagrees with "
            f"embedded report provenance ({report.provenance.dataset_id!r})"
        )
    if manifest.dataset_fingerprint != report.provenance.dataset_sha256:
        raise ValueError(
            "baseline manifest dataset_fingerprint disagrees with embedded report provenance"
        )
    if manifest.evaluator_version != report.provenance.evaluator_version:
        raise ValueError(
            "baseline manifest evaluator_version disagrees with embedded report provenance"
        )
    if manifest.git_commit_sha != report.provenance.git_commit_sha:
        raise ValueError(
            f"baseline manifest git_commit_sha ({manifest.git_commit_sha}) disagrees with "
            f"embedded report provenance ({report.provenance.git_commit_sha})"
        )
    if manifest.evaluation_mode != report.evaluation_mode:
        raise ValueError(
            f"baseline manifest evaluation_mode ({manifest.evaluation_mode}) disagrees with "
            f"embedded report ({report.evaluation_mode})"
        )
    if manifest.is_real_model_accuracy != report.is_real_model_accuracy:
        raise ValueError(
            f"baseline manifest is_real_model_accuracy ({manifest.is_real_model_accuracy}) "
            f"disagrees with embedded report ({report.is_real_model_accuracy})"
        )
    if manifest.hardware.fingerprint() != report.provenance.hardware.fingerprint():
        raise ValueError(
            "baseline manifest hardware profile disagrees with embedded report provenance"
        )
    if manifest.evaluation_mode in {"oracle_self_check", "simulated_predictions"} and (
        manifest.is_real_model_accuracy or report.is_real_model_accuracy
    ):
        raise ValueError(
            f"baseline manifest in {manifest.evaluation_mode} mode cannot claim "
            "is_real_model_accuracy=True"
        )
    if (
        expected_schema_version is not None
        and manifest.benchmark_schema_version != expected_schema_version
    ):
        raise ValueError(
            f"baseline manifest benchmark_schema_version mismatch: expected "
            f"{expected_schema_version!r}, got {manifest.benchmark_schema_version!r}"
        )
    if expected_branch is not None and manifest.branch != expected_branch:
        raise ValueError(
            f"baseline manifest branch mismatch: expected {expected_branch!r}, "
            f"got {manifest.branch!r}"
        )
    if expected_commit_sha is not None and (
        manifest.git_commit_sha != expected_commit_sha
        or report.provenance.git_commit_sha != expected_commit_sha
    ):
        raise ValueError(
            f"baseline manifest commit SHA mismatch: expected {expected_commit_sha!r}, "
            f"got manifest={manifest.git_commit_sha!r} "
            f"report={report.provenance.git_commit_sha!r}"
        )
    if expected_level is not None and report.level != expected_level:
        raise ValueError(
            f"baseline manifest level mismatch: expected {expected_level!r}, got {report.level!r}"
        )
    return manifest


def check_comparability(
    baseline: BenchmarkV2Report,
    current: BenchmarkV2Report,
) -> tuple[bool, tuple[str, ...]]:
    """Verify two Benchmark 2.0 reports share schema, evaluator, level, mode, dataset, models, workers & hardware."""

    reasons: list[str] = []
    if baseline.schema_version != current.schema_version:
        reasons.append(
            f"schema_version mismatch: {baseline.schema_version} vs {current.schema_version}"
        )
    if baseline.provenance.evaluator_version != current.provenance.evaluator_version:
        reasons.append(
            f"evaluator_version mismatch: {baseline.provenance.evaluator_version} vs "
            f"{current.provenance.evaluator_version}"
        )
    if baseline.level != current.level:
        reasons.append(f"benchmark level mismatch: {baseline.level} vs {current.level}")
    if baseline.evaluation_mode != current.evaluation_mode:
        reasons.append(
            f"evaluation_mode mismatch: {baseline.evaluation_mode} vs {current.evaluation_mode}"
        )
    if baseline.evaluation_mode in {"oracle_self_check", "simulated_predictions"} and (
        current.is_real_model_accuracy
        or current.evaluation_mode == "real_predictions"
        or baseline.level == "level3_quality"
    ):
        reasons.append(
            f"{baseline.evaluation_mode} baseline cannot be used as a real OCR model "
            "accuracy baseline"
        )
    if baseline.provenance.dataset_sha256 != current.provenance.dataset_sha256:
        reasons.append(
            f"dataset fingerprint mismatch: {baseline.provenance.dataset_id}"
            f"({baseline.provenance.dataset_sha256[:12]}) vs "
            f"{current.provenance.dataset_id}({current.provenance.dataset_sha256[:12]})"
        )
    if baseline.provenance.model_hashes != current.provenance.model_hashes:
        reasons.append("model_hashes mismatch between baseline and current run")
    if baseline.provenance.engine_versions != current.provenance.engine_versions:
        reasons.append("engine_versions mismatch between baseline and current run")

    if baseline.performance is not None and current.performance is not None:
        if baseline.performance.workers != current.performance.workers:
            reasons.append(
                f"workers configuration mismatch: {baseline.performance.workers} vs "
                f"{current.performance.workers}"
            )
        if baseline.performance.engine_profile != current.performance.engine_profile:
            reasons.append(
                f"engine_profile mismatch: {baseline.performance.engine_profile} vs "
                f"{current.performance.engine_profile}"
            )

    if baseline.level == "level2_hardware":
        hw_a = baseline.provenance.hardware.fingerprint()
        hw_b = current.provenance.hardware.fingerprint()
        if hw_a != hw_b:
            reasons.append(f"hardware/driver/runtime fingerprint mismatch: {hw_a} vs {hw_b}")

    return len(reasons) == 0, tuple(reasons)


def _extract_numeric(report: BenchmarkV2Report, section: str, field: str) -> float | None:
    sec_obj = getattr(report, section, None)
    if sec_obj is None:
        return None
    val = getattr(sec_obj, field, None)
    if val is None or isinstance(val, bool):
        return None
    return float(val)


def compare_reports(
    baseline: BenchmarkV2Report,
    current: BenchmarkV2Report,
) -> BenchmarkV2Comparison:
    """Compare two Benchmark 2.0 reports with strict repeat, noise, & comparability guards."""

    comparable, reasons = check_comparability(baseline, current)
    improved: list[MetricComparisonEntry] = []
    regressed: list[MetricComparisonEntry] = []
    unchanged: list[MetricComparisonEntry] = []
    insufficient: list[MetricComparisonEntry] = []

    b_runs = baseline.performance.effective_runs if baseline.performance is not None else 0
    c_runs = current.performance.effective_runs if current.performance is not None else 0
    has_enough_perf_repeats = (
        b_runs >= MIN_REPEATS_FOR_PERF_CLAIM and c_runs >= MIN_REPEATS_FOR_PERF_CLAIM
    )

    b_stdev = (
        baseline.performance.warm_page_stdev_seconds if baseline.performance is not None else None
    )
    c_stdev = (
        current.performance.warm_page_stdev_seconds if current.performance is not None else None
    )
    max_warm_stdev = max(
        (s for s in (b_stdev, c_stdev) if s is not None),
        default=None,
    )

    for section, metric, higher_is_better, tolerance, category in _COMPARED_METRICS:
        b_val = _extract_numeric(baseline, section, metric)
        c_val = _extract_numeric(current, section, metric)
        if b_val is None or c_val is None:
            if b_val is not None or c_val is not None:
                insufficient.append(
                    MetricComparisonEntry(
                        section=section,
                        metric=metric,
                        category=category,
                        baseline=b_val,
                        current=c_val,
                        delta=None,
                        higher_is_better=higher_is_better,
                        status="insufficient_evidence",
                        note="metric missing in one run",
                    )
                )
            continue

        delta = round(c_val - b_val, 6)
        if not comparable:
            insufficient.append(
                MetricComparisonEntry(
                    section=section,
                    metric=metric,
                    category=category,
                    baseline=b_val,
                    current=c_val,
                    delta=delta,
                    higher_is_better=higher_is_better,
                    status="insufficient_evidence",
                    note="runs are not comparable (environment/dataset/model/config mismatch)",
                )
            )
            continue

        if abs(delta) <= tolerance:
            unchanged.append(
                MetricComparisonEntry(
                    section=section,
                    metric=metric,
                    category=category,
                    baseline=b_val,
                    current=c_val,
                    delta=delta,
                    higher_is_better=higher_is_better,
                    status="unchanged",
                )
            )
            continue

        is_better = (delta > 0) if higher_is_better else (delta < 0)

        # Strict repeat & dispersion gate for performance claims
        if category == "performance":
            if not has_enough_perf_repeats:
                insufficient.append(
                    MetricComparisonEntry(
                        section=section,
                        metric=metric,
                        category=category,
                        baseline=b_val,
                        current=c_val,
                        delta=delta,
                        higher_is_better=higher_is_better,
                        status="insufficient_evidence",
                        note=(
                            f"observation only (effective_runs={b_runs} vs {c_runs}); "
                            f"requires >= {MIN_REPEATS_FOR_PERF_CLAIM} repeated runs to claim "
                            "performance improvement/regression"
                        ),
                    )
                )
                continue
            if (
                metric.startswith("warm_page_")
                and max_warm_stdev is not None
                and abs(delta) < max_warm_stdev
            ):
                insufficient.append(
                    MetricComparisonEntry(
                        section=section,
                        metric=metric,
                        category=category,
                        baseline=b_val,
                        current=c_val,
                        delta=delta,
                        higher_is_better=higher_is_better,
                        status="insufficient_evidence",
                        note=(
                            f"delta ({abs(delta):.4f}s) is smaller than run dispersion "
                            f"(stdev={max_warm_stdev:.4f}s); likely noise/outliers"
                        ),
                    )
                )
                continue

        entry = MetricComparisonEntry(
            section=section,
            metric=metric,
            category=category,
            baseline=b_val,
            current=c_val,
            delta=delta,
            higher_is_better=higher_is_better,
            status="improved" if is_better else "regressed",
        )
        if is_better:
            improved.append(entry)
        else:
            regressed.append(entry)

    quality_regressions = tuple(
        e for e in regressed if e.category in {"quality", "risk", "stability"}
    )
    performance_improvements = tuple(e for e in improved if e.category == "performance")
    resource_changes = tuple(e for e in (*improved, *regressed) if e.category == "resource")

    tradeoffs: list[str] = []
    perf_or_cost_improved = [e for e in improved if e.category in {"performance", "cost"}]
    if perf_or_cost_improved and quality_regressions:
        perf_names = ", ".join(f"{e.section}.{e.metric}" for e in perf_or_cost_improved)
        qual_names = ", ".join(f"{e.section}.{e.metric}" for e in quality_regressions)
        tradeoffs.append(
            f"Speed/cost improved ({perf_names}) at the expense of quality/risk ({qual_names})."
        )

    if current.proofing_risk and current.proofing_risk.risk_gaming_warning:
        tradeoffs.append(current.proofing_risk.risk_gaming_warning)

    comparison_status: ComparisonStatus
    if not comparable:
        comparison_status = "incomparable"
    elif tradeoffs:
        comparison_status = "quality_cost_tradeoff"
    elif regressed:
        comparison_status = "regressed"
    else:
        comparison_status = "passed"

    real_ocr_measured, scope_notice = _build_comparison_scope_notice(baseline, current)

    return BenchmarkV2Comparison(
        baseline_commit=baseline.provenance.git_commit_sha,
        current_commit=current.provenance.git_commit_sha,
        comparable=comparable,
        incomparability_reasons=reasons,
        improved=tuple(improved),
        regressed=tuple(regressed),
        unchanged=tuple(unchanged),
        insufficient_evidence=tuple(insufficient),
        quality_cost_tradeoffs=tuple(tradeoffs),
        quality_regressions=quality_regressions,
        performance_improvements=performance_improvements,
        resource_changes=resource_changes,
        comparison_status=comparison_status,
        baseline_established=True,
        baseline_level=baseline.level,
        current_level=current.level,
        real_ocr_accuracy_measured=real_ocr_measured,
        comparison_scope_notice=scope_notice,
    )


def compare_with_baseline_path(
    baseline_path: Path | None,
    current: BenchmarkV2Report,
    *,
    require_manifest: bool = False,
    expected_branch: str | None = None,
    expected_commit_sha: str | None = None,
    expected_level: str | None = None,
    expected_schema_version: int | None = None,
) -> BenchmarkV2Comparison:
    """Compare ``current`` against a baseline report or manifest path; never pass if missing."""

    real_ocr_measured, scope_notice = _build_comparison_scope_notice(None, current)
    if baseline_path is None or not baseline_path.exists():
        return BenchmarkV2Comparison(
            baseline_commit="none",
            current_commit=current.provenance.git_commit_sha,
            comparable=False,
            incomparability_reasons=(
                "baseline not established: reference baseline file does not exist",
            ),
            improved=(),
            regressed=(),
            unchanged=(),
            insufficient_evidence=(),
            quality_cost_tradeoffs=(),
            comparison_status="baseline_not_established",
            baseline_established=False,
            baseline_level="none",
            current_level=current.level,
            real_ocr_accuracy_measured=real_ocr_measured,
            comparison_scope_notice=scope_notice,
        )
    if (
        require_manifest
        or expected_branch is not None
        or expected_commit_sha is not None
        or expected_level is not None
        or expected_schema_version is not None
    ):
        manifest = verify_baseline_artifact_manifest(
            baseline_path,
            expected_branch=expected_branch,
            expected_commit_sha=expected_commit_sha,
            expected_level=expected_level,
            expected_schema_version=expected_schema_version,
        )
        baseline = manifest.report
    else:
        baseline = load_report_or_baseline_json(baseline_path)
    return compare_reports(baseline, current)


def render_report_markdown(report: BenchmarkV2Report) -> str:
    """Render a unified Markdown dashboard summary for any Benchmark 2.0 tier."""

    p = report.provenance
    hw = p.hardware
    lines: list[str] = [
        f"# ScribeForge Benchmark 2.0 Report (`{report.level}`)",
        "",
        "## Provenance & Evaluation Mode",
        f"- **Report Status**: `{report.report_status}`",
        f"- **Schema Version**: `{report.schema_version}` | **Evaluator Version**: `{p.evaluator_version}`",
        f"- **Evaluation Mode**: `{report.evaluation_mode}` (`is_real_model_accuracy={report.is_real_model_accuracy}`)",
        f"- **Scope Notice**: `{_build_comparison_scope_notice(None, report)[1]}`",
        f"- **Baseline Establishment**: `{report.baseline_establishment}`",
        f"- **Run ID**: `{p.run_id}`",
        f"- **Timestamp (UTC)**: `{p.timestamp_utc}`",
        f"- **Git Commit**: `{p.git_commit_sha}`",
        f"- **Software / Python**: `scribeforge {p.software_version}` / `Python {p.python_version}`",
        f"- **Dataset**: `{p.dataset_id}` (`fingerprint:{p.dataset_sha256[:16]}`)",
        (
            f"- **Hardware**: `{hw.os_platform}` ({hw.os_version}) | CPU `{hw.cpu_cores}` cores | "
            f"RAM `{hw.ram_total_gb} GB` | GPU `{hw.gpu_name or 'none'}` "
            f"(driver `{hw.gpu_driver_version or 'n/a'}`, {hw.vram_total_mib or 0} MiB)"
        ),
        "",
        "## Six-Dimension Measurement Status",
        "",
        "| Dimension | Status | Data Source |",
        "| :--- | :--- | :--- |",
    ]
    for dim_key in ALL_DIMENSION_KEYS:
        d_status = report.dimension_statuses.get(dim_key, "not_measured")
        d_source = report.dimension_sources.get(dim_key, "none")
        lines.append(f"| `{dim_key}` | `{d_status}` | `{d_source}` |")
    lines.append("")

    if report.ocr_accuracy is not None:
        a = report.ocr_accuracy
        lines.extend(
            [
                "## Dimension A — OCR Accuracy",
                f"- **Prediction Mode**: `{a.prediction_mode}` | **Real Model Accuracy**: `{a.is_real_model_accuracy}`",
                f"- **Coverage**: `{a.evaluated_sample_count}/{a.sample_count}` evaluated (`missing={a.missing_sample_count}`, `incomplete={a.incomplete_predictions}`)",
                "",
                "| Metric | Value |",
                "| :--- | :--- |",
                f"| Processing Success Rate | {a.processing_success_rate:.4f} |",
                f"| Text Recognition Accuracy | {a.text_recognition_accuracy} |",
                f"| Document Structure Accuracy | {a.document_structure_accuracy} |",
                f"| Mean CER | {a.cer} |",
                f"| Worst-Sample CER | {a.worst_sample_cer} |",
                f"| Mean WER | {a.wer} |",
                f"| Character Omission Rate | {a.char_omission_rate} |",
                f"| Punctuation Error Rate | {a.punctuation_error_rate} |",
                f"| Paragraph Completeness | {a.paragraph_completeness} |",
                f"| Reading Order Accuracy | {a.reading_order_accuracy} |",
                "",
            ]
        )

    if report.structure is not None:
        s = report.structure
        s_total = (
            s.evaluated_sample_count
            + s.missing_sample_count
            + s.empty_sample_count
            + s.invalid_sample_count
        )
        lines.extend(
            [
                "## Dimension B — Document Structure",
                (
                    f"- **Status**: `{s.status}` | **Coverage**: `{s.evaluated_sample_count}/{s_total}` "
                    f"(missing={s.missing_sample_count}, empty={s.empty_sample_count}, invalid={s.invalid_sample_count})"
                ),
                (
                    f"- Overall Structure Accuracy: `{s.overall_structure_accuracy}` "
                    f"(categories: `{', '.join(s.evaluated_categories) or 'none'}`)"
                ),
                (
                    f"- Heading F1: `{s.heading_f1}` | Chapter Hierarchy: `{s.chapter_hierarchy_accuracy}` | "
                    f"Paragraph F1: `{s.paragraph_segmentation_f1}`"
                ),
                f"- Footnote F1: `{s.footnote_f1}` | Table F1: `{s.table_f1}` | Figure F1: `{s.figure_f1}`",
                f"- Cross-Page F1: `{s.cross_page_paragraph_f1}` | Multicolumn Order: `{s.multicolumn_reading_order_accuracy}`",
                "",
            ]
        )

    if report.proofing_risk is not None:
        r = report.proofing_risk
        lines.extend(
            [
                "## Dimension C — Proofing & Risk Control",
                f"- **Status**: `{r.status}` | **Data Source**: `{r.data_source}`",
                f"- Auto-Accept Accuracy: `{r.auto_accept_accuracy}` | High-Risk Error Recall: `{r.high_risk_error_recall}`",
                (
                    f"- FAR (of Auto-Accepted): `{r.false_acceptance_rate_of_auto_accepted}` | "
                    f"FAR (of All Items): `{r.false_acceptance_rate_of_all_items}`"
                ),
                f"- Human Review Ratio: `{r.human_review_ratio}` | Reviews / 1k Chars: `{r.human_review_per_1k_chars}`",
                f"- Forbid-Machine-Accept Reliability: `{r.forbid_machine_accept_reliability}`",
                f"- Risk Gaming Warning: `{r.risk_gaming_warning or 'none'}`",
                "",
            ]
        )

    if report.epub_quality is not None:
        d = report.epub_quality
        lines.extend(
            [
                "## Dimension D — EPUB Export Quality",
                f"- EPUBCheck: `{d.epubcheck_status}` (errors={d.epubcheck_errors}, warnings={d.epubcheck_warnings})",
                (
                    f"- Structure Valid: `{d.structure_valid}` | Auditor Score: `{d.auditor_score}` | "
                    f"XHTML/CSS Valid: `{d.xhtml_css_valid}` | Content Quality OK: `{d.content_quality_ok}`"
                ),
                (
                    f"- TOC/Chapter Accuracy: `{d.toc_chapter_accuracy}` | Text Consistency: `{d.text_consistency_score}` | "
                    f"Special Char Retention: `{d.special_char_retention_rate}`"
                ),
                (
                    f"- Footnote Links: `{d.footnote_link_accuracy}` | Image Integrity: `{d.image_integrity_rate}` | "
                    f"Repeatable Export Identical: `{d.repeatable_export_identical}`"
                ),
                "",
            ]
        )

    if report.performance is not None:
        e = report.performance
        lines.extend(
            [
                "## Dimension E — Performance & Resources",
                f"- Mode: `{e.run_mode}` (effective_runs={e.effective_runs}) | Profile: `{e.engine_profile}` | Workers: `{e.workers}`",
                f"- Pages: `{e.pages_processed}` processed / `{e.pages_failed}` failed | Total: `{e.total_elapsed_seconds}s`",
                (
                    f"- Cold Start: `{e.cold_start_seconds}s` | Warm P50 / P95 / P99: "
                    f"`{e.warm_page_p50_seconds}s` / `{e.warm_page_p95_seconds}s` / `{e.warm_page_p99_seconds}s`"
                ),
                f"- Dispersion: stdev=`{e.warm_page_stdev_seconds}s` | IQR=`{e.warm_page_iqr_seconds}s`",
                f"- Peak RAM: `{e.peak_ram_gb} GB` | Peak VRAM: `{e.peak_vram_mib} MiB` | Peak GPU Util: `{e.peak_gpu_util_pct}%`",
                (
                    f"- Resource Release Status: `{e.resource_release_status}` (leftover_workers={e.leftover_worker_processes}) | "
                    f"VRAM Release Status: `{e.vram_release_status}`"
                ),
                *(
                    [
                        (
                            f"- Pre/Post Release Evidence: `same_device_verified={e.process_audit.get('same_device_verified')}` | "
                            f"`same_probe_method_verified={e.process_audit.get('same_probe_method_verified')}` | "
                            f"RAM delta `{e.process_audit.get('ram_delta_gb')} GB` | "
                            f"Total VRAM delta `{e.process_audit.get('total_vram_delta_mib')} MiB` "
                            f"(ScribeForge after=`{e.process_audit.get('scribeforge_vram_after_mib')} MiB`, "
                            f"other processes after=`{e.process_audit.get('other_processes_vram_after_mib')} MiB`)"
                        )
                    ]
                    if "same_device_verified" in e.process_audit
                    else []
                ),
                "",
            ]
        )

    if report.stability is not None:
        f_met = report.stability
        lines.extend(
            [
                "## Dimension F — Stability & Recovery",
                f"- Pass Rate: `{f_met.passed_count}/{f_met.total_count}` (`{f_met.pass_rate:.2%}`)",
                (
                    f"- Data Consistency: `{f_met.data_consistency_verified}` | Idempotency: `{f_met.idempotency_verified}` | "
                    f"Crash Recovery: `{f_met.crash_recovery_verified}`"
                ),
                "",
            ]
        )

    if report.errors:
        lines.append("## Errors")
        lines.extend(f"- {err}" for err in report.errors)
        lines.append("")
    if report.notes:
        lines.append("## Notes")
        lines.extend(f"- {note}" for note in report.notes)
        lines.append("")

    return "\n".join(lines)


def render_comparison_markdown(comp: BenchmarkV2Comparison) -> str:
    """Render a commit-to-commit Benchmark 2.0 comparison summary in Markdown."""

    lines: list[str] = [
        "# ScribeForge Benchmark 2.0 Commit Comparison",
        "",
        f"- **Comparison Status**: `{comp.comparison_status}`",
        f"- **Baseline Established**: `{comp.baseline_established}`",
        f"- **Baseline Level / Current Level**: `{comp.baseline_level}` -> `{comp.current_level}`",
        f"- **Real OCR Accuracy Measured**: `{comp.real_ocr_accuracy_measured}`",
        *(
            [f"- **Comparison Scope**: {comp.comparison_scope_notice}"]
            if comp.comparison_scope_notice
            else []
        ),
        f"- **Baseline Commit**: `{comp.baseline_commit}`",
        f"- **Current Commit**: `{comp.current_commit}`",
        f"- **Comparable**: `{comp.comparable}`",
    ]
    if comp.incomparability_reasons:
        lines.append("- **Incomparability Reasons**:")
        lines.extend(f"  - {reason}" for reason in comp.incomparability_reasons)
    lines.append("")

    def _section(title: str, items: tuple[MetricComparisonEntry, ...]) -> None:
        lines.append(f"## {title} ({len(items)})")
        if not items:
            lines.append("- None")
        else:
            for item in items:
                note = f" — {item.note}" if item.note else ""
                lines.append(
                    f"- `{item.section}.{item.metric}`: `{item.baseline}` -> `{item.current}` "
                    f"(delta `{item.delta}`){note}"
                )
        lines.append("")

    _section("Quality & Risk Regressions", comp.quality_regressions)
    _section("Verified Performance Improvements (>= 3 runs)", comp.performance_improvements)
    _section("Resource Consumption Changes", comp.resource_changes)

    lines.append(f"## Quality-Cost Trade-offs ({len(comp.quality_cost_tradeoffs)})")
    if not comp.quality_cost_tradeoffs:
        lines.append("- None")
    else:
        lines.extend(f"- {t}" for t in comp.quality_cost_tradeoffs)
    lines.append("")

    _section("Insufficient Evidence / Observation Only", comp.insufficient_evidence)
    return "\n".join(lines)
