"""Comprehensive tests for recursive XY-Cut reading order and quarantine-only noise filtering."""

from __future__ import annotations

import pytest

from scribeforge.domain.layout_reading_order import (
    LayoutBlock,
    LayoutZoneKind,
    WritingDirection,
    XYCutConfig,
    analyze_book_layout_consistency,
    analyze_page_reading_order,
    classify_script,
    detect_writing_direction,
    find_horizontal_cuts,
    find_vertical_cuts,
)
from scribeforge.domain.noise_filter import (
    NoiseAction,
    NoiseCategory,
    NoiseFilterConfig,
    OCRLineRecord,
    filter_ocr_noise,
)

# ---------------------------------------------------------------------------
# Recursive XY-Cut Reading Order Tests
# ---------------------------------------------------------------------------


def test_single_column_linear_order() -> None:
    blocks = [
        LayoutBlock("b3", (100, 500, 900, 560), "Third paragraph."),
        LayoutBlock("b1", (100, 120, 900, 180), "First paragraph."),
        LayoutBlock("b2", (100, 300, 900, 360), "Second paragraph."),
    ]
    res = analyze_page_reading_order(blocks, page_width=1000, page_height=1400)
    assert res.ordered_block_ids == ("b1", "b2", "b3")
    assert res.writing_direction == WritingDirection.HORIZONTAL_LTR
    assert not res.is_multi_column
    assert res.confidence >= 0.85


def test_two_column_academic_with_spanning_header_and_footer() -> None:
    blocks = [
        LayoutBlock("hdr", (80, 60, 920, 130), "A Study of Typography", kind_hint="heading"),
        LayoutBlock("l1", (80, 220, 460, 420), "Left column paragraph one."),
        LayoutBlock("r1", (540, 220, 920, 420), "Right column paragraph one."),
        LayoutBlock("l2", (80, 470, 460, 700), "Left column paragraph two."),
        LayoutBlock("r2", (540, 470, 920, 700), "Right column paragraph two."),
        LayoutBlock(
            "ftr", (80, 1220, 920, 1280), "Journal of Archival Science, Vol. 12", kind_hint="footer"
        ),
    ]
    res = analyze_page_reading_order(blocks, page_width=1000, page_height=1400)
    assert res.ordered_block_ids == ("hdr", "l1", "l2", "r1", "r2", "ftr")
    assert res.is_multi_column
    assert len(res.columns) == 2
    zone_kinds = {z.kind for z in res.zones}
    assert LayoutZoneKind.SPANNING_HEADER in zone_kinds
    assert LayoutZoneKind.FOOTER_ZONE in zone_kinds
    summary = res.to_summary_dict()
    assert summary["column_count"] == 2
    assert summary["is_multi_column"] is True


def test_three_column_newsletter_order() -> None:
    blocks = [
        LayoutBlock("c2_a", (370, 200, 630, 340), "Middle top"),
        LayoutBlock("c3_b", (700, 420, 950, 560), "Right bottom"),
        LayoutBlock("c1_a", (50, 200, 300, 340), "Left top"),
        LayoutBlock("c3_a", (700, 200, 950, 340), "Right top"),
        LayoutBlock("c1_b", (50, 420, 300, 560), "Left bottom"),
        LayoutBlock("c2_b", (370, 420, 630, 560), "Middle bottom"),
    ]
    res = analyze_page_reading_order(blocks, page_width=1000, page_height=1400)
    assert res.ordered_block_ids == ("c1_a", "c1_b", "c2_a", "c2_b", "c3_a", "c3_b")
    assert len(res.columns) == 3


def test_vertical_rl_classic_cjk_autodetect_and_ordering() -> None:
    blocks = [
        LayoutBlock("col_left", (140, 150, 200, 1050), "子曰学而时习之不亦说乎有朋自远方来"),
        LayoutBlock("col_right", (780, 150, 840, 1050), "论语卷一学而第一经典古籍竖排版面"),
        LayoutBlock("col_mid", (460, 150, 520, 1050), "不亦乐乎人不知而不愠不亦君子乎"),
    ]
    direction = detect_writing_direction(blocks)
    assert direction == WritingDirection.VERTICAL_RL

    res = analyze_page_reading_order(blocks, page_width=1000, page_height=1400)
    assert res.writing_direction == WritingDirection.VERTICAL_RL
    assert res.ordered_block_ids == ("col_right", "col_mid", "col_left")


def test_vertical_lr_explicit_direction() -> None:
    blocks = [
        LayoutBlock("c_right", (700, 100, 760, 900), "右侧竖列文字内容"),
        LayoutBlock("c_left", (120, 100, 180, 900), "左侧竖列文字内容"),
    ]
    res = analyze_page_reading_order(
        blocks,
        page_width=1000,
        page_height=1400,
        explicit_direction=WritingDirection.VERTICAL_LR,
    )
    assert res.ordered_block_ids == ("c_left", "c_right")


