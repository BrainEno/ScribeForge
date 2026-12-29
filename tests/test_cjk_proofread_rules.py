"""Comprehensive unit and adversarial tests for CJK typography & OCR scanno rules (#330)."""

from __future__ import annotations

import pytest

from scribeforge.domain.cjk_proofread_rules import (
    ProofreadRuleCategory,
    RuleSeverity,
    audit_book_typography,
    audit_page_typography,
    normalize_cjk_chapter_heading,
)
from scribeforge.domain.content import LineRole, VerifiedBook, VerifiedPage


def _make_book(pages_lines: list[list[tuple[str, LineRole]]]) -> VerifiedBook:
    pages: list[VerifiedPage] = []
    for idx, items in enumerate(pages_lines, start=1):
        lines = tuple(text for text, _ in items)
        roles = tuple(role for _, role in items)
        pages.append(
            VerifiedPage(
                page_index=idx,
                lines=lines,
                printed_label=str(idx),
                line_roles=roles,
            )
        )
    return VerifiedBook(title="测试文学作品", pages=tuple(pages))


class TestDoubleDashDegradation:
    def test_flags_single_em_dash_between_cjk_clauses(self) -> None:
        book = _make_book(
            [
                [
                    ("他停下脚步—窗外忽然下起大雨。", LineRole.BODY),
                    ("这正是他所害怕的事--没有人回答。", LineRole.BODY),
                ]
            ]
        )
        report = audit_book_typography(book)
        dash_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.DASH_DEGRADATION
        ]
        assert len(dash_findings) >= 2
        assert all(f.suggested_text == "——" for f in dash_findings)
        assert dash_findings[0].matched_text == "—"
        assert dash_findings[1].matched_text == "--"

    def test_flags_cjk_yi_used_as_degraded_dash(self) -> None:
        book = _make_book(
            [
                [
                    ("他低声说道，一一这并非偶然。", LineRole.BODY),
                    ("夜色渐深，—远处传来钟声。", LineRole.BODY),
                ]
            ]
        )
        report = audit_book_typography(book)
        dash_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.DASH_DEGRADATION
        ]
        assert len(dash_findings) >= 2
        assert any(f.matched_text == "一一" for f in dash_findings)
        assert any(f.matched_text == "—" for f in dash_findings)

    @pytest.mark.parametrize(
        "clean_sentence",
        [
            "这是一个完全正常的中文句子。",
            "他一边走，一边回想起昨天的事情。",
            "请把这些条目一一列举出来。",
            "两者之间存在一一对应的关系。",
            "她一再叮嘱大家务必准时到达。",
            "我们一定要坚持到底，绝对不能放弃。",
            "他独自站在门口——谁也没有说话。",
            "第一卷——序言部分已经校对完毕。",
            "价格在100-200元之间波动。",
        ],
    )
    def test_does_not_false_positive_on_valid_cjk_idioms_or_proper_double_dash(
        self, clean_sentence: str
    ) -> None:
        book = _make_book([[(clean_sentence, LineRole.BODY)]])
        report = audit_book_typography(book)
        dash_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.DASH_DEGRADATION
        ]
        assert dash_findings == [], f"Unexpected finding for {clean_sentence!r}: {dash_findings}"


class TestClosingQuoteMisread:
    def test_flags_digit_9_and_99_and_single_quote_after_cjk_sentence_punctuation(self) -> None:
        book = _make_book(
            [
                [
                    ("“你真的要走吗？9他轻声问道。", LineRole.BODY),
                    ("“绝不可能。99她猛地站起身。", LineRole.BODY),
                    ("“快看窗外！’孩子指着天空喊道。", LineRole.BODY),
                ]
            ]
        )
        report = audit_book_typography(book)
        quote_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.CLOSING_QUOTE_MISREAD
        ]
        assert len(quote_findings) == 3
        assert {f.matched_text for f in quote_findings} == {"9", "99", "’"}
        assert all(f.suggested_text == "”" for f in quote_findings)
        assert all(f.severity in (RuleSeverity.HIGH, RuleSeverity.MEDIUM) for f in quote_findings)

    @pytest.mark.parametrize(
        "clean_sentence",
        [
            "1999年冬天，他在哈尔滨度过了三个月。",
            "全书共分为9章，每章约99页。",
            "温度降至3.9度，湿度达到99%。",
            "他说：“明天上午9点出发。”",
            "It's a classic novel, and he didn't hesitate.",
            "‘这只是个开始，’她补充道。",
        ],
    )
    def test_does_not_false_positive_on_real_numbers_or_english_apostrophes(
        self, clean_sentence: str
    ) -> None:
        book = _make_book([[(clean_sentence, LineRole.BODY)]])
        report = audit_book_typography(book)
        quote_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.CLOSING_QUOTE_MISREAD
        ]
        assert quote_findings == [], f"Unexpected finding for {clean_sentence!r}: {quote_findings}"


