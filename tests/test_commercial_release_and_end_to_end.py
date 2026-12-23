"""End-to-end commercial book publishing workflow & release bundle tests."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET

import pytest

from scribeforge.domain.book_citation_and_bibliography import (
    CitationStyle,
    cross_check_citations,
    export_bibliography,
)
from scribeforge.domain.book_release_bundle_builder import (
    ArtifactFormat,
    BookReleaseMetadata,
    build_release_bundle_manifest,
    generate_onix3_xml,
    hash_bytes_artifact,
)
from scribeforge.domain.document_diff_and_qa_signoff import (
    QaGateInput,
    QaRole,
    ReleaseGateStatus,
    RoleSignoff,
    build_revision_diff_report,
    evaluate_qa_signoff,
)
from scribeforge.domain.epub_print_css_optimizer import (
    PrintCssConfig,
    TrimSizePreset,
    WritingDirection,
    audit_stylesheet,
    compile_commercial_stylesheet,
)
from scribeforge.domain.ocr_engine_fusion_arbitrator import (
    ArbitrationOutcome,
    EngineCandidate,
    arbitrate_page,
)
from scribeforge.domain.ocr_post_correction_lexicon import (
    LexiconConfig,
    VariantPolicy,
    run_book_lexicon_audit,
)
from scribeforge.domain.publishing_style_validator import (
    ChapterDocument,
    validate_publishing_style,
)
from scribeforge.domain.scan_batch_triage import (
    PageScanTelemetry,
    TriageLane,
    plan_scan_batch_triage,
)


@pytest.mark.parametrize("trim", list(TrimSizePreset))
def test_compile_commercial_stylesheet_all_trims_and_audit(trim: TrimSizePreset) -> None:
    cfg = PrintCssConfig(
        book_title='民国旧籍"校注"本',
        trim_size=trim,
        writing_direction=(
            WritingDirection.VERTICAL_RL
            if trim == TrimSizePreset.POCKET
            else WritingDirection.HORIZONTAL_TB
        ),
    )
    css = compile_commercial_stylesheet(cfg)
    assert "@page" in css
    assert "@page :first" in css
    audit = audit_stylesheet(css)
    assert audit.is_compliant is True
    assert audit.has_paged_media is True
    assert audit.has_dark_mode is True
    assert audit.has_eink_overrides is True
    assert audit.warnings == ()


def test_audit_stylesheet_flags_disallowed_and_oversized() -> None:
    bad_css = "body { position: fixed; color: red !important; }"
    audit = audit_stylesheet(bad_css, max_bytes=20)
    assert audit.is_compliant is False
    assert len(audit.warnings) >= 3


def test_release_bundle_manifest_and_onix3_xml() -> None:
    meta = BookReleaseMetadata(
        title="古籍数字化实践指南",
        subtitle="从扫描修复到商业出版",
        authors=("张明", "李华"),
        publisher="ScribeForge Press",
        language_iso639="zh",
        isbn13="978-7-101-00303-1",
        description="一部面向商业出版的旧书数字化全流程指南。",
    )
    epub_art = hash_bytes_artifact(
        format_kind=ArtifactFormat.EPUB3,
        filename="guide.epub",
        payload=b"PK\x03\x04mock-epub-content",
        target_stores=("Apple Books", "Kobo", "WeChat Read"),
    )
    pdf_art = hash_bytes_artifact(
        format_kind=ArtifactFormat.PDF_PRINT,
        filename="guide_print.pdf",
        payload=b"%PDF-1.7 mock print pdf",
        target_stores=("IngramSpark",),
    )
    manifest = build_release_bundle_manifest(
        metadata=meta,
        artifacts=[pdf_art, epub_art],
        preflight_score=95.0,
        qa_certificate_sha256="f" * 64,
    )
    parsed_json = json.loads(manifest.to_json())
    assert parsed_json["isbn13"] == "978-7-101-00303-1"
    assert len(parsed_json["artifacts"]) == 2
    assert parsed_json["artifacts"][0]["format"] == "epub3"
    assert "商业发行包清单" in manifest.to_markdown()

    onix_xml = generate_onix3_xml(meta)
    tree = ET.fromstring(onix_xml)
    assert tree.tag == "ONIXMessage"
    assert tree.attrib["release"] == "3.0"
    id_val = tree.find(".//ProductIdentifier/IDValue")
    assert id_val is not None and id_val.text == "9787101003031"


def test_end_to_end_commercial_digitization_pipeline_workflow() -> None:
    """Exercise the complete commercial workflow from scan triage to release bundle."""
    # Step 1: Batch scan triage across a 5-page sample book
    telemetry = [
        PageScanTelemetry(1, 2400, 3400, 300, 0.2, 0.90, 0.88, 0.04, 0.02, detected_folio="1"),
        PageScanTelemetry(2, 2400, 3400, 300, 0.3, 0.88, 0.85, 0.06, 0.04, detected_folio="2"),
        PageScanTelemetry(
            3,
            4800,
            3400,
            300,
            3.8,
            0.80,
            0.75,
            0.55,
            0.45,
            is_two_page_spread=True,
            detected_folio="3",
        ),
        PageScanTelemetry(4, 2400, 3400, 300, 0.1, 0.92, 0.90, 0.03, 0.02, detected_folio="4"),
        PageScanTelemetry(5, 2400, 3400, 300, 0.2, 0.89, 0.87, 0.05, 0.03, detected_folio="5"),
    ]
    triage = plan_scan_batch_triage(telemetry)
    assert triage.lane_counts[TriageLane.HEAVY_RESTORATION.value] == 1
    assert triage.anomalies == ()

    # Step 2: Dual-engine OCR arbitration
    fusion = arbitrate_page(
        1,
        [
            [
                EngineCandidate("paddle", "第一章 导论", 0.96),
                EngineCandidate("surya", "第一章 导论", 0.94),
            ],
            [
                EngineCandidate("paddle", "他己经完成了自已的《古籍校注》研究[1]。", 0.93),
                EngineCandidate("surya", "他己经完成了自已的《古籍校注》研究[1]。", 0.91),
            ],
        ],
    )
    assert fusion.auto_accepted == 2
    assert all(d.outcome == ArbitrationOutcome.AUTO_ACCEPT for d in fusion.decisions)

    # Step 3: Post-OCR lexicon correction
    raw_pages = {
        1: "\n".join(d.selected_text for d in fusion.decisions),
        2: "第二章 文献考证\n\n末来的研究仍需深入[1]，详见第1章。",
    }
    lex_report = run_book_lexicon_audit(
        raw_pages, config=LexiconConfig(variant_policy=VariantPolicy.PRESERVE)
    )
    proofed_pages = {p.page_number: p.corrected_text for p in lex_report.pages}
    assert "已经完成了自己" in proofed_pages[1]
    assert "未来的研究" in proofed_pages[2]

    # Step 4: Citation cross-check & BibTeX export
    bib_lines = ["[1] 王力. 汉语史稿[M]. 北京: 中华书局, 1980: 120-135."]
    bib_report = cross_check_citations(proofed_pages, bib_lines)
    assert bib_report.link_rate == 1.0
    assert bib_report.orphan_citations == ()
    assert "@book{" in export_bibliography(bib_report.entries, CitationStyle.BIBTEX)

    # Step 5: Publishing style & accessibility validation
    chapters = [
        ChapterDocument(1, "导论", f"# 第一章 导论\n\n{proofed_pages[1]}"),
        ChapterDocument(2, "文献考证", f"# 第二章 文献考证\n\n{proofed_pages[2]}"),
    ]
    style_report = validate_publishing_style(chapters)
    assert style_report.is_publishable is True

    # Step 6: Revision diff & 4-role commercial QA sign-off
    diff_report = build_revision_diff_report(raw_pages, proofed_pages)
    assert diff_report.overall_edit_rate > 0.0
    cert = evaluate_qa_signoff(
        book_title="古籍校注研究",
        manuscript_sha256=diff_report.manuscript_sha256,
        gate_input=QaGateInput(
            preflight_score=96.0,
            epub_critical_errors=0,
            unresolved_footnotes=0,
            unreviewed_noise_items=0,
            distribution_blockers=0,
            overall_edit_rate=diff_report.overall_edit_rate,
        ),
        role_signoffs=(
            RoleSignoff(QaRole.SCAN_OPERATOR, "OpA", True),
            RoleSignoff(QaRole.COPY_EDITOR, "EdB", True),
            RoleSignoff(QaRole.TYPESETTER, "TypeC", True),
            RoleSignoff(QaRole.PUBLISHER_QA, "QaD", True),
        ),
    )
    assert cert.gate_status == ReleaseGateStatus.APPROVED
    assert cert.verify_integrity() is True

    # Step 7: Compile commercial stylesheet & build release bundle
    css = compile_commercial_stylesheet(PrintCssConfig(book_title="古籍校注研究"))
    assert audit_stylesheet(css).is_compliant is True
    bundle = build_release_bundle_manifest(
        metadata=BookReleaseMetadata(
            title="古籍校注研究",
            subtitle="",
            authors=("王力",),
            publisher="ScribeForge Press",
            language_iso639="zh",
            isbn13="978-7-101-00303-1",
        ),
        artifacts=[
            hash_bytes_artifact(
                format_kind=ArtifactFormat.EPUB3,
                filename="study.epub",
                payload=css.encode("utf-8"),
                target_stores=("Apple Books",),
            )
        ],
        preflight_score=96.0,
        qa_certificate_sha256=cert.certificate_sha256,
    )
    assert len(bundle.bundle_sha256) == 64
