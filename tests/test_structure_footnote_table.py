"""Comprehensive tests for footnote linking, table recovery, and deep book structure."""

from __future__ import annotations

from scribeforge.domain.book_structure_recovery import (
    CrossPageBoundary,
    HeadingCandidate,
    LiteraryBlockInput,
    LiteraryBlockKind,
    TocAnomalyKind,
    build_hierarchical_toc,
    classify_literary_block,
    parse_ordinal_token,
    repair_cross_page_boundary,
)
from scribeforge.domain.footnote_linker import (
    MarkerStyle,
    PageTextLine,
    context_ends_with_headword,
    extract_and_stitch_definitions,
    extract_gloss_headword,
    link_book_footnotes,
    normalize_marker_key,
    render_epub3_footnote_aside,
    render_epub3_noteref,
    render_markdown_footnotes,
)
from scribeforge.domain.table_recovery import (
    TableCellFragment,
    reconstruct_table_from_fragments,
)

# ---------------------------------------------------------------------------
# Footnote Linker Tests
# ---------------------------------------------------------------------------


def test_footnote_linker_circled_and_cross_page_stitching() -> None:
    lines = [
        PageTextLine(
            1, 0, "鲁迅在《呐喊》自序中谈及弃医从文的缘起①。", y0=200, y1=230, font_size=12.0
        ),
        PageTextLine(1, 1, "————————", y0=1020, y1=1030, font_size=9.5),
        PageTextLine(
            1, 2, "① 见《鲁迅全集》第一卷，人民文学出版社，", y0=1040, y1=1065, font_size=9.5
        ),
        PageTextLine(
            2, 0, "正文第二页继续讨论这一时期的文学史背景②。", y0=200, y1=230, font_size=12.0
        ),
        PageTextLine(2, 1, "2005年版，第415页。", y0=1040, y1=1065, font_size=9.5),
        PageTextLine(2, 2, "② 参见钱理群《中国现代文学三十年》。", y0=1080, y1=1105, font_size=9.5),
    ]
    report = link_book_footnotes(lines)
    assert len(report.references) == 2
    assert len(report.definitions) == 2
    assert len(report.links) == 2
    assert report.stitched_count == 1
    assert report.link_rate == 1.0

    first_def = report.links[0].definition
    assert first_def.stitched_across_pages is True
    assert first_def.end_page_number == 2
    assert "2005年版，第415页。" in first_def.body_text

    noteref = render_epub3_noteref(report.links[0])
    aside = render_epub3_footnote_aside(report.links[0])
    md = render_markdown_footnotes(report.links)
    assert 'epub:type="noteref"' in noteref
    assert 'epub:type="footnote"' in aside
    assert "[^fn_p1_1]:" in md


def test_footnote_linker_superscript_bracket_and_orphans() -> None:
    lines = [
        PageTextLine(
            1,
            0,
            "The archival ledger[1] contradicts the earlier census².",
            y0=180,
            y1=210,
            font_size=12.0,
        ),
        PageTextLine(1, 1, "Another remark[3] lacks a note.", y0=260, y1=290, font_size=12.0),
        PageTextLine(1, 2, "[1] Municipal Archive Box 14.", y0=1100, y1=1120, font_size=9.0),
        PageTextLine(1, 3, "² Census of 1891, Table IV.", y0=1130, y1=1150, font_size=9.0),
        PageTextLine(1, 4, "[4] Unused stray note.", y0=1160, y1=1180, font_size=9.0),
    ]
    report = link_book_footnotes(lines)
    assert len(report.links) == 2
    assert len(report.orphan_references) == 1
    assert report.orphan_references[0].normalized_key == "3"
    assert len(report.unreferenced_definitions) == 1
    assert report.unreferenced_definitions[0].normalized_key == "4"
    summary = report.to_summary_dict()
    assert summary["linked_count"] == 2
    assert summary["orphan_reference_count"] == 1


def test_normalize_marker_key_variants() -> None:
    assert normalize_marker_key("⑤", MarkerStyle.CIRCLED) == "5"
    assert normalize_marker_key("¹²", MarkerStyle.SUPERSCRIPT) == "12"
    assert normalize_marker_key("†", MarkerStyle.SYMBOL) == "sym_2"


def test_footnote_linker_ocr_half_paren_bare_digit_and_missing_marker_recovery() -> None:
    lines = [
        PageTextLine(1, 0, "身边放着斯特诺①空罐，胸前挂着圣牌②。", y0=200, y1=230, font_size=12.0),
        PageTextLine(1, 1, "他提到了远手点③和昌族④。", y0=260, y1=290, font_size=12.0),
        PageTextLine(
            1, 2, "1）斯特诺：一种硝化纤维甲醇方便燃料的商标名。", y0=1040, y1=1065, font_size=9.5
        ),
        PageTextLine(
            1, 3, "2圣牌：天主教教徒佩戴的铸有宗教人物像的金属牌。", y0=1075, y1=1100, font_size=9.5
        ),
        PageTextLine(
            1,
            4,
            "远手点：指溜溜球离开操纵它的手距离最远时的那一点。",
            y0=1110,
            y1=1135,
            font_size=9.5,
        ),
        PageTextLine(
            1, 5, "1昌族：印度与缅甸边界地区那加族的一个分支。", y0=1145, y1=1170, font_size=9.5
        ),
    ]
    report = link_book_footnotes(lines)
    assert len(report.references) == 4
    assert len(report.links) == 4
    assert len(report.orphan_references) == 0
    assert report.link_rate == 1.0
    scopes = {pair.reference.normalized_key: pair.match_scope for pair in report.links}
    assert scopes["1"] == "same_page"
    assert scopes["2"] == "same_page"
    assert scopes["3"] == "same_page_term_recovery"
    assert scopes["4"] == "same_page_term_recovery"


