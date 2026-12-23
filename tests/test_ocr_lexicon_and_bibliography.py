"""Comprehensive tests for OCR post-correction lexicon & scholarly bibliography modules."""

from __future__ import annotations

import pytest

from scribeforge.domain.book_citation_and_bibliography import (
    BibliographyEntry,
    CitationStyle,
    EntryKind,
    cross_check_citations,
    export_bibliography,
    extract_in_text_citations,
    format_bibliography_entry,
    parse_bibliography_block,
    parse_bibliography_line,
)
from scribeforge.domain.ocr_post_correction_lexicon import (
    LexiconCategory,
    LexiconConfig,
    VariantPolicy,
    apply_lexicon_to_page,
    build_active_rules,
    run_book_lexicon_audit,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("他己经完成了自已的工作。", "他已经完成了自己的工作。"),
        ("末来的曰子尚末到来。", "未来的曰子尚未到来。"),
        ("今曰在曰本记录了一篇曰记。", "今日在日本记录了一篇日记。"),
        ("这位博土保护着这片士地。", "这位博士保护着这片土地。"),
        ("入民深人研究了进人方案。", "人民深入研究了进入方案。"),
        ("大阳照耀着大平洋。", "太阳照耀着太平洋。"),
        ("那位时侯的气侯很宜人。", "那位时候的气候很宜人。"),
        ("高分辩率图像便于辩认。", "高分辨率图像便于辨认。"),
        ("他们鬼鬼崇崇地躲藏，运动如火如茶。", "他们鬼鬼祟祟地躲藏，运动如火如荼。"),
        ("戌戊变法与戊戍变法均指同一历史事件。", "戊戌变法与戊戌变法均指同一历史事件。"),
        ("鸟云密布，一只鸟鸦飞过。", "乌云密布，一只乌鸦飞过。"),
        ("这股刀量嬴得了尊重。", "这股力量赢得了尊重。"),
    ],
)
def test_cjk_visual_confusion_corrections(raw: str, expected: str) -> None:
    res = apply_lexicon_to_page(raw, page_number=1)
    assert res.corrected_text == expected
    assert res.applied_count >= 1
    assert all(h.category == LexiconCategory.CJK_VISUAL_CONFUSION for h in res.hits)


def test_cjk_low_confidence_confusion_flagged_not_auto_applied() -> None:
    res = apply_lexicon_to_page("这个地力很安静。", page_number=3)
    assert res.corrected_text == "这个地力很安静。"
    assert res.flagged_count == 1
    assert res.applied_count == 0
    assert res.hits[0].suggested == "地方"


def test_cjk_variant_policy_preserve_report_and_modernize() -> None:
    sample = "羣峯之下，衆人説道：此爲眞理。"
    preserved = apply_lexicon_to_page(
        sample, config=LexiconConfig(variant_policy=VariantPolicy.PRESERVE)
    )
    assert preserved.corrected_text == sample
    assert preserved.hits == ()

    reported = apply_lexicon_to_page(
        sample, config=LexiconConfig(variant_policy=VariantPolicy.REPORT_ONLY)
    )
    assert reported.corrected_text == sample
    assert reported.flagged_count == 6
    assert reported.applied_count == 0

    modernized = apply_lexicon_to_page(
        sample, config=LexiconConfig(variant_policy=VariantPolicy.MODERNIZE)
    )
    assert modernized.corrected_text == "群峰之下，眾人說道：此為真理。"
    assert modernized.applied_count == 6


def test_western_ligatures_long_s_and_rn_m_repairs() -> None:
    sample = "The rnodern governrnent docurnent contained ﬁne ﬂowers and ſpecial inforrnation."
    res = apply_lexicon_to_page(sample, page_number=7)
    assert res.corrected_text == (
        "The modern government document contained fine flowers and special information."
    )
    cats = {h.category for h in res.hits}
    assert LexiconCategory.WESTERN_LIGATURE in cats
    assert LexiconCategory.WESTERN_LONG_S in cats
    assert LexiconCategory.WESTERN_RN_M_CONFUSION in cats


def test_protected_urls_code_spans_and_custom_protected_terms() -> None:
    sample = (
        "参考 https://example.com/rnodern/己经 与 `docurnent` 以及专名 己经斋，但这里己经完成。"
    )
    cfg = LexiconConfig(protected_terms=("己经斋",))
    res = apply_lexicon_to_page(sample, config=cfg)
    assert "https://example.com/rnodern/己经" in res.corrected_text
    assert "`docurnent`" in res.corrected_text
    assert "己经斋" in res.corrected_text
    assert res.corrected_text.endswith("但这里已经完成。")


