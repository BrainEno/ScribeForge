"""Benchmark 2.0 commit-to-commit comparator and Markdown/JSON dashboard renderer.

Enforces strict comparability rules:
- Never treats runs with different dataset SHA-256, model hashes, benchmark
  levels, or hardware profiles as directly comparable.
- Explicitly surfaces quality-cost trade-offs (e.g., faster speed paired with
  worse CER, structure accuracy, or false acceptance rate).
- Marks single-run latency noise or missing metrics as ``insufficient_evidence``.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from scribeforge.benchmark.v2.models import BenchmarkV2Report

#: (section, field, higher_is_better, tolerance, category)
_COMPARED_METRICS: tuple[tuple[str, str, bool, float, str], ...] = (
    # Dimension A: OCR Accuracy
    ("ocr_accuracy", "processing_success_rate", True, 0.001, "quality"),
    ("ocr_accuracy", "text_recognition_accuracy", True, 0.002, "quality"),
    ("ocr_accuracy", "cer", False, 0.002, "quality"),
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
    ("proofing_risk", "false_acceptance_rate", False, 0.002, "risk"),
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

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def check_comparability(
    baseline: BenchmarkV2Report,
    current: BenchmarkV2Report,
) -> tuple[bool, tuple[str, ...]]:
    """Verify two Benchmark 2.0 reports share dataset, model hashes, level, and hardware."""

    reasons: list[str] = []
    if baseline.level != current.level:
        reasons.append(f"benchmark level mismatch: {baseline.level} vs {current.level}")
    if baseline.provenance.dataset_sha256 != current.provenance.dataset_sha256:
        reasons.append(
            f"dataset SHA-256 mismatch: {baseline.provenance.dataset_id}"
            f"({baseline.provenance.dataset_sha256[:12]}) vs "
            f"{current.provenance.dataset_id}({current.provenance.dataset_sha256[:12]})"
        )
    if baseline.provenance.model_hashes != current.provenance.model_hashes:
        reasons.append("model_hashes mismatch between baseline and current run")
    if baseline.level == "level2_hardware":
        hw_a = baseline.provenance.hardware.fingerprint()
        hw_b = current.provenance.hardware.fingerprint()
        if hw_a != hw_b:
            reasons.append(f"hardware profile mismatch: {hw_a} vs {hw_b}")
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
    """Compare two Benchmark 2.0 reports with comparability & trade-off analysis."""

    comparable, reasons = check_comparability(baseline, current)
    improved: list[MetricComparisonEntry] = []
    regressed: list[MetricComparisonEntry] = []
    unchanged: list[MetricComparisonEntry] = []
    insufficient: list[MetricComparisonEntry] = []

    single_perf = (
        baseline.performance is not None
        and current.performance is not None
        and (baseline.performance.repeat_count < 2 or current.performance.repeat_count < 2)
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
                    note="runs are not comparable (environment/dataset/model mismatch)",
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
        if category == "performance" and single_perf and abs(delta) < tolerance * 2.5:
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
                    note="single-run timing delta within noise margin; repeat_count >= 2 required",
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

    # Detect quality-cost trade-offs
    tradeoffs: list[str] = []
    perf_improved = [e for e in improved if e.category in {"performance", "cost"}]
    quality_or_risk_regressed = [
        e for e in regressed if e.category in {"quality", "risk", "stability"}
    ]
    if perf_improved and quality_or_risk_regressed:
        perf_names = ", ".join(f"{e.section}.{e.metric}" for e in perf_improved)
        qual_names = ", ".join(f"{e.section}.{e.metric}" for e in quality_or_risk_regressed)
        tradeoffs.append(
            f"Speed/cost improved ({perf_names}) at the expense of quality/risk ({qual_names})."
        )

    if current.proofing_risk and current.proofing_risk.risk_gaming_warning:
        tradeoffs.append(current.proofing_risk.risk_gaming_warning)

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
    )


def render_report_markdown(report: BenchmarkV2Report) -> str:
    """Render a unified Markdown dashboard summary for any Benchmark 2.0 tier."""

    p = report.provenance
    hw = p.hardware
    lines: list[str] = [
        f"# ScribeForge Benchmark 2.0 Report (`{report.level}`)",
        "",
        "## Provenance",
        f"- **Run ID**: `{p.run_id}`",
        f"- **Timestamp (UTC)**: `{p.timestamp_utc}`",
        f"- **Git Commit**: `{p.git_commit_sha}`",
        f"- **Software / Python**: `scribeforge {p.software_version}` / `Python {p.python_version}`",
        f"- **Dataset**: `{p.dataset_id}` (`sha256:{p.dataset_sha256[:16]}`)",
        (
            f"- **Hardware**: `{hw.os_platform}` | CPU `{hw.cpu_cores}` cores | "
            f"RAM `{hw.ram_total_gb} GB` | GPU `{hw.gpu_name or 'none'}` ({hw.vram_total_mib or 0} MiB)"
        ),
        "",
    ]

    if report.ocr_accuracy is not None:
        a = report.ocr_accuracy
        lines.extend(
            [
                "## Dimension A — OCR Accuracy",
                "| Metric | Value |",
                "| :--- | :--- |",
                f"| Processing Success Rate | {a.processing_success_rate:.4f} |",
                f"| Text Recognition Accuracy (1 - CER) | {a.text_recognition_accuracy} |",
                f"| Document Structure Accuracy | {a.document_structure_accuracy} |",
                f"| CER | {a.cer} |",
                f"| WER | {a.wer} |",
                f"| Character Omission Rate | {a.char_omission_rate} |",
                f"| Punctuation Error Rate | {a.punctuation_error_rate} |",
                f"| Paragraph Completeness | {a.paragraph_completeness} |",
                f"| Reading Order Accuracy | {a.reading_order_accuracy} |",
                "",
            ]
        )

    if report.structure is not None:
        b = report.structure
        lines.extend(
            [
                "## Dimension B — Document Structure",
                f"- **Overall Structure Accuracy**: `{b.overall_structure_accuracy}`",
                f"- **Evaluated Categories**: `{', '.join(b.evaluated_categories) or 'none'}`",
                f"- Heading F1: `{b.heading_f1}` | Chapter Hierarchy: `{b.chapter_hierarchy_accuracy}` | Paragraph F1: `{b.paragraph_segmentation_f1}`",
                f"- Header/Footer F1: `{b.header_footer_f1}` | Footnote F1: `{b.footnote_f1}` | Table F1: `{b.table_f1}` | Figure F1: `{b.figure_f1}`",
                f"- Cross-Page Paragraph F1: `{b.cross_page_paragraph_f1}` | Multi-Column RO: `{b.multicolumn_reading_order_accuracy}`",
                "",
            ]
        )

    if report.proofing_risk is not None:
        c = report.proofing_risk
        lines.extend(
            [
                "## Dimension C — Proofing & Risk Control",
                f"- Total Pairs: `{c.total_pairs}` | Auto-Accepted: `{c.auto_accepted_pairs}` | Human Review: `{c.human_review_pairs}` | Forbid-Machine: `{c.forbid_machine_accept_pairs}`",
                f"- Auto-Accept Accuracy: `{c.auto_accept_accuracy}` | High-Risk Recall: `{c.high_risk_error_recall}` | False Acceptance Rate: `{c.false_acceptance_rate}`",
                f"- Human Review Ratio: `{c.human_review_ratio}` | Human Reviews / 1k chars: `{c.human_review_per_1k_chars}` | Forbid-Machine Reliability: `{c.forbid_machine_accept_reliability}`",
                "",
            ]
        )
        if c.risk_gaming_warning:
            lines.append(f"- **Warning**: {c.risk_gaming_warning}")
            lines.append("")

    if report.epub_quality is not None:
        d = report.epub_quality
        lines.extend(
            [
                "## Dimension D — EPUB Export Quality",
                f"- EPUBCheck: `{d.epubcheck_status}` (errors={d.epubcheck_errors}, warnings={d.epubcheck_warnings})",
                f"- Structure Valid: `{d.structure_valid}` | Auditor Score: `{d.auditor_score}` | XHTML/CSS Valid: `{d.xhtml_css_valid}`",
                f"- TOC/Chapter Accuracy: `{d.toc_chapter_accuracy}` | Text Consistency: `{d.text_consistency_score}` | Special Char Retention: `{d.special_char_retention_rate}`",
                f"- Footnote Links: `{d.footnote_link_accuracy}` | Image Integrity: `{d.image_integrity_rate}` | Repeatable Export Identical: `{d.repeatable_export_identical}`",
                "",
            ]
        )

    if report.performance is not None:
        e = report.performance
        lines.extend(
            [
                "## Dimension E — Performance & Resources",
                f"- Mode: `{e.run_mode}` (repeats={e.repeat_count}) | Profile: `{e.engine_profile}` | Workers: `{e.workers}`",
                f"- Pages: `{e.pages_processed}` processed / `{e.pages_failed}` failed | Total: `{e.total_elapsed_seconds}s`",
                f"- Cold Start: `{e.cold_start_seconds}s` | Warm P50 / P95 / P99: `{e.warm_page_p50_seconds}s` / `{e.warm_page_p95_seconds}s` / `{e.warm_page_p99_seconds}s`",
                f"- Peak RAM: `{e.peak_ram_gb} GB` | Peak VRAM: `{e.peak_vram_mib} MiB` | Peak GPU Util: `{e.peak_gpu_util_pct}%`",
                f"- Leftover Workers: `{e.leftover_worker_processes}` | Resource Release Verified: `{e.resource_release_verified}`",
                "",
            ]
        )

    if report.stability is not None:
        f = report.stability
        lines.extend(
            [
                "## Dimension F — Stability & Recovery",
                f"- Passed: `{f.passed_count} / {f.total_count}` (`{f.pass_rate:.2%}`)",
                f"- Data Consistency: `{f.data_consistency_verified}` | Idempotency: `{f.idempotency_verified}` | Crash Recovery: `{f.crash_recovery_verified}`",
                "",
            ]
        )
        for name, item in sorted(f.checks.items()):
            lines.append(f"- `{name}`: **{item['status']}** — {item['detail']}")
        lines.append("")

    if report.notes:
        lines.append("## Notes")
        for note in report.notes:
            lines.append(f"- {note}")
        lines.append("")

    return "\n".join(lines)


def render_comparison_markdown(comp: BenchmarkV2Comparison) -> str:
    """Render a Markdown commit-to-commit Benchmark 2.0 comparison dashboard."""

    lines: list[str] = [
        "# ScribeForge Benchmark 2.0 Comparison",
        "",
        f"- **Baseline Commit**: `{comp.baseline_commit}`",
        f"- **Current Commit**: `{comp.current_commit}`",
        f"- **Comparable**: `{comp.comparable}`",
        "",
    ]
    if not comp.comparable:
        lines.append("## Incomparability Reasons")
        for reason in comp.incomparability_reasons:
            lines.append(f"- {reason}")
        lines.append("")

    if comp.quality_cost_tradeoffs:
        lines.append("## Quality-Cost Trade-offs")
        for item in comp.quality_cost_tradeoffs:
            lines.append(f"- {item}")
        lines.append("")

    def _emit_table(title: str, rows: tuple[MetricComparisonEntry, ...]) -> None:
        if not rows:
            return
        lines.append(f"## {title}")
        lines.append("| Metric | Baseline | Current | Delta | Note |")
        lines.append("| :--- | :---: | :---: | :---: | :--- |")
        for r in rows:
            lines.append(
                f"| `{r.section}.{r.metric}` | {r.baseline} | {r.current} | {r.delta} | {r.note} |"
            )
        lines.append("")

    _emit_table("Improved Metrics", comp.improved)
    _emit_table("Regressed Metrics", comp.regressed)
    _emit_table("Insufficient Evidence", comp.insufficient_evidence)
    _emit_table("Unchanged Metrics", comp.unchanged)
    return "\n".join(lines)
