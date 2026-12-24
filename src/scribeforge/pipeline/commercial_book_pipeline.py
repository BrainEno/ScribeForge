"""End-to-end commercial book digitization orchestration pipeline.

Integrates all commercial-grade modules into one cohesive, deterministic workflow:
1. Scan quality & spread/curvature telemetry -> automatic restoration profile selection
2. Quarantine-only OCR noise filtering with immutable audit trail
3. Recursive XY-Cut multi-column / vertical-CJK / bilingual reading order analysis
4. Cross-page footnote linking & EPUB 3 / Markdown rendering
5. Geometry-based OCR table recovery
6. Multi-level hierarchical TOC tree with sequence anomaly detection
7. Cross-page EN de-hyphenation & CJK sentence continuity repair
8. Batch proofreading OCR confusion & CJK punctuation audit
9. 6-dimension commercial publishing preflight scorecard & release gate
10. Commercial EPUB 3 / HTML5 theme stylesheet compilation
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from scribeforge.domain.batch_proofing_engine import (
    BookProofingAudit,
    scan_book_for_proofing_suggestions,
)
from scribeforge.domain.book_preflight import (
    BookMetadataSnapshot,
    BookPreflightReport,
    PagePreflightMetrics,
    evaluate_book_preflight,
)
from scribeforge.domain.book_structure_recovery import (
    BookTocTree,
    CrossPageBoundary,
    CrossPageRepairResult,
    HeadingCandidate,
    build_hierarchical_toc,
    repair_cross_page_boundary,
)
from scribeforge.domain.footnote_linker import (
    FootnoteLinkReport,
    PageTextLine,
    link_book_footnotes,
)
from scribeforge.domain.layout_reading_order import (
    BookLayoutConsistencyReport,
    LayoutBlock,
    PageLayoutAnalysis,
    analyze_book_layout_consistency,
    analyze_page_reading_order,
)
from scribeforge.domain.noise_filter import (
    NoiseFilterConfig,
    NoiseFilterResult,
    OCRLineRecord,
    filter_ocr_noise,
)
from scribeforge.domain.publishing_themes import (
    PublishingTheme,
    build_theme_stylesheet,
    get_publishing_theme,
)
from scribeforge.domain.scan_pipeline_profiles import (
    ProfileRecommendation,
    ScanSampleTelemetry,
    recommend_restoration_profile,
)


@dataclass(frozen=True)
class PageDigitizationInput:
    """Structured OCR & scan telemetry input for a single page."""

    page_number: int
    page_width: float
    page_height: float
    blocks: tuple[LayoutBlock, ...]
    scan_quality_score: float = 85.0
    dual_engine_disagreement_rate: float = 0.02
    unresolved_review_items: int = 0
    has_severe_skew_or_warp: bool = False
    is_two_page_spread: bool = False
    is_yellowed: bool = False
    has_stamp: bool = False
    has_bleed_through: bool = False


@dataclass(frozen=True)
class CommercialBookPipelineResult:
    """Complete commercial digitization analysis and publishing readiness package."""

    recommended_profile: ProfileRecommendation
    noise_result: NoiseFilterResult
    page_layouts: tuple[PageLayoutAnalysis, ...]
    layout_consistency: BookLayoutConsistencyReport
    footnote_report: FootnoteLinkReport
    toc_tree: BookTocTree
    cross_page_repairs: tuple[CrossPageRepairResult, ...]
    proofing_audit: BookProofingAudit
    preflight_report: BookPreflightReport
    selected_theme: PublishingTheme
    compiled_css: str

    def to_executive_summary(self) -> dict[str, object]:
        return {
            "recommended_profile_id": self.recommended_profile.profile.profile_id,
            "selected_theme_id": self.selected_theme.theme_id,
            "total_pages": len(self.page_layouts),
            "dominant_direction": self.layout_consistency.dominant_direction.value,
            "dominant_columns": self.layout_consistency.dominant_column_count,
            "quarantined_noise_lines": len(self.noise_result.quarantined),
            "toc_entries": len(self.toc_tree.entries),
            "toc_anomalies": len(self.toc_tree.anomalies),
            "footnotes_linked": len(self.footnote_report.links),
            "footnotes_stitched_across_pages": self.footnote_report.stitched_count,
            "cross_page_merges": sum(1 for r in self.cross_page_repairs if r.should_merge),
            "proofing_suggestions": len(self.proofing_audit.suggestions),
            "preflight_score": self.preflight_report.overall_score,
            "preflight_grade": self.preflight_report.grade,
            "preflight_gate": self.preflight_report.gate_status.value,
        }


def run_commercial_book_pipeline(
    pages: Sequence[PageDigitizationInput],
    *,
    title: str,
    author: str = "",
    language: str = "zh-Hans",
    has_cover_image: bool = False,
    theme_id: str | None = None,
    noise_config: NoiseFilterConfig | None = None,
) -> CommercialBookPipelineResult:
    """Execute the full commercial digitization analysis pipeline across all book pages."""
    ordered_pages = sorted(pages, key=lambda p: p.page_number)

    # 1. Convert all blocks into OCRLineRecords for cross-page quarantine-only noise filtering
    all_ocr_lines: list[OCRLineRecord] = []
    for page in ordered_pages:
        for idx, blk in enumerate(page.blocks):
            all_ocr_lines.append(
                OCRLineRecord(
                    page_number=page.page_number,
                    line_index=idx,
                    text=blk.text,
                    bbox=blk.bbox,
                    confidence=blk.confidence,
                    page_width=page.page_width,
                    page_height=page.page_height,
                )
            )
    noise_result = filter_ocr_noise(all_ocr_lines, config=noise_config)
    quarantined_keys = {(c.page_number, c.line_index) for c in noise_result.quarantined}

    # 2. Run XY-Cut reading order per page on clean non-quarantined blocks
    page_layouts: list[PageLayoutAnalysis] = []
    all_page_text_lines: list[PageTextLine] = []
    heading_candidates: list[HeadingCandidate] = []
    proofing_pages: dict[int, list[str]] = {}
    page_first_last_text: dict[int, tuple[str, str]] = {}

    for page in ordered_pages:
        clean_blocks = [
            blk
            for idx, blk in enumerate(page.blocks)
            if (page.page_number, idx) not in quarantined_keys
        ]
        layout = analyze_page_reading_order(
            clean_blocks,
            page_number=page.page_number,
            page_width=page.page_width,
            page_height=page.page_height,
        )
        page_layouts.append(layout)

        ordered_texts: list[str] = []
        for ord_idx, blk in enumerate(layout.ordered_blocks):
            txt = blk.text.strip()
            if not txt:
                continue
            ordered_texts.append(txt)
            all_page_text_lines.append(
                PageTextLine(
                    page_number=page.page_number,
                    line_index=ord_idx,
                    text=txt,
                    y0=blk.y0,
                    y1=blk.y1,
                    x0=blk.x0,
                    x1=blk.x1,
                    font_size=blk.font_size,
                    page_height=page.page_height,
                    is_footnote_zone_hint=(blk.kind_hint == "footnote"),
                )
            )
            if blk.kind_hint in {"heading", "title"} or blk.font_size >= 16.0:
                heading_candidates.append(
                    HeadingCandidate(
                        page_number=page.page_number,
                        text=txt,
                        font_size=blk.font_size,
                        block_id=blk.block_id,
                    )
                )
        proofing_pages[page.page_number] = ordered_texts
        body_texts = [
            blk.text.strip()
            for blk in layout.ordered_blocks
            if blk.text.strip() and blk.kind_hint not in {"footnote", "footer", "header"}
        ]
        if body_texts:
            page_first_last_text[page.page_number] = (body_texts[0], body_texts[-1])

    layout_consistency = analyze_book_layout_consistency(page_layouts)
    footnote_report = link_book_footnotes(all_page_text_lines)
    toc_tree = build_hierarchical_toc(heading_candidates)
    proofing_audit = scan_book_for_proofing_suggestions(proofing_pages)

    # 3. Cross-page continuity repair across consecutive pages
    repairs: list[CrossPageRepairResult] = []
    for idx in range(len(ordered_pages) - 1):
        p_left = ordered_pages[idx].page_number
        p_right = ordered_pages[idx + 1].page_number
        if p_left in page_first_last_text and p_right in page_first_last_text:
            left_last = page_first_last_text[p_left][1]
            right_first = page_first_last_text[p_right][0]
            repairs.append(
                repair_cross_page_boundary(
                    CrossPageBoundary(
                        left_page=p_left,
                        right_page=p_right,
                        left_text=left_last,
                        right_text=right_first,
                    )
                )
            )

    # 4. Telemetry -> automatic restoration profile & theme recommendation
    n = max(1, len(ordered_pages))
    telemetry = ScanSampleTelemetry(
        mean_quality_score=sum(p.scan_quality_score for p in ordered_pages) / n,
        spread_page_ratio=sum(1 for p in ordered_pages if p.is_two_page_spread) / n,
        curved_page_ratio=sum(1 for p in ordered_pages if p.has_severe_skew_or_warp) / n,
        yellowed_page_ratio=sum(1 for p in ordered_pages if p.is_yellowed) / n,
        stamp_detected_ratio=sum(1 for p in ordered_pages if p.has_stamp) / n,
        bleed_through_ratio=sum(1 for p in ordered_pages if p.has_bleed_through) / n,
        vertical_cjk_ratio=len(layout_consistency.vertical_pages) / n,
        multi_column_ratio=len(layout_consistency.multi_column_pages) / n,
        bilingual_page_ratio=len(layout_consistency.bilingual_pages) / n,
    )
    recommended_profile = recommend_restoration_profile(telemetry)
    chosen_theme_id = theme_id or recommended_profile.profile.recommended_theme_id
    selected_theme = get_publishing_theme(chosen_theme_id)
    compiled_css = build_theme_stylesheet(selected_theme.theme_id)

    # 5. Commercial 6-dimension publishing preflight
    quarantined_by_page: dict[int, int] = {}
    for q in noise_result.quarantined:
        quarantined_by_page[q.page_number] = quarantined_by_page.get(q.page_number, 0) + 1
    orphan_by_page: dict[int, int] = {}
    for orph in footnote_report.orphan_references:
        orphan_by_page[orph.page_number] = orphan_by_page.get(orph.page_number, 0) + 1

    layout_by_page = {pa.page_number: pa for pa in page_layouts}
    preflight_pages: list[PagePreflightMetrics] = []
    for page in ordered_pages:
        confs = [b.confidence for b in page.blocks]
        mean_ocr_conf = (sum(confs) / len(confs)) if confs else 1.0
        pa = layout_by_page[page.page_number]
        preflight_pages.append(
            PagePreflightMetrics(
                page_number=page.page_number,
                scan_quality_score=page.scan_quality_score,
                ocr_confidence=mean_ocr_conf,
                dual_engine_disagreement_rate=page.dual_engine_disagreement_rate,
                unresolved_review_items=page.unresolved_review_items,
                layout_confidence=pa.confidence,
                quarantined_noise_lines=quarantined_by_page.get(page.page_number, 0),
                total_lines=max(1, len(page.blocks)),
                is_blank_or_empty=(len(page.blocks) == 0),
                has_severe_skew_or_warp=page.has_severe_skew_or_warp,
                orphan_footnotes_on_page=orphan_by_page.get(page.page_number, 0),
            )
        )

    metadata = BookMetadataSnapshot(
        title=title,
        author=author,
        language=language,
        has_cover_image=has_cover_image,
        chapter_count=len(toc_tree.entries),
        toc_entry_count=len(toc_tree.entries),
        toc_anomaly_count=len(toc_tree.anomalies),
        footnote_reference_count=len(footnote_report.references),
        footnote_linked_count=len(footnote_report.links),
        unreferenced_footnote_count=len(footnote_report.unreferenced_definitions),
    )
    preflight_report = evaluate_book_preflight(preflight_pages, metadata)

    return CommercialBookPipelineResult(
        recommended_profile=recommended_profile,
        noise_result=noise_result,
        page_layouts=tuple(page_layouts),
        layout_consistency=layout_consistency,
        footnote_report=footnote_report,
        toc_tree=toc_tree,
        cross_page_repairs=tuple(repairs),
        proofing_audit=proofing_audit,
        preflight_report=preflight_report,
        selected_theme=selected_theme,
        compiled_css=compiled_css,
    )


# Re-export 12-stage stateful commercial workflow & SQLite project bridge
from scribeforge.pipeline.staged_commercial_workflow import (  # noqa: F401
    PageProcessingRecord,
    PipelineStageName,
    StagedCommercialWorkflowResult,
    StagedWorkflowConfig,
    StageExecutionRecord,
    StageStatus,
    apply_project_proofing_decision,
    build_project_studio_snapshot,
    run_scan_restore_preview,
    run_staged_commercial_workflow,
)