# ---------------------------------------------------------------------------
# Table Recovery Tests
# ---------------------------------------------------------------------------


def test_table_recovery_basic_grid_and_emitters() -> None:
    frags = [
        TableCellFragment("Year", (100, 100, 220, 130), is_bold=True),
        TableCellFragment("Edition", (280, 100, 480, 130), is_bold=True),
        TableCellFragment("Copies", (540, 100, 680, 130), is_bold=True),
        TableCellFragment("1923", (100, 160, 220, 190)),
        TableCellFragment("First Print", (280, 160, 480, 190)),
        TableCellFragment("2,000", (540, 160, 680, 190)),
        TableCellFragment("1926", (100, 220, 220, 250)),
        TableCellFragment("Revised", (280, 220, 480, 250)),
        TableCellFragment("5,500", (540, 220, 680, 250)),
    ]
    table = reconstruct_table_from_fragments(frags)
    assert table is not None
    assert table.num_rows == 3
    assert table.num_cols == 3
    assert table.header_row_count == 1
    assert table.to_matrix()[1] == ["1923", "First Print", "2,000"]

    html_out = table.to_html(caption="Print Runs")
    assert "<thead>" in html_out
    assert "<caption>Print Runs</caption>" in html_out
    assert 'class="num"' in html_out

    md_out = table.to_markdown()
    assert "| Year | Edition | Copies |" in md_out
    assert "| 1926 | Revised | 5,500 |" in md_out

    csv_out = table.to_csv()
    assert "1923,First Print," in csv_out


def test_table_recovery_handles_colspan_header() -> None:
    frags = [
        TableCellFragment("Item", (80, 100, 200, 130), is_bold=True),
        TableCellFragment("Sales (Q1-Q2)", (260, 100, 620, 130), is_bold=True),
        TableCellFragment("Book A", (80, 160, 200, 190)),
        TableCellFragment("120", (260, 160, 380, 190)),
        TableCellFragment("180", (460, 160, 620, 190)),
        TableCellFragment("Book B", (80, 220, 200, 250)),
        TableCellFragment("95", (260, 220, 380, 250)),
        TableCellFragment("140", (460, 220, 620, 250)),
    ]
    table = reconstruct_table_from_fragments(frags)
    assert table is not None
    assert table.num_cols == 3
    assert 'colspan="2"' in table.to_html()


def test_table_recovery_rejects_two_column_prose() -> None:
    prose_frags = [
        TableCellFragment(
            "This is a long literary paragraph in the left column of an academic book that should never be turned into a table.",
            (80, 100, 450, 220),
        ),
        TableCellFragment(
            "Meanwhile the right column continues the philosophical argument with full prose sentences and punctuation.",
            (520, 100, 900, 220),
        ),
        TableCellFragment(
            "Another complete prose paragraph in the left column discussing archival preservation standards in detail.",
            (80, 260, 450, 380),
        ),
        TableCellFragment(
            "And a fourth full prose paragraph on the right side concluding the chapter with reflective remarks.",
            (520, 260, 900, 380),
        ),
    ]
    assert reconstruct_table_from_fragments(prose_frags) is None


# ---------------------------------------------------------------------------
# Deep Book Structure Recovery Tests
# ---------------------------------------------------------------------------


def test_hierarchical_toc_and_anomaly_detection() -> None:
    assert parse_ordinal_token("十四") == 14
    assert parse_ordinal_token("XIV") == 14
    assert parse_ordinal_token("105") == 105

    headings = [
        HeadingCandidate(1, "第一部 江南旧事", font_size=22.0),
        HeadingCandidate(3, "第一章 梅雨", font_size=18.0),
        HeadingCandidate(15, "第三章 远行", font_size=18.0),  # missing chapter 2!
        HeadingCandidate(28, "第三章 远行", font_size=18.0),  # duplicate chapter 3!
        HeadingCandidate(35, "1.1.1 补注", font_size=14.0),  # level jump L2 -> L4!
    ]
    tree = build_hierarchical_toc(headings)
    assert len(tree.entries) == 5
    assert tree.max_depth == 4
    kinds = {a.kind for a in tree.anomalies}
    assert TocAnomalyKind.MISSING_SEQUENCE_NUMBER in kinds
    assert TocAnomalyKind.DUPLICATE_SEQUENCE_NUMBER in kinds
    assert TocAnomalyKind.LEVEL_SKIP_JUMP in kinds


