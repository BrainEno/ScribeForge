"""Commercial publishing preflight scorecard and release-gate engine.

Evaluates a digitized book across 6 weighted publishing quality dimensions
(0-100 scale), ranks the highest-risk pages for targeted human review, and
issues a deterministic PASS / PASS_WITH_WARNINGS / BLOCK release gate.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum


class PreflightSeverity(str, Enum):
    """Severity of an individual preflight diagnostic issue."""

    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"


class PreflightGateStatus(str, Enum):
    """Commercial release gate verdict for an ebook build."""

    PASS = "pass"
    PASS_WITH_WARNINGS = "pass_with_warnings"
    BLOCK = "block"


class PreflightDimension(str, Enum):
    """Six core quality dimensions of commercial book digitization."""

    SCAN_IMAGE_QUALITY = "scan_image_quality"
    OCR_CONFIDENCE = "ocr_confidence"
    LAYOUT_READING_ORDER = "layout_reading_order"
    NOISE_HYGIENE = "noise_hygiene"
    STRUCTURE_NAVIGATION = "structure_navigation"
    EXPORT_INTEGRITY = "export_integrity"


_DIMENSION_WEIGHTS: dict[PreflightDimension, float] = {
    PreflightDimension.SCAN_IMAGE_QUALITY: 0.16,
    PreflightDimension.OCR_CONFIDENCE: 0.24,
    PreflightDimension.LAYOUT_READING_ORDER: 0.16,
    PreflightDimension.NOISE_HYGIENE: 0.12,
    PreflightDimension.STRUCTURE_NAVIGATION: 0.18,
    PreflightDimension.EXPORT_INTEGRITY: 0.14,
}


@dataclass(frozen=True)
class PagePreflightMetrics:
    """Per-page quality telemetry aggregated from preprocessing, OCR, and layout."""

    page_number: int
    scan_quality_score: float = 85.0  # 0..100
    ocr_confidence: float = 0.94  # 0..1
    dual_engine_disagreement_rate: float = 0.03  # 0..1
    unresolved_review_items: int = 0
    layout_confidence: float = 0.92  # 0..1
    quarantined_noise_lines: int = 0
    total_lines: int = 25
    is_blank_or_empty: bool = False
    has_severe_skew_or_warp: bool = False
    orphan_footnotes_on_page: int = 0


@dataclass(frozen=True)
class BookMetadataSnapshot:
    """Publication metadata and structural health inputs for preflight."""

    title: str = ""
    author: str = ""
    language: str = ""
    identifier: str = ""
    has_cover_image: bool = False
    chapter_count: int = 0
    empty_chapter_count: int = 0
    toc_entry_count: int = 0
    toc_anomaly_count: int = 0
    footnote_reference_count: int = 0
    footnote_linked_count: int = 0
    unreferenced_footnote_count: int = 0


@dataclass(frozen=True)
class PreflightThresholds:
    """Configurable commercial release gate thresholds."""

    pass_min_score: float = 82.0
    warn_min_score: float = 65.0
    max_unresolved_items_for_pass: int = 0
    max_orphan_footnotes_for_pass: int = 2
    max_priority_pages: int = 12


@dataclass(frozen=True)
class PreflightIssue:
    """Actionable diagnostic finding with remediation guidance."""

    code: str
    severity: PreflightSeverity
    dimension: PreflightDimension
    message: str
    remediation: str
    page_number: int | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "code": self.code,
            "severity": self.severity.value,
            "dimension": self.dimension.value,
            "page_number": self.page_number,
            "message": self.message,
            "remediation": self.remediation,
        }


@dataclass(frozen=True)
class PriorityReviewPage:
    """High-risk page surfaced for focused human proofreading."""

    page_number: int
    risk_score: float  # 0..100 (higher = more urgent)
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "page_number": self.page_number,
            "risk_score": round(self.risk_score, 2),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True)
class DimensionScore:
    """Individual dimension score out of 100 with weight and summary."""

    dimension: PreflightDimension
    score: float
    weight: float
    summary: str

    def to_dict(self) -> dict[str, object]:
        return {
            "dimension": self.dimension.value,
            "score": round(self.score, 2),
            "weight": self.weight,
            "summary": self.summary,
        }


@dataclass(frozen=True)
class BookPreflightReport:
    """Complete commercial publishing preflight report."""

    overall_score: float
    grade: str
    gate_status: PreflightGateStatus
    total_pages: int
    dimension_scores: tuple[DimensionScore, ...]
    issues: tuple[PreflightIssue, ...]
    priority_pages: tuple[PriorityReviewPage, ...]
    passed_checks: tuple[str, ...] = field(default_factory=tuple)

    @property
    def critical_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == PreflightSeverity.CRITICAL)

    @property
    def warning_count(self) -> int:
        return sum(1 for i in self.issues if i.severity == PreflightSeverity.WARNING)

    def to_dict(self) -> dict[str, object]:
        return {
            "overall_score": round(self.overall_score, 2),
            "grade": self.grade,
            "gate_status": self.gate_status.value,
            "total_pages": self.total_pages,
            "critical_count": self.critical_count,
            "warning_count": self.warning_count,
            "dimension_scores": [d.to_dict() for d in self.dimension_scores],
            "issues": [i.to_dict() for i in self.issues],
            "priority_pages": [p.to_dict() for p in self.priority_pages],
            "passed_checks": list(self.passed_checks),
        }

    def to_markdown_report(self) -> str:
        """Render a clean, human-readable Markdown publishing preflight report."""
        lines = [
            "# Commercial Publishing Preflight Report",
            "",
            f"- **Overall Score**: {self.overall_score:.1f} / 100 (Grade **{self.grade}**)",
            f"- **Release Gate**: `{self.gate_status.value.upper()}`",
            f"- **Total Pages**: {self.total_pages}",
            f"- **Issues**: {self.critical_count} critical, {self.warning_count} warnings",
            "",
            "## Dimension Breakdown",
            "",
            "| Dimension | Score | Weight | Summary |",
            "| --- | ---: | ---: | --- |",
        ]
        for dim in self.dimension_scores:
            lines.append(
                f"| {dim.dimension.value} | {dim.score:.1f} | {dim.weight:.0%} | {dim.summary} |"
            )
        if self.priority_pages:
            lines.extend(["", "## Priority Review Pages", ""])
            for pp in self.priority_pages:
                reasons_str = ", ".join(pp.reasons)
                lines.append(
                    f"- **Page {pp.page_number}** (Risk {pp.risk_score:.1f}): {reasons_str}"
                )
        if self.issues:
            lines.extend(["", "## Diagnostic Issues", ""])
            for issue in self.issues:
                pg = f" (p.{issue.page_number})" if issue.page_number is not None else ""
                lines.append(
                    f"- [{issue.severity.value.upper()}] `{issue.code}`{pg}: "
                    f"{issue.message} — *{issue.remediation}*"
                )
        return "\n".join(lines)


def _score_to_grade(score: float) -> str:
    if score >= 95.0:
        return "A+"
    if score >= 88.0:
        return "A"
    if score >= 80.0:
        return "B"
    if score >= 70.0:
        return "C"
    if score >= 58.0:
        return "D"
    return "F"


def _clamp100(val: float) -> float:
    return max(0.0, min(100.0, val))


def _rank_priority_pages(
    pages: Sequence[PagePreflightMetrics],
    max_pages: int,
) -> list[PriorityReviewPage]:
    scored: list[PriorityReviewPage] = []
    for p in pages:
        risk = 0.0
        reasons: list[str] = []
        if p.scan_quality_score < 65.0:
            risk += (65.0 - p.scan_quality_score) * 0.8
            reasons.append(f"low_scan_quality({p.scan_quality_score:.0f})")
        if p.has_severe_skew_or_warp:
            risk += 18.0
            reasons.append("severe_skew_or_spine_warp")
        if p.ocr_confidence < 0.86:
            risk += (0.86 - p.ocr_confidence) * 140.0
            reasons.append(f"low_ocr_conf({p.ocr_confidence:.2f})")
        if p.dual_engine_disagreement_rate > 0.12:
            risk += p.dual_engine_disagreement_rate * 75.0
            reasons.append(f"high_engine_disagreement({p.dual_engine_disagreement_rate:.0%})")
        if p.unresolved_review_items > 0:
            risk += min(35.0, p.unresolved_review_items * 9.0)
            reasons.append(f"unresolved_review({p.unresolved_review_items})")
        if p.layout_confidence < 0.78:
            risk += (0.78 - p.layout_confidence) * 90.0
            reasons.append(f"low_layout_conf({p.layout_confidence:.2f})")
        if p.orphan_footnotes_on_page > 0:
            risk += p.orphan_footnotes_on_page * 8.0
            reasons.append(f"orphan_footnotes({p.orphan_footnotes_on_page})")

        if risk >= 12.0 and reasons:
            scored.append(
                PriorityReviewPage(
                    page_number=p.page_number,
                    risk_score=_clamp100(risk),
                    reasons=tuple(reasons),
                )
            )
    scored.sort(key=lambda item: (-item.risk_score, item.page_number))
    return scored[:max_pages]


def evaluate_book_preflight(
    pages: Sequence[PagePreflightMetrics],
    metadata: BookMetadataSnapshot,
    thresholds: PreflightThresholds | None = None,
) -> BookPreflightReport:
    """Compute a 6-dimension commercial publishing preflight scorecard and release gate."""
    cfg = thresholds or PreflightThresholds()
    issues: list[PreflightIssue] = []
    passed: list[str] = []

    if not pages:
        issues.append(
            PreflightIssue(
                code="NO_PAGES",
                severity=PreflightSeverity.CRITICAL,
                dimension=PreflightDimension.EXPORT_INTEGRITY,
                message="Book contains zero digitized pages.",
                remediation="Run OCR pipeline on at least one source page before exporting.",
            )
        )
        zero_dims = tuple(
            DimensionScore(dim, 0.0, weight, "No pages available")
            for dim, weight in _DIMENSION_WEIGHTS.items()
        )
        return BookPreflightReport(
            overall_score=0.0,
            grade="F",
            gate_status=PreflightGateStatus.BLOCK,
            total_pages=0,
            dimension_scores=zero_dims,
            issues=tuple(issues),
            priority_pages=(),
            passed_checks=(),
        )

    n = len(pages)

    # 1. Scan Image Quality
    mean_scan = sum(p.scan_quality_score for p in pages) / n
    severe_warp_pages = [p.page_number for p in pages if p.has_severe_skew_or_warp]
    low_scan_pages = [p.page_number for p in pages if p.scan_quality_score < 55.0]
    scan_score = _clamp100(mean_scan - 2.5 * len(severe_warp_pages) - 1.5 * len(low_scan_pages))
    if severe_warp_pages:
        issues.append(
            PreflightIssue(
                code="SEVERE_SCAN_DISTORTION",
                severity=PreflightSeverity.WARNING,
                dimension=PreflightDimension.SCAN_IMAGE_QUALITY,
                page_number=severe_warp_pages[0],
                message=f"{len(severe_warp_pages)} page(s) show severe skew or spine curvature.",
                remediation="Enable spine dewarping and Sauvola restoration in Scan Lab.",
            )
        )
    else:
        passed.append("scan_geometry_clean")

    # 2. OCR Confidence & Review Completion
    mean_ocr = sum(p.ocr_confidence for p in pages) / n
    mean_disagree = sum(p.dual_engine_disagreement_rate for p in pages) / n
    total_unresolved = sum(p.unresolved_review_items for p in pages)
    ocr_score = _clamp100(
        mean_ocr * 100.0 - mean_disagree * 45.0 - min(35.0, total_unresolved * 2.5)
    )
    if total_unresolved > cfg.max_unresolved_items_for_pass:
        sev = PreflightSeverity.CRITICAL if total_unresolved >= 10 else PreflightSeverity.WARNING
        issues.append(
            PreflightIssue(
                code="UNRESOLVED_REVIEW_QUEUE",
                severity=sev,
                dimension=PreflightDimension.OCR_CONFIDENCE,
                message=f"{total_unresolved} dual-OCR disagreement item(s) remain unresolved.",
                remediation="Complete or batch-resolve pending items in the Review Queue.",
            )
        )
    else:
        passed.append("review_queue_clear")

    # 3. Layout & Reading Order
    mean_layout = sum(p.layout_confidence for p in pages) / n
    low_layout_pages = [p.page_number for p in pages if p.layout_confidence < 0.72]
    layout_score = _clamp100(mean_layout * 100.0 - 4.0 * len(low_layout_pages))
    if low_layout_pages:
        issues.append(
            PreflightIssue(
                code="LOW_LAYOUT_CONFIDENCE",
                severity=PreflightSeverity.WARNING,
                dimension=PreflightDimension.LAYOUT_READING_ORDER,
                page_number=low_layout_pages[0],
                message=f"{len(low_layout_pages)} page(s) have ambiguous column or reading order.",
                remediation="Inspect reading-order overlays in Layout Structure Inspector.",
            )
        )
    else:
        passed.append("reading_order_consistent")

    # 4. Noise & Furniture Hygiene
    total_lines = max(1, sum(p.total_lines for p in pages))
    total_noise = sum(p.quarantined_noise_lines for p in pages)
    noise_ratio = total_noise / total_lines
    # High noise ratio signals dirty scans or aggressive filtering that warrants a quick audit
    noise_score = _clamp100(98.0 - max(0.0, (noise_ratio - 0.08) * 180.0))
    if noise_ratio > 0.25:
        issues.append(
            PreflightIssue(
                code="HIGH_NOISE_QUARANTINE_RATE",
                severity=PreflightSeverity.WARNING,
                dimension=PreflightDimension.NOISE_HYGIENE,
                message=f"{noise_ratio:.1%} of OCR lines were quarantined as noise.",
                remediation="Spot-check quarantined lines to ensure no body text was captured.",
            )
        )
    else:
        passed.append("noise_quarantine_rate_healthy")

    # 5. Structure & Navigation (TOC + Footnotes)
    fn_rate = (
        (metadata.footnote_linked_count / metadata.footnote_reference_count)
        if metadata.footnote_reference_count > 0
        else 1.0
    )
    orphan_fn = max(0, metadata.footnote_reference_count - metadata.footnote_linked_count)
    struct_score = 100.0
    if metadata.toc_entry_count == 0 and n >= 10:
        struct_score -= 24.0
        issues.append(
            PreflightIssue(
                code="MISSING_TOC_STRUCTURE",
                severity=PreflightSeverity.WARNING,
                dimension=PreflightDimension.STRUCTURE_NAVIGATION,
                message="No chapter or section headings detected for a multi-page book.",
                remediation="Verify heading hierarchy or assign chapter markers in Structure Inspector.",
            )
        )
    if metadata.toc_anomaly_count > 0:
        struct_score -= min(28.0, metadata.toc_anomaly_count * 7.0)
        issues.append(
            PreflightIssue(
                code="TOC_SEQUENCE_ANOMALIES",
                severity=PreflightSeverity.WARNING,
                dimension=PreflightDimension.STRUCTURE_NAVIGATION,
                message=f"{metadata.toc_anomaly_count} TOC numbering or level-jump anomaly(ies) detected.",
                remediation="Review missing or duplicate chapter numbers in the TOC tree.",
            )
        )
    if orphan_fn > cfg.max_orphan_footnotes_for_pass:
        struct_score -= min(30.0, orphan_fn * 4.5)
        issues.append(
            PreflightIssue(
                code="ORPHAN_FOOTNOTE_REFERENCES",
                severity=PreflightSeverity.WARNING,
                dimension=PreflightDimension.STRUCTURE_NAVIGATION,
                message=f"{orphan_fn} inline footnote reference(s) could not be linked to a definition.",
                remediation="Inspect unlinked footnote markers in the Footnote Inspector.",
            )
        )
    struct_score = _clamp100(struct_score - (1.0 - fn_rate) * 20.0)
    if metadata.toc_anomaly_count == 0 and orphan_fn <= cfg.max_orphan_footnotes_for_pass:
        passed.append("toc_and_footnotes_verified")

    # 6. Export & Metadata Integrity
    export_score = 100.0
    if not metadata.title.strip():
        export_score -= 30.0
        issues.append(
            PreflightIssue(
                code="MISSING_BOOK_TITLE",
                severity=PreflightSeverity.CRITICAL,
                dimension=PreflightDimension.EXPORT_INTEGRITY,
                message="Book title metadata is empty.",
                remediation="Set the publication title before commercial EPUB/PDF export.",
            )
        )
    if not metadata.author.strip():
        export_score -= 15.0
        issues.append(
            PreflightIssue(
                code="MISSING_AUTHOR",
                severity=PreflightSeverity.WARNING,
                dimension=PreflightDimension.EXPORT_INTEGRITY,
                message="Author metadata is missing.",
                remediation="Populate author name in Publication Metadata.",
            )
        )
    if not metadata.language.strip():
        export_score -= 15.0
        issues.append(
            PreflightIssue(
                code="MISSING_LANGUAGE_TAG",
                severity=PreflightSeverity.CRITICAL,
                dimension=PreflightDimension.EXPORT_INTEGRITY,
                message="BCP-47 language tag (e.g. zh-Hans, en) is required for EPUB 3.",
                remediation="Set the primary book language in Publication Metadata.",
            )
        )
    if not metadata.has_cover_image:
        export_score -= 10.0
        issues.append(
            PreflightIssue(
                code="MISSING_COVER_IMAGE",
                severity=PreflightSeverity.INFO,
                dimension=PreflightDimension.EXPORT_INTEGRITY,
                message="No cover image configured for ebook package.",
                remediation="Attach a high-resolution cover image for store-ready distribution.",
            )
        )
    if metadata.empty_chapter_count > 0:
        export_score -= min(25.0, metadata.empty_chapter_count * 10.0)
        issues.append(
            PreflightIssue(
                code="EMPTY_CHAPTERS",
                severity=PreflightSeverity.CRITICAL,
                dimension=PreflightDimension.EXPORT_INTEGRITY,
                message=f"{metadata.empty_chapter_count} chapter(s) contain no body text.",
                remediation="Remove or merge empty chapter splits before export.",
            )
        )
    export_score = _clamp100(export_score)
    if metadata.title.strip() and metadata.language.strip() and metadata.empty_chapter_count == 0:
        passed.append("epub3_metadata_valid")

    dim_scores = (
        DimensionScore(
            PreflightDimension.SCAN_IMAGE_QUALITY,
            scan_score,
            _DIMENSION_WEIGHTS[PreflightDimension.SCAN_IMAGE_QUALITY],
            f"Mean scan quality {mean_scan:.1f}/100 ({len(severe_warp_pages)} distorted)",
        ),
        DimensionScore(
            PreflightDimension.OCR_CONFIDENCE,
            ocr_score,
            _DIMENSION_WEIGHTS[PreflightDimension.OCR_CONFIDENCE],
            f"Mean OCR {mean_ocr:.1%}, {total_unresolved} unresolved review item(s)",
        ),
        DimensionScore(
            PreflightDimension.LAYOUT_READING_ORDER,
            layout_score,
            _DIMENSION_WEIGHTS[PreflightDimension.LAYOUT_READING_ORDER],
            f"Mean layout confidence {mean_layout:.1%} ({len(low_layout_pages)} flagged)",
        ),
        DimensionScore(
            PreflightDimension.NOISE_HYGIENE,
            noise_score,
            _DIMENSION_WEIGHTS[PreflightDimension.NOISE_HYGIENE],
            f"{total_noise}/{total_lines} lines quarantined ({noise_ratio:.1%})",
        ),
        DimensionScore(
            PreflightDimension.STRUCTURE_NAVIGATION,
            struct_score,
            _DIMENSION_WEIGHTS[PreflightDimension.STRUCTURE_NAVIGATION],
            f"{metadata.toc_entry_count} TOC entries, {fn_rate:.0%} footnotes linked",
        ),
        DimensionScore(
            PreflightDimension.EXPORT_INTEGRITY,
            export_score,
            _DIMENSION_WEIGHTS[PreflightDimension.EXPORT_INTEGRITY],
            f"Title={'yes' if metadata.title.strip() else 'no'}, "
            f"Lang={metadata.language or 'missing'}, Cover={'yes' if metadata.has_cover_image else 'no'}",
        ),
    )

    overall = sum(d.score * d.weight for d in dim_scores)
    has_critical = any(i.severity == PreflightSeverity.CRITICAL for i in issues)
    has_warning = any(i.severity == PreflightSeverity.WARNING for i in issues)

    if has_critical or overall < cfg.warn_min_score:
        gate = PreflightGateStatus.BLOCK
    elif has_warning or overall < cfg.pass_min_score:
        gate = PreflightGateStatus.PASS_WITH_WARNINGS
    else:
        gate = PreflightGateStatus.PASS

    priority = _rank_priority_pages(pages, cfg.max_priority_pages)

    return BookPreflightReport(
        overall_score=round(overall, 2),
        grade=_score_to_grade(overall),
        gate_status=gate,
        total_pages=n,
        dimension_scores=dim_scores,
        issues=tuple(issues),
        priority_pages=tuple(priority),
        passed_checks=tuple(passed),
    )
