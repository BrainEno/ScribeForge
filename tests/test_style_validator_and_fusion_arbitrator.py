"""Comprehensive tests for publishing style validator & multi-engine OCR arbitrator."""

from __future__ import annotations

from scribeforge.domain.ocr_engine_fusion_arbitrator import (
    ArbitrationOutcome,
    EngineCandidate,
    arbitrate_line,
    arbitrate_page,
    score_candidate,
)
from scribeforge.domain.publishing_style_validator import (
    ChapterDocument,
    StyleRuleCode,
    validate_publishing_style,
)


def test_publishing_style_validator_clean_book() -> None:
    chapters = [
        ChapterDocument(
            chapter_number=1,
            title="导论",
            markdown_body="# 导论\n\n## 背景\n\n详见第2章。插图如下：![明代刻本版式示意图](fig1.png)\n",
        ),
        ChapterDocument(
            chapter_number=2,
            title="正文",
            markdown_body="# 正文\n\n「这是规范的直角引号。」《红楼梦》研究（初版）。\n",
        ),
    ]
    report = validate_publishing_style(chapters)
    assert report.is_publishable is True
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.accessibility_score == 100.0
    assert report.typography_score == 100.0
    assert "出版排版与无障碍合规校验报告" in report.to_markdown()


def test_publishing_style_validator_detects_all_issue_types() -> None:
    chapters = [
        ChapterDocument(
            chapter_number=1,
            title="问题章",
            markdown_body=(
                "# 一级标题\n\n### 跳级三级标题\n\n"
                "参见第99章。See Chapter 88.\n\n\n\n"
                "这里混用了“弯引号”和「直角引号」，且《书名号未闭合。\n"
                "![image](fig1.png) ![](fig2.png)\n"
            ),
        ),
        ChapterDocument(
            chapter_number=1,  # duplicate chapter number
            title="空章",
            markdown_body="   ",
        ),
    ]
    report = validate_publishing_style(chapters)
    assert report.is_publishable is False
    codes = {i.code for i in report.issues}
    assert StyleRuleCode.DUPLICATE_CHAPTER_NUMBER in codes
    assert StyleRuleCode.EMPTY_CHAPTER in codes
    assert StyleRuleCode.HEADING_LEVEL_SKIP in codes
    assert StyleRuleCode.BROKEN_CROSS_REFERENCE in codes
    assert StyleRuleCode.MISSING_IMAGE_ALT in codes
    assert StyleRuleCode.MIXED_QUOTE_STYLES in codes
    assert StyleRuleCode.UNBALANCED_BRACKETS in codes
    assert StyleRuleCode.EXCESSIVE_BLANK_LINES in codes
    assert report.accessibility_score == 0.0
    assert report.typography_score < 60.0
    assert "问题明细" in report.to_markdown()


def test_score_candidate_penalties() -> None:
    empty = score_candidate(EngineCandidate("paddle", "   ", 0.99))
    assert empty.composite_score == 0.0
    assert "empty_text" in empty.penalties

    mojibake = score_candidate(EngineCandidate("surya", "1955\ufffd\ufffd乱码", 0.90))
    assert "replacement_or_control_char" in mojibake.penalties
    assert mojibake.composite_score < 0.50

    gibberish = score_candidate(EngineCandidate("tess", "||~~^^ broken (line", 0.85))
    assert "gibberish_symbol_run" in gibberish.penalties
    assert any(p.startswith("unbalanced_pairs") for p in gibberish.penalties)

    fragmented = score_candidate(EngineCandidate("tess", "t h e b o o k is", 0.85))
    assert "fragmented_single_chars" in fragmented.penalties


def test_arbitrate_line_outcomes_and_page_report() -> None:
    # Empty candidates
    none_dec = arbitrate_line(0, [])
    assert none_dec.outcome == ArbitrationOutcome.ESCALATE_REVIEW

    # Single clean candidate
    single_ok = arbitrate_line(1, [EngineCandidate("paddle", "清晰正文", 0.94)])
    assert single_ok.outcome == ArbitrationOutcome.AUTO_ACCEPT

    # Unanimous multi-engine
    unanimous = arbitrate_line(
        2,
        [
            EngineCandidate("paddle", "春风又绿江南岸", 0.82),
            EngineCandidate("surya", "春风又绿江南岸", 0.78),
        ],
    )
    assert unanimous.outcome == ArbitrationOutcome.AUTO_ACCEPT
    assert unanimous.agreement_ratio == 1.0

    # High-margin winner over corrupted runner-up
    margin_win = arbitrate_line(
        3,
        [
            EngineCandidate("paddle", "明月何时照我还", 0.95),
            EngineCandidate("surya", "明月\ufffd时照我还", 0.88),
        ],
    )
    assert margin_win.outcome == ArbitrationOutcome.AUTO_ACCEPT
    assert margin_win.selected_engine == "paddle"

    # Close agreement with slight diff -> prefer with flag
    flagged = arbitrate_line(
        4,
        [
            EngineCandidate("paddle", "这是民国二十三年排印本正文。", 0.86),
            EngineCandidate("surya", "这是民国二十三年排印本正文,", 0.84),
        ],
    )
    assert flagged.outcome == ArbitrationOutcome.PREFER_WITH_FLAG

    # Strong disagreement -> escalate
    disagree = arbitrate_line(
        5,
        [
            EngineCandidate("paddle", "完全不同的一段文字", 0.81),
            EngineCandidate("surya", "另一段毫无关系的输出", 0.79),
        ],
    )
    assert disagree.outcome == ArbitrationOutcome.ESCALATE_REVIEW

    # Corrupt winner -> escalate
    corrupt = arbitrate_line(
        6,
        [
            EngineCandidate("paddle", "乱码\ufffd输出", 0.90),
            EngineCandidate("surya", "乱码\ufffd另输出", 0.88),
        ],
    )
    assert corrupt.outcome == ArbitrationOutcome.ESCALATE_REVIEW

    page_report = arbitrate_page(
        1,
        [
            [EngineCandidate("paddle", "一致行", 0.90), EngineCandidate("surya", "一致行", 0.89)],
            [
                EngineCandidate("paddle", "微差行。", 0.85),
                EngineCandidate("surya", "微差行,", 0.83),
            ],
            [EngineCandidate("paddle", "甲内容", 0.75), EngineCandidate("surya", "乙内容", 0.74)],
        ],
    )
    assert page_report.auto_accepted == 1
    assert page_report.flagged == 1
    assert page_report.escalated == 1
    assert page_report.automation_rate == round(1 / 3, 4)
    assert page_report.engine_win_counts["paddle"] == 3