def test_bilingual_parallel_detection_and_interleaving() -> None:
    blocks = [
        LayoutBlock(
            "en1",
            (80, 180, 460, 340),
            "Call me Ishmael. Some years ago—never mind how long precisely.",
        ),
        LayoutBlock(
            "zh1", (540, 185, 920, 345), "叫我以实玛利吧。几年前，确切地说不必去管它究竟多久。"
        ),
        LayoutBlock(
            "en2",
            (80, 410, 460, 580),
            "Having little or no money in my purse, I thought I would sail about.",
        ),
        LayoutBlock("zh2", (540, 415, 920, 585), "我钱包里几乎分文不剩，便想到海上到处航行一番。"),
    ]
    res_col = analyze_page_reading_order(
        blocks, page_width=1000, page_height=1400, interleave_bilingual_pairs=False
    )
    assert res_col.is_bilingual is True
    assert len(res_col.bilingual_pairs) == 2
    assert res_col.ordered_block_ids == ("en1", "en2", "zh1", "zh2")

    res_interleaved = analyze_page_reading_order(
        blocks, page_width=1000, page_height=1400, interleave_bilingual_pairs=True
    )
    assert res_interleaved.ordered_block_ids == ("en1", "zh1", "en2", "zh2")


def test_marginalia_isolation_prevents_mid_sentence_interleaving() -> None:
    blocks = [
        LayoutBlock(
            "b1", (260, 160, 920, 360), "Main body paragraph one continues across the page."
        ),
        LayoutBlock("m1", (40, 200, 180, 310), "Note: 1894 ed."),
        LayoutBlock("b2", (260, 410, 920, 620), "Main body paragraph two follows directly."),
    ]
    res = analyze_page_reading_order(blocks, page_width=1000, page_height=1400)
    assert res.ordered_block_ids == ("b1", "b2", "m1")
    assert any(z.kind == LayoutZoneKind.MARGINAL_NOTE for z in res.zones)


def test_floating_caption_attached_to_visual_anchor() -> None:
    blocks = [
        LayoutBlock("b1", (100, 120, 900, 260), "Introductory text before figure."),
        LayoutBlock("fig1", (180, 300, 820, 620), "", kind_hint="figure", is_visual_anchor=True),
        LayoutBlock("cap1", (200, 640, 800, 690), "Figure 1. Woodcut frontispiece from 1798."),
        LayoutBlock("b2", (100, 740, 900, 900), "Following commentary text."),
    ]
    res = analyze_page_reading_order(blocks, page_width=1000, page_height=1400)
    assert res.ordered_block_ids == ("b1", "fig1", "cap1", "b2")
    assert any(
        z.kind == LayoutZoneKind.FLOATING_CAPTION and z.anchor_block_id == "fig1" for z in res.zones
    )


def test_book_layout_consistency_report() -> None:
    p1 = analyze_page_reading_order(
        [
            LayoutBlock("a", (80, 100, 450, 400), "Left col text"),
            LayoutBlock("b", (550, 100, 920, 400), "Right col text"),
        ],
        page_number=1,
    )
    p2 = analyze_page_reading_order(
        [
            LayoutBlock("a", (80, 100, 450, 400), "Left col text page 2"),
            LayoutBlock("b", (550, 100, 920, 400), "Right col text page 2"),
        ],
        page_number=2,
    )
    p3 = analyze_page_reading_order([], page_number=3)
    report = analyze_book_layout_consistency([p1, p2, p3])
    assert report.total_pages == 3
    assert report.dominant_direction == WritingDirection.HORIZONTAL_LTR
    assert report.dominant_column_count == 2
    assert report.multi_column_pages == (1, 2)
    assert report.mean_confidence > 0.8


def test_cut_helpers_and_script_classifier() -> None:
    assert classify_script("中文古籍测试") == "cjk"
    assert classify_script("English prose test") == "latin"
    assert classify_script("中文 English 混合") == "mixed"
    assert classify_script("   ") == "empty"
    blocks = [
        LayoutBlock("a", (50, 100, 400, 300), "A"),
        LayoutBlock("b", (550, 100, 900, 300), "B"),
    ]
    v_cuts = find_vertical_cuts(blocks, 1000.0, XYCutConfig())
    assert len(v_cuts) == 1
    assert v_cuts[0] == (400.0, 550.0)
    assert find_horizontal_cuts(blocks, 1400.0, XYCutConfig()) == []


# ---------------------------------------------------------------------------
# Quarantine-Only Noise Filter Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "watermark_text",
    [
        "超星数字图书馆 仅供学习交流",
        "书格数字古籍",
        "内部资料·注意保存",
        "Digitized by Google",
        "Scanned by CamScanner",
        "HathiTrust Digital Library",
        "Downloaded from https://www.jstor.org/stable/12345",
        "Copyrighted Material",
    ],
)
def test_quarantines_digital_watermarks(watermark_text: str) -> None:
    lines = [
        OCRLineRecord(1, 0, "正文第一段正常叙述文字。", (120, 200, 880, 240)),
        OCRLineRecord(1, 1, watermark_text, (120, 1300, 880, 1340)),
    ]
    result = filter_ocr_noise(lines)
    assert len(result.kept_lines) == 1
    assert len(result.quarantined) == 1
    assert result.quarantined[0].category == NoiseCategory.DIGITAL_WATERMARK
    assert result.quarantined[0].action == NoiseAction.QUARANTINE