def test_literary_block_classifier_all_genres() -> None:
    poem = classify_literary_block(
        LiteraryBlockInput(
            "b1",
            5,
            ("床前明月光", "疑是地上霜", "举头望明月", "低头思故乡"),
            right_margin_ratio=0.4,
        )
    )
    assert poem.kind == LiteraryBlockKind.POETRY_STANZA

    drama = classify_literary_block(
        LiteraryBlockInput("b2", 6, ("HAMLET: To be, or not to be, that is the question.",))
    )
    assert drama.kind == LiteraryBlockKind.DRAMA_DIALOGUE

    stage = classify_literary_block(
        LiteraryBlockInput("b3", 6, ("[Enter GHOST in full armour.]",), is_italic=True)
    )
    assert stage.kind == LiteraryBlockKind.STAGE_DIRECTION

    epigraph = classify_literary_block(
        LiteraryBlockInput(
            "b4", 7, ("All happy families are alike.", "—— Leo Tolstoy"), follows_heading=True
        )
    )
    assert epigraph.kind == LiteraryBlockKind.EPIGRAPH

    quote = classify_literary_block(
        LiteraryBlockInput(
            "b5",
            8,
            ("The archive is not merely a passive repository of paper, but an active apparatus.",),
            left_indent_ratio=0.12,
            right_margin_ratio=0.10,
        )
    )
    assert quote.kind == LiteraryBlockKind.BLOCKQUOTE

    caption = classify_literary_block(
        LiteraryBlockInput("b6", 9, ("图 3 1936年上海商务印书馆初版书影",))
    )
    assert caption.kind == LiteraryBlockKind.CAPTION


def test_cross_page_boundary_repair_en_and_cjk() -> None:
    en_dehyph = repair_cross_page_boundary(
        CrossPageBoundary(
            10, 11, "The nineteenth-century typo-", "graphical revolution changed reading."
        )
    )
    assert en_dehyph.should_merge is True
    assert en_dehyph.repair_kind == "en_dehyphenate"
    assert "typographical revolution" in en_dehyph.merged_text

    en_compound = repair_cross_page_boundary(
        CrossPageBoundary(10, 11, "A remarkably self-", "contained archive.")
    )
    assert en_compound.should_merge is True
    assert en_compound.repair_kind == "en_keep_compound_hyphen"
    assert "self-contained" in en_compound.merged_text

    cjk_join = repair_cross_page_boundary(
        CrossPageBoundary(12, 13, "那天傍晚他在旧书摊上偶然翻到一本", "泛黄的民国铅印诗集。")
    )
    assert cjk_join.should_merge is True
    assert cjk_join.repair_kind == "cjk_sentence_join"
    assert cjk_join.merged_text == "那天傍晚他在旧书摊上偶然翻到一本泛黄的民国铅印诗集。"

    cjk_no_merge = repair_cross_page_boundary(
        CrossPageBoundary(
            12,
            13,
            "他合上书离开了旧书摊。",
            "第二天清晨下起了小雨。",
            right_starts_with_indent=True,
        )
    )
    assert cjk_no_merge.should_merge is False


def test_extract_and_stitch_definitions_does_not_merge_new_gloss_entry() -> None:
    lines = [
        PageTextLine(1, 0, "① 斯特诺：一种方便的燃料。", y0=1040, y1=1065, font_size=9.5),
        PageTextLine(1, 1, "瓦莱塔：马耳他首都，位于地中海中部。", y0=1070, y1=1095, font_size=9.5),
        PageTextLine(2, 0, "② 昌族：第一行未完结的说明，", y0=1040, y1=1065, font_size=9.5),
        PageTextLine(3, 0, "接续第二行的完整内容。", y0=1040, y1=1065, font_size=9.5),
    ]
    defs, stitched_count = extract_and_stitch_definitions(lines)
    assert len(defs) == 2
    assert "瓦莱塔" not in defs[0].body_text
    assert stitched_count == 1
    assert defs[1].stitched_across_pages is True
    assert "接续第二行的完整内容。" in defs[1].body_text


def test_shared_headword_and_context_helpers_edge_cases() -> None:
    assert extract_gloss_headword("远手点：指溜溜球离开操纵它的手距离最远时的那一点。") == "远手点"
    assert extract_gloss_headword("）斯特诺：一种硝化纤维甲醇方便燃料。") == "斯特诺"
    assert extract_gloss_headword("O昌族：印度与缅甸边界地区的分支。") == "昌族"
    assert extract_gloss_headword("1昌族：误识别为数字1的词条。") == "昌族"
    assert extract_gloss_headword("普鲁费恩：“人物对话不应识别为脚注词条。”") is None
    assert extract_gloss_headword("她说，他回答：短语后冒号不应识别。") is None
    assert extract_gloss_headword("时间是12:30：不是中文词条冒号。") is None

    assert context_ends_with_headword("后来他提到了《末日经》", "末日经") is True
    assert context_ends_with_headword("远手\n点", "远手点") is True
    assert context_ends_with_headword("他提到了无关词", "远手点") is False
