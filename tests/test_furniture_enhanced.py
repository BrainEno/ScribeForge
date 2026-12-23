"""Tests for enhanced page-furniture detection: head+folio, fuzzy OCR jitter, small top notes."""

from __future__ import annotations

from scribeforge.domain.furniture import (
    REASON_PAGE_NUMBER,
    REASON_REPEATED_IN_MARGIN,
    REASON_SMALL_TOP_NOTE,
    detect_page_furniture,
)
from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    PageDirection,
    PageOCRResult,
)


def _line(
    text: str,
    *,
    x: float = 0.1,
    y: float = 0.2,
    width: float = 0.8,
    height: float = 0.04,
) -> OCRLine:
    return OCRLine(text, BoundingBox(x, y, width, height), ())


def _page(
    lines: list[OCRLine],
    *,
    page_index: int,
    blocks: tuple[OCRBlock, ...] = (),
) -> PageOCRResult:
    return PageOCRResult(
        page_index=page_index,
        engine="fixture",
        engine_version="1.0",
        lines=tuple(lines),
        blocks=blocks,
        direction=PageDirection.HORIZONTAL_LR,
    )


def test_prefix_folio_and_head_with_embedded_folio_are_both_detected() -> None:
    pages = {
        0: _page(
            [
                _line("第一章 导论 12", y=0.03, height=0.025),
                _line("正文第一页第一行内容，用于撑开中位数行高。", y=0.15),
                _line("正文第一页第二行内容，继续展开论述。", y=0.22),
                _line("正文第一页第三行内容，结尾。", y=0.29),
            ],
            page_index=0,
        ),
        1: _page(
            [
                _line("13 - 第一章 导论", y=0.03, height=0.025),
                _line("正文第二页第一行内容，用于撑开中位数行高。", y=0.15),
                _line("正文第二页第二行内容，继续展开论述。", y=0.22),
                _line("正文第二页第三行内容，结尾。", y=0.29),
            ],
            page_index=1,
        ),
        2: _page(
            [
                _line("第一章 导论 14", y=0.03, height=0.025),
                _line("正文第三页第一行内容，用于撑开中位数行高。", y=0.15),
                _line("正文第三页第二行内容，继续展开论述。", y=0.22),
                _line("正文第三页第三行内容，结尾。", y=0.29),
            ],
            page_index=2,
        ),
    }
    findings = detect_page_furniture(pages)
    assert len(findings) == 3
    assert all(items == {0: REASON_PAGE_NUMBER} for items in findings.values())


def test_fuzzy_ocr_jitter_in_running_head_is_still_filtered() -> None:
    pages = {
        0: _page(
            [
                _line("论中国的现代性研究", y=0.03, height=0.038),
                _line("正文第一页第一行，这是正常段落。", y=0.15),
                _line("正文第一页第二行，这是正常段落。", y=0.22),
                _line("正文第一页第三行，这是正常段落。", y=0.29),
            ],
            page_index=0,
        ),
        1: _page(
            [
                _line("论中国约现代性研究", y=0.03, height=0.038),
                _line("正文第二页第一行，这是正常段落。", y=0.15),
                _line("正文第二页第二行，这是正常段落。", y=0.22),
                _line("正文第二页第三行，这是正常段落。", y=0.29),
            ],
            page_index=1,
        ),
        2: _page(
            [
                _line("论中国的现代性研究", y=0.03, height=0.038),
                _line("正文第三页第一行，这是正常段落。", y=0.15),
                _line("正文第三页第二行，这是正常段落。", y=0.22),
                _line("正文第三页第三行，这是正常段落。", y=0.29),
            ],
            page_index=2,
        ),
    }
    findings = detect_page_furniture(pages)
    assert len(findings) == 3
    assert all(items == {0: REASON_REPEATED_IN_MARGIN} for items in findings.values())


def test_small_top_explanatory_notes_filtered_when_corroborated_across_pages() -> None:
    rubrics = [
        "【编者按：此处据一九二四年手稿校订】",
        "【原注：本节讨论南方方言音韵演变】",
        "【提要：以下三段引自晚清地方志钞本】",
    ]
    pages = {
        idx: _page(
            [
                _line(rubric, x=0.25, y=0.04, width=0.5, height=0.022),
                _line(f"第{idx + 1}页正文第一行，字号明显更大。", y=0.16, height=0.04),
                _line(f"第{idx + 1}页正文第二行，继续展开论证。", y=0.23, height=0.04),
                _line(f"第{idx + 1}页正文第三行，结束本页。", y=0.30, height=0.04),
            ],
            page_index=idx,
        )
        for idx, rubric in enumerate(rubrics)
    }
    findings = detect_page_furniture(pages)
    assert len(findings) == 3
    assert all(items == {0: REASON_SMALL_TOP_NOTE} for items in findings.values())


def test_small_top_note_not_triggered_on_single_page_or_title_block() -> None:
    single = {
        0: _page(
            [
                _line("【说明：单页文档顶部小字】", y=0.04, height=0.022),
                _line("正文第一行。", y=0.16, height=0.04),
                _line("正文第二行。", y=0.23, height=0.04),
                _line("正文第三行。", y=0.30, height=0.04),
            ],
            page_index=0,
        )
    }
    assert detect_page_furniture(single) == {}

    titled = {
        idx: _page(
            [
                _line(f"第{idx + 1}节 标题", y=0.04, height=0.022),
                _line("正文第一行。", y=0.16, height=0.04),
                _line("正文第二行。", y=0.23, height=0.04),
                _line("正文第三行。", y=0.30, height=0.04),
            ],
            page_index=idx,
            blocks=(OCRBlock(BlockType.TITLE, BoundingBox(0.1, 0.04, 0.8, 0.022), 0, 1),),
        )
        for idx in range(3)
    }
    assert detect_page_furniture(titled) == {}


def test_extended_margin_band_catches_folio_at_12_percent_from_edge() -> None:
    pages = {
        0: _page(
            [
                _line("12", y=0.11, height=0.015),
                _line("正文第一行。", y=0.20, height=0.04),
                _line("正文第二行。", y=0.27, height=0.04),
            ],
            page_index=0,
        ),
        1: _page(
            [
                _line("13", y=0.11, height=0.015),
                _line("正文第一行。", y=0.20, height=0.04),
                _line("正文第二行。", y=0.27, height=0.04),
            ],
            page_index=1,
        ),
    }
    findings = detect_page_furniture(pages)
    assert len(findings) == 2
    assert all(items == {0: REASON_PAGE_NUMBER} for items in findings.values())