def test_quarantines_library_stamps_urls_and_call_numbers() -> None:
    lines = [
        OCRLineRecord(1, 0, "正文段落保持完整。", (120, 200, 880, 240)),
        OCRLineRecord(1, 1, "藏书章", (40, 120, 100, 150)),
        OCRLineRecord(1, 2, "https://archive.org/details/book123", (120, 1320, 600, 1350)),
        OCRLineRecord(1, 3, "I247.5", (850, 60, 940, 90)),
        OCRLineRecord(1, 4, "索书号：PL2705.A42", (800, 95, 960, 125)),
    ]
    result = filter_ocr_noise(lines)
    assert [line.text for line in result.kept_lines] == ["正文段落保持完整。"]
    cats = {c.category for c in result.quarantined}
    assert NoiseCategory.LIBRARY_STAMP_TEXT in cats
    assert NoiseCategory.URL_OR_CREDIT_FOOTER in cats
    assert NoiseCategory.BARCODE_OR_CALL_NUMBER in cats


def test_quarantines_scanner_edge_gibberish_bursts() -> None:
    lines = [
        OCRLineRecord(1, 0, "正常的文学叙述语句。", (150, 300, 850, 340), confidence=0.96),
        OCRLineRecord(1, 1, "| | ; : ' . ~ _", (10, 400, 70, 440), confidence=0.42),
        OCRLineRecord(1, 2, "||||||||||", (930, 500, 985, 540), confidence=0.35),
    ]
    result = filter_ocr_noise(lines)
    assert len(result.kept_lines) == 1
    assert len(result.quarantined) == 2
    assert all(c.category == NoiseCategory.SCANNER_EDGE_GIBBERISH for c in result.quarantined)


def test_deduplicates_overlapping_ocr_lines_keeping_higher_confidence() -> None:
    lines = [
        OCRLineRecord(1, 0, "第一章 春日的来信", (120, 200, 600, 250), confidence=0.72),
        OCRLineRecord(1, 1, "第一章 春日的来信", (122, 202, 598, 248), confidence=0.97),
        OCRLineRecord(1, 2, "窗外下着细雨。", (120, 300, 600, 350), confidence=0.95),
    ]
    result = filter_ocr_noise(lines)
    assert [line.line_index for line in result.kept_lines] == [1, 2]
    assert len(result.quarantined) == 1
    dup = result.quarantined[0]
    assert dup.category == NoiseCategory.DUPLICATE_OVERLAP_LINE
    assert dup.action == NoiseAction.MERGE_DUPLICATE
    assert dup.duplicate_of_line_index == 1


def test_detects_repeated_edge_marginalia_across_pages() -> None:
    lines = []
    for p in range(1, 6):
        lines.append(OCRLineRecord(p, 0, f"第 {p} 页正文内容继续推进情节。", (180, 300, 860, 350)))
        lines.append(OCRLineRecord(p, 1, "古籍善本影印丛刊", (20, 520, 80, 720)))
    result = filter_ocr_noise(lines)
    assert len(result.kept_lines) == 5
    assert len(result.quarantined) == 5
    assert all(c.category == NoiseCategory.REPEATED_MARGINALIA for c in result.quarantined)


def test_strict_body_prose_negative_guards_prevent_false_quarantine() -> None:
    lines = [
        OCRLineRecord(1, 0, "第一章 图书馆的黄昏", (120, 120, 600, 170)),
        OCRLineRecord(
            1,
            1,
            "他在文章中回忆起当年在国家图书馆查阅旧报纸的往事，并详细记录了每一份档案的编号与年代，这段记忆令他久久难忘。",
            (120, 240, 880, 300),
        ),
        OCRLineRecord(
            1,
            2,
            "See also the digitized edition available at https://archive.org/details/example for variant readings.",
            (120, 360, 880, 410),
        ),
        OCRLineRecord(1, 3, "Chapter 4: The Archive", (120, 460, 600, 500)),
    ]
    result = filter_ocr_noise(lines)
    # None of these authentic prose/heading/bibliography lines should be quarantined!
    assert len(result.quarantined) == 0
    assert len(result.kept_lines) == 4


def test_custom_watermark_patterns_and_audit_dict() -> None:
    cfg = NoiseFilterConfig(custom_watermark_patterns=(r"PRIVATE_SCAN_CLUB_\d+",))
    lines = [
        OCRLineRecord(1, 0, "Normal paragraph text.", (120, 200, 800, 240)),
        OCRLineRecord(1, 1, "PRIVATE_SCAN_CLUB_2026", (120, 1320, 500, 1350)),
    ]
    result = filter_ocr_noise(lines, config=cfg)
    assert len(result.kept_lines) == 1
    assert len(result.quarantined) == 1
    audit = result.to_audit_dict()
    assert audit["total_input_lines"] == 2
    assert audit["kept_count"] == 1
    assert audit["quarantined_count"] == 1