class TestColonWidthMixing:
    def test_flags_ascii_colon_in_cjk_dialogue_and_narration(self) -> None:
        book = _make_book(
            [
                [
                    ("老张抬起头说:“今晚风太大了。”", LineRole.BODY),
                    ("注意:请先核对目录页码。", LineRole.BODY),
                ]
            ]
        )
        report = audit_book_typography(book)
        colon_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.COLON_WIDTH_MIX
        ]
        assert len(colon_findings) == 2
        assert all(f.matched_text == ":" for f in colon_findings)
        assert all(f.suggested_text == "：" for f in colon_findings)

    @pytest.mark.parametrize(
        "clean_sentence",
        [
            "请访问 https://example.com/books/v1 获取勘误表。",
            "列车于 12:30:45 准点驶入站台。",
            "屏幕比例为 16:9，分辨率清晰。",
            "Note: this edition follows the 1963 London printing.",
            "老张抬起头说：“今晚风太大了。”",
        ],
    )
    def test_does_not_false_positive_on_urls_times_ratios_or_english(
        self, clean_sentence: str
    ) -> None:
        book = _make_book([[(clean_sentence, LineRole.BODY)]])
        report = audit_book_typography(book)
        colon_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.COLON_WIDTH_MIX
        ]
        assert colon_findings == [], f"Unexpected finding for {clean_sentence!r}: {colon_findings}"


class TestChapterHeadingNormalization:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("第  一  章  出发", "第一章 出发"),
            ("第 12 章   漫长的告别", "第12章 漫长的告别"),
            ("第　四　回　夜雨", "第四回 夜雨"),
            ("卷  三  南方纪事", "卷三 南方纪事"),
            ("第 二 节", "第二节"),
        ],
    )
    def test_normalizes_irregular_cjk_chapter_heading_whitespace(
        self, raw: str, expected: str
    ) -> None:
        assert normalize_cjk_chapter_heading(raw) == expected

    @pytest.mark.parametrize(
        "already_clean",
        [
            "第一章 出发",
            "第12章 漫长的告别",
            "第四回",
            "卷三 南方纪事",
            "Chapter 1 Introduction",
            "他在第一章中提到了一座老房子。",
            "",
            "   ",
        ],
    )
    def test_returns_none_for_clean_headings_or_ordinary_prose(self, already_clean: str) -> None:
        assert normalize_cjk_chapter_heading(already_clean) is None

    def test_book_audit_collects_heading_suggestions_and_findings(self) -> None:
        book = _make_book(
            [
                [
                    ("第  一  章   荒原", LineRole.HEADING),
                    (
                        "正文内容中提到第 一 章不应被误判为独立标题行，但标题行会被检出。",
                        LineRole.BODY,
                    ),
                ]
            ]
        )
        report = audit_book_typography(book)
        assert len(report.heading_suggestions) == 1
        suggestion = report.heading_suggestions[0]
        assert suggestion.page_index == 1
        assert suggestion.line_index == 0
        assert suggestion.original_title == "第  一  章   荒原"
        assert suggestion.normalized_title == "第一章 荒原"
        heading_findings = [
            f for f in report.findings if f.category is ProofreadRuleCategory.CHAPTER_HEADING_SPACE
        ]
        assert len(heading_findings) == 1
        assert heading_findings[0].suggested_text == "第一章 荒原"


class TestAuditReportIntegrityAndSerialization:
    def test_audit_is_strictly_non_destructive(self) -> None:
        original_lines = (
            "第  一  章  风暴",
            "他说:“快走吧！9窗外—电闪雷鸣。",
        )
        book = _make_book(
            [
                [
                    (original_lines[0], LineRole.HEADING),
                    (original_lines[1], LineRole.BODY),
                ]
            ]
        )
        report = audit_book_typography(book)
        assert book.pages[0].lines == original_lines
        assert report.summary.total_pages == 1
        assert report.summary.total_lines == 2
        assert report.summary.total_findings >= 4
        assert report.summary.affected_pages == 1
        assert report.summary.heading_normalization_count == 1

        payload = report.to_dict()
        assert payload["book_title"] == "测试文学作品"
        assert payload["summary"]["total_findings"] == report.summary.total_findings
        assert len(payload["findings"]) == len(report.findings)
        assert len(payload["heading_suggestions"]) == 1

    def test_empty_book_returns_clean_zero_summary(self) -> None:
        empty_book = VerifiedBook(title="空书", pages=())
        report = audit_book_typography(empty_book)
        assert report.summary.total_pages == 0
        assert report.summary.total_lines == 0
        assert report.summary.total_findings == 0
        assert report.summary.findings_per_100_lines == 0.0
        assert report.findings == ()
        assert report.heading_suggestions == ()

    def test_audit_page_typography_handles_missing_roles_gracefully(self) -> None:
        page = VerifiedPage(
            page_index=3,
            lines=("第  二  章  归途", "她问:“你还好吗？9"),
            line_roles=(),
        )
        findings, heading_suggestions = audit_page_typography(page)
        assert len(findings) >= 2
        assert len(heading_suggestions) == 1
        assert all(f.page_index == 3 for f in findings)