def test_custom_dictionary_and_book_audit_rollback() -> None:
    pages = {
        1: "他己经来到北平。",
        2: "这座老城名为北平，时侯不早了。",
    }
    cfg = LexiconConfig(custom_replacements={"北平": "北京"})
    report = run_book_lexicon_audit(pages, config=cfg)
    assert report.total_applied == 4
    assert report.pages[0].corrected_text == "他已经来到北京。"
    assert report.rollback_page(1) == pages[1]
    assert "OCR 词典后校正审计报告" in report.to_markdown()
    with pytest.raises(KeyError):
        report.rollback_page(99)


def test_build_active_rules_toggles() -> None:
    minimal = build_active_rules(
        LexiconConfig(
            enable_cjk_confusions=False,
            variant_policy=VariantPolicy.PRESERVE,
            enable_western_ligatures=False,
            enable_western_long_s=False,
            enable_western_rn_m=False,
        )
    )
    assert minimal == ()


def test_parse_gbt_and_western_bibliography_lines() -> None:
    gbt_book = parse_bibliography_line("[1] 王力. 汉语史稿[M]. 北京: 中华书局, 1980: 120-135.")
    assert gbt_book is not None
    assert gbt_book.index_number == 1
    assert gbt_book.authors == ("王力",)
    assert gbt_book.title == "汉语史稿"
    assert gbt_book.kind == EntryKind.BOOK
    assert gbt_book.location == "北京"
    assert gbt_book.publisher == "中华书局"
    assert gbt_book.year == 1980
    assert gbt_book.pages == "120-135"

    gbt_article = parse_bibliography_line("[2] 钱锺书. 诗可以怨[J]. 文学评论, 1981.")
    assert gbt_article is not None
    assert gbt_article.kind == EntryKind.ARTICLE
    assert gbt_article.container == "文学评论"

    west = parse_bibliography_line(
        "Smith, John (1998). Print Culture in Europe. Oxford: Oxford University Press. 10.1093/test.1998"
    )
    assert west is not None
    assert west.year == 1998
    assert west.location == "Oxford"
    assert west.doi == "10.1093/test.1998"

    assert parse_bibliography_line("too short") is None
    assert parse_bibliography_line("Unparseable freeform note without year or structure.") is None


def test_cross_check_citations_links_orphans_and_uncited() -> None:
    pages = {
        10: "正如前人研究指出[1]，印刷史变革意义重大（王力，1980：125）。",
        11: "西方学者亦有论述 (Smith, 1998, p. 42)，另见缺失文献[9]与(Ghost, 2001)。",
    }
    bib = [
        "[1] 王力. 汉语史稿[M]. 北京: 中华书局, 1980: 120-135.",
        "[2] 吕叔湘. 现代汉语八百词[M]. 北京: 商务印书馆, 1980.",
        "Smith, John (1998). Print Culture in Europe. Oxford: Oxford University Press.",
    ]
    report = cross_check_citations(pages, bib)
    assert len(report.entries) == 3
    assert len(report.citations) == 5
    assert len(report.matched_pairs) == 3
    assert len(report.orphan_citations) == 2
    assert report.uncited_entry_ids == ("ref_2",)
    assert report.link_rate == 0.6
    md = report.to_markdown()
    assert "孤立引文清单" in md
    assert "[9]" in md


def test_format_and_export_all_citation_styles() -> None:
    entries = parse_bibliography_block(
        [
            "[1] 王力. 汉语史稿[M]. 北京: 中华书局, 1980: 120-135.",
            "Smith, John (1998). Print Culture in Europe. Oxford: Oxford University Press. 10.1093/test.1998",
        ]
    )
    gbt = format_bibliography_entry(entries[0], CitationStyle.GBT_7714)
    assert "[1] 王力. 汉语史稿[M]. 北京: 中华书局, 1980: 120-135." == gbt

    chicago = format_bibliography_entry(entries[1], CitationStyle.CHICAGO)
    assert "*Print Culture in Europe*" in chicago
    assert "Oxford: Oxford University Press, 1998." in chicago

    mla = format_bibliography_entry(entries[1], CitationStyle.MLA)
    assert "Oxford University Press, 1998." in mla

    bibtex = export_bibliography(entries, CitationStyle.BIBTEX)
    assert "@book{" in bibtex
    assert "doi = {10.1093/test.1998}" in bibtex


def test_extract_in_text_citations_empty_and_edge_cases() -> None:
    assert extract_in_text_citations({}) == ()
    empty_report = cross_check_citations({1: "No citations here."}, [])
    assert empty_report.link_rate == 1.0
    anon = BibliographyEntry(
        entry_id="ref_x",
        index_number=None,
        authors=(),
        year=None,
        title="Untitled Manuscript",
        kind=EntryKind.ARCHIVE,
    )
    assert anon.primary_author == "Unknown"
    assert anon.bibtex_key.startswith("unknownnd_")
