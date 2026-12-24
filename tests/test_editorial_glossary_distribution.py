"""Tests for CJK editorial rules, glossary/index builder, and 5-store distribution validator."""

from __future__ import annotations

from scribeforge.domain.book_glossary_and_index import (
    bounded_levenshtein,
    build_book_glossary_and_index,
    compress_page_ranges,
)
from scribeforge.domain.cjk_editorial_rules import (
    EditorialRuleConfig,
    QuoteStyleTarget,
    apply_editorial_rules_to_line,
    copy_edit_book_pages,
)
from scribeforge.domain.export_distribution_profiles import (
    DistributionChannel,
    ExportPackageSnapshot,
    evaluate_distribution_readiness,
    validate_isbn,
)


def test_cjk_editorial_rules_full_suite() -> None:
    cfg = EditorialRuleConfig(
        normalize_ellipsis=True,
        normalize_em_dash=True,
        normalize_fullwidth_alnum=True,
        insert_cjk_latin_space=True,
        quote_style=QuoteStyleTarget.CORNER_TRADITIONAL,
    )
    edited, applied = apply_editorial_rules_to_line(
        "他说：“这是第１９２３年的Python代码... -- 详见 https://example.com/a...b”",
        cfg,
    )
    assert "1923" in edited
    assert "Python 代码" in edited
    assert "……" in edited
    assert "——" in edited
    assert "「" in edited and "」" in edited
    assert "https://example.com/a...b" in edited
    assert len(applied) >= 4

    pages = {1: ["她说：‘你好’..."], 2: ["  保留缩进  但是合并中间空格"]}
    out_pages, report = copy_edit_book_pages(pages, cfg)
    assert report.modified_lines == 2
    assert out_pages[2][0].startswith("  保留缩进 但是合并中间空格")
    assert report.to_summary_dict()["modified_lines"] == 2


def test_glossary_index_and_spelling_drift() -> None:
    assert compress_page_ranges([1, 2, 3, 7, 10, 11, 12]) == "1–3, 7, 10–12"
    assert bounded_levenshtein("Shakespeare", "Shakespere", max_dist=2) == 1

    pages = {
        1: ["《红楼梦》与 Shakespeare 的悲剧结构。"],
        2: ["Shakespeare 在剧作中反复探讨命运。"],
        3: ["再读《红楼梦》与 Shakespeare。"],
        5: ["此处疑似误识别为 Shakespere。"],
    }
    res = build_book_glossary_and_index(pages, custom_terms=("悲剧结构",))
    terms = {e.term: e for e in res.entries}
    assert "红楼梦" in terms
    assert terms["红楼梦"].formatted_page_ranges == "1, 3"
    assert "悲剧结构" in terms
    assert len(res.drift_candidates) == 1
    assert res.drift_candidates[0].canonical_term == "Shakespeare"
    assert res.drift_candidates[0].variant_term == "Shakespere"
    assert "# Index" in res.to_markdown_index()
    assert 'epub:type="index"' in res.to_html_index()


def test_isbn_validation_and_distribution_readiness() -> None:
    assert validate_isbn("978-0-306-40615-7")[0] is True
    assert validate_isbn("978-0-306-40615-8")[0] is False
    assert validate_isbn("0-306-40615-2")[0] is True
    assert validate_isbn("0-306-40615-9")[0] is False

    pkg = ExportPackageSnapshot(
        title="江南旧事",
        author="沈从文",
        language="zh-Hans",
        isbn="978-0-306-40615-7",
        file_size_mb=12.5,
        cover_width_px=1600,
        cover_height_px=2400,
        epub_version="3.0",
        toc_depth=2,
        uses_vertical_rl=True,
    )
    results = evaluate_distribution_readiness(pkg)
    assert len(results) == 5
    assert all(r.is_ready for r in results)
    weread = next(r for r in results if r.channel == DistributionChannel.WECHAT_READ)
    assert any("vertical-rl" in w for w in weread.warnings)

    bad_pkg = ExportPackageSnapshot(
        title="",
        author="",
        language="",
        isbn="978-0-306-40615-8",
        file_size_mb=250.0,
        epub_version="2.0",
    )
    bad_res = evaluate_distribution_readiness(bad_pkg)
    assert all(not r.is_ready for r in bad_res)
