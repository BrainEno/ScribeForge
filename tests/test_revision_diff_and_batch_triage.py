"""Comprehensive tests for revision diffing, QA sign-off, and batch scan triage."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from scribeforge.domain.document_diff_and_qa_signoff import (
    QaGateInput,
    QaRole,
    ReleaseGateStatus,
    RoleSignoff,
    build_revision_diff_report,
    compute_page_diff,
    evaluate_qa_signoff,
)
from scribeforge.domain.scan_batch_triage import (
    PageScanTelemetry,
    SequenceAnomalyKind,
    TriageLane,
    classify_page_lane,
    detect_sequence_anomalies,
    parse_roman_numeral,
    plan_scan_batch_triage,
)


def test_compute_page_diff_identical_and_edited() -> None:
    same = compute_page_diff(1, "第一章 序言\n正文内容。", "第一章 序言\n正文内容。")
    assert same.edit_rate == 0.0
    assert same.changed_lines == 0
    assert same.unified_hunks == ()

    edited = compute_page_diff(2, "他己经来到北平。\n末来可期。", "他已经来到北京。\n未来可期。")
    assert edited.replaced_chars == 3
    assert edited.edit_rate > 0.1
    assert edited.changed_lines == 4
    assert any(line.startswith("-他己经") for line in edited.unified_hunks)


def test_build_revision_diff_report_hotspots_and_digest() -> None:
    raw = {
        1: "第一页完全准确没有错误。",
        2: "第二页有大量误识字符需要全部重写修改。",
        3: "第三页只有一处错别字己经。",
    }
    proofed = {
        1: "第一页完全准确没有错误。",
        2: "第二页经过精校后文字焕然一新且完整准确。",
        3: "第三页只有一处错别字已经。",
    }
    report = build_revision_diff_report(raw, proofed, hotspot_threshold=0.05)
    assert len(report.pages) == 3
    assert report.hotspot_pages[0] == 2
    assert len(report.manuscript_sha256) == 64
    md = report.to_markdown()
    assert "编校修订差异报告" in md
    assert "P.2" in md


def _all_signed() -> tuple[RoleSignoff, ...]:
    return (
        RoleSignoff(QaRole.SCAN_OPERATOR, "Alice", True, "扫描质检通过"),
        RoleSignoff(QaRole.COPY_EDITOR, "Bob", True, "三校完成"),
        RoleSignoff(QaRole.TYPESETTER, "Carol", True, "版式复核通过"),
        RoleSignoff(QaRole.PUBLISHER_QA, "Dave", True, "准予发行"),
    )


def test_qa_signoff_approved_conditional_blocked_and_tamper_detection() -> None:
    approved = evaluate_qa_signoff(
        book_title="古典诗话校注",
        manuscript_sha256="a" * 64,
        gate_input=QaGateInput(
            preflight_score=94.5,
            epub_critical_errors=0,
            unresolved_footnotes=0,
            unreviewed_noise_items=0,
            distribution_blockers=0,
            overall_edit_rate=0.04,
        ),
        role_signoffs=_all_signed(),
    )
    assert approved.gate_status == ReleaseGateStatus.APPROVED
    assert approved.verify_integrity() is True
    assert json.loads(approved.to_json())["gate_status"] == "approved"
    assert "APPROVED" in approved.to_markdown()

    tampered = replace(approved, book_title="被篡改书名")
    assert tampered.verify_integrity() is False

    conditional = evaluate_qa_signoff(
        book_title="古典诗话校注",
        manuscript_sha256="b" * 64,
        gate_input=QaGateInput(
            preflight_score=88.0,
            epub_critical_errors=0,
            unresolved_footnotes=2,
            unreviewed_noise_items=5,
            distribution_blockers=0,
            overall_edit_rate=0.30,
        ),
        role_signoffs=_all_signed(),
    )
    assert conditional.gate_status == ReleaseGateStatus.CONDITIONAL
    assert len(conditional.warnings) == 3

    blocked = evaluate_qa_signoff(
        book_title="古典诗话校注",
        manuscript_sha256="c" * 64,
        gate_input=QaGateInput(
            preflight_score=72.0,
            epub_critical_errors=2,
            unresolved_footnotes=0,
            unreviewed_noise_items=0,
            distribution_blockers=1,
            overall_edit_rate=0.05,
        ),
        role_signoffs=_all_signed()[:2],
    )
    assert blocked.gate_status == ReleaseGateStatus.BLOCKED
    assert len(blocked.blocking_reasons) == 4
    assert "阻断项" in blocked.to_markdown()


@pytest.mark.parametrize(
    ("token", "expected"),
    [("i", 1), ("iv", 4), ("IX", 9), ("xiv", 14), ("xl", 40), ("", None), ("abc", None)],
)
def test_parse_roman_numeral(token: str, expected: int | None) -> None:
    assert parse_roman_numeral(token) == expected


def _make_telemetry(
    idx: int,
    *,
    w: int = 2400,
    h: int = 3400,
    dpi: int = 300,
    skew: float = 0.2,
    blur: float = 0.88,
    contrast: float = 0.85,
    bleed: float = 0.05,
    curl: float = 0.05,
    spread: bool = False,
    folio: str | None = None,
    ocr_conf: float | None = 0.95,
) -> PageScanTelemetry:
    return PageScanTelemetry(
        scan_index=idx,
        width_px=w,
        height_px=h,
        dpi=dpi,
        skew_deg=skew,
        blur_score=blur,
        contrast_score=contrast,
        bleed_through_score=bleed,
        curl_severity=curl,
        is_two_page_spread=spread,
        detected_folio=folio,
        ocr_confidence=ocr_conf,
    )


def test_classify_page_lane_all_four_lanes() -> None:
    fast = classify_page_lane(_make_telemetry(1))
    assert fast.lane == TriageLane.FAST_TRACK

    std = classify_page_lane(_make_telemetry(2, skew=1.4, contrast=0.65))
    assert std.lane == TriageLane.STANDARD

    heavy = classify_page_lane(_make_telemetry(3, spread=True, bleed=0.62, curl=0.55, skew=4.1))
    assert heavy.lane == TriageLane.HEAVY_RESTORATION
    assert len(heavy.reasons) == 4

    esc = classify_page_lane(_make_telemetry(4, w=300, blur=0.15, contrast=0.12, ocr_conf=0.35))
    assert esc.lane == TriageLane.MANUAL_ESCALATION
    assert len(esc.reasons) == 4


def test_detect_sequence_anomalies_and_large_volume_triage() -> None:
    pages = [
        _make_telemetry(1, folio="i"),
        _make_telemetry(2, folio="iii"),  # Roman gap ii
        _make_telemetry(3, folio="1"),
        _make_telemetry(4, folio="2"),
        _make_telemetry(5, folio="5"),  # Missing 3-4
        _make_telemetry(6, folio="5"),  # Duplicate 5
        _make_telemetry(7, folio="4"),  # Out of order
        _make_telemetry(8, folio="6", dpi=150),  # DPI drift
        _make_telemetry(9, folio="7", w=4200, h=3400),  # Aspect ratio shift
    ]
    anomalies = detect_sequence_anomalies(pages)
    kinds = {a.kind for a in anomalies}
    assert SequenceAnomalyKind.MISSING_PAGE_NUMBERS in kinds
    assert SequenceAnomalyKind.DUPLICATE_PAGE_NUMBER in kinds
    assert SequenceAnomalyKind.OUT_OF_ORDER_PAGE in kinds
    assert SequenceAnomalyKind.DPI_DRIFT in kinds
    assert SequenceAnomalyKind.ASPECT_RATIO_SHIFT in kinds
    assert detect_sequence_anomalies([]) == ()

    # 300-page volume worker scaling
    large_book = [
        _make_telemetry(
            i,
            folio=str(i),
            bleed=0.6 if i % 25 == 0 else 0.05,
            blur=0.15 if i == 150 else 0.88,
        )
        for i in range(1, 301)
    ]
    plan = plan_scan_batch_triage(large_book, max_workers=8)
    assert plan.recommended_workers == 8
    assert plan.priority_escalation_indices == (150,)
    assert plan.lane_counts[TriageLane.HEAVY_RESTORATION.value] == 11
    assert plan.estimated_wall_seconds < plan.estimated_total_seconds
    assert "大部头扫描件批量分诊与调度计划" in plan.to_markdown()
