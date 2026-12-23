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


# ---------------------------------------------------------------------------
# Engineering rework tests: strict false-positive protection across 10 cases
# ---------------------------------------------------------------------------


def _mk_page(page_index: int, specs: list[tuple[str, float, float]]) -> PageOCRResult:
    return _page(
        [_line(t, x=0.10, y=y, width=0.70, height=h) for t, y, h in specs],
        page_index=page_index,
    )


def test_similar_chapter_headers_with_different_ordinals_are_never_deleted() -> None:
    """Distinct chapter titles like 第一章/第二章/第三章 must never fuzzy-merge."""

    pages = {
        0: _mk_page(
            0,
            [
                ("第一章 春风十里", 0.04, 0.025),
                ("正文第一段第一行。", 0.16, 0.025),
                ("正文第一段第二行。", 0.22, 0.025),
                ("正文第一段第三行。", 0.28, 0.025),
            ],
        ),
        1: _mk_page(
            1,
            [
                ("第二章 春风十里", 0.04, 0.025),
                ("正文第二段第一行。", 0.16, 0.025),
                ("正文第二段第二行。", 0.22, 0.025),
                ("正文第二段第三行。", 0.28, 0.025),
            ],
        ),
        2: _mk_page(
            2,
            [
                ("第三章 春风十里", 0.04, 0.025),
                ("正文第三段第一行。", 0.16, 0.025),
                ("正文第三段第二行。", 0.22, 0.025),
                ("正文第三段第三行。", 0.28, 0.025),
            ],
        ),
        3: _mk_page(
            3,
            [
                ("Chapter 1: The Beginning", 0.04, 0.025),
                ("Body line one.", 0.16, 0.025),
                ("Body line two.", 0.22, 0.025),
                ("Body line three.", 0.28, 0.025),
            ],
        ),
        4: _mk_page(
            4,
            [
                ("Chapter 2: The Beginning", 0.04, 0.025),
                ("Body line four.", 0.16, 0.025),
                ("Body line five.", 0.22, 0.025),
                ("Body line six.", 0.28, 0.025),
            ],
        ),
        5: _mk_page(
            5,
            [
                ("Chapter 3: The Beginning", 0.04, 0.025),
                ("Body line seven.", 0.16, 0.025),
                ("Body line eight.", 0.22, 0.025),
                ("Body line nine.", 0.28, 0.025),
            ],
        ),
    }
    detected = detect_page_furniture(pages)
    for page_idx in range(6):
        assert 0 not in detected.get(page_idx, {}), f"chapter title deleted on page {page_idx}"


def test_large_chapter_title_matching_running_head_is_preserved() -> None:
    """A chapter title in larger font matching the running head must not be deleted."""

    pages = {
        0: _mk_page(
            0,
            [
                ("红楼梦第一回", 0.05, 0.042),  # 1.68x median body height -> heading
                ("甄士隐梦幻识通灵。", 0.16, 0.025),
                ("贾雨村风尘怀闺秀。", 0.22, 0.025),
                ("此开卷第一回也。", 0.28, 0.025),
            ],
        ),
        1: _mk_page(
            1,
            [
                ("红楼梦第一回", 0.03, 0.020),  # actual running head
                ("正文第二页第一行。", 0.16, 0.025),
                ("正文第二页第二行。", 0.22, 0.025),
                ("正文第二页第三行。", 0.28, 0.025),
            ],
        ),
        2: _mk_page(
            2,
            [
                ("红楼梦第一回", 0.03, 0.020),
                ("正文第三页第一行。", 0.16, 0.025),
                ("正文第三页第二行。", 0.22, 0.025),
                ("正文第三页第三行。", 0.28, 0.025),
            ],
        ),
        3: _mk_page(
            3,
            [
                ("红楼梦第一回", 0.03, 0.020),
                ("正文第四页第一行。", 0.16, 0.025),
                ("正文第四页第二行。", 0.22, 0.025),
                ("正文第四页第三行。", 0.28, 0.025),
            ],
        ),
    }
    detected = detect_page_furniture(pages)
    assert 0 not in detected.get(0, {}), "large chapter heading was falsely removed"
    for p in (1, 2, 3):
        assert 0 in detected.get(p, {})


def test_multiline_small_editorial_note_at_top_is_preserved() -> None:
    """Real multi-line small-font editorial notes at top of page must not be shredded."""

    # Establish a book-wide small top band on pages 0..2, then put a genuine
    # 2-line tightly spaced small editorial note at the top of page 3.
    pages = {
        0: _mk_page(
            0,
            [
                ("卷一 说明", 0.03, 0.015),
                ("正文甲。", 0.15, 0.025),
                ("正文乙。", 0.21, 0.025),
                ("正文丙。", 0.27, 0.025),
            ],
        ),
        1: _mk_page(
            1,
            [
                ("卷二 说明", 0.03, 0.015),
                ("正文丁。", 0.15, 0.025),
                ("正文戊。", 0.21, 0.025),
                ("正文己。", 0.27, 0.025),
            ],
        ),
        2: _mk_page(
            2,
            [
                ("卷三 说明", 0.03, 0.015),
                ("正文庚。", 0.15, 0.025),
                ("正文辛。", 0.21, 0.025),
                ("正文壬。", 0.27, 0.025),
            ],
        ),
        3: _mk_page(
            3,
            [
                ("编者按：本节依据初版校订，", 0.04, 0.015),
                ("保留原有注释与异文说明。", 0.06, 0.015),  # tight gap 0.005 below line 0
                ("正文第一行从这里开始。", 0.16, 0.025),
                ("正文第二行继续展开。", 0.22, 0.025),
                ("正文第三行结束本页。", 0.28, 0.025),
            ],
        ),
    }
    detected = detect_page_furniture(pages)
    assert 0 not in detected.get(3, {}), "first line of editorial note deleted"
    assert 1 not in detected.get(3, {}), "second line of editorial note deleted"


def test_sparse_page_partial_headers_and_isolated_numbers_preserved() -> None:
    """Sparse pages, headers seen only twice, and isolated margin numbers are kept."""

    pages = {
        0: _mk_page(0, [("孤立单行正文", 0.04, 0.025)]),
        1: _mk_page(
            1,
            [
                ("仅出现两页的眉题", 0.03, 0.020),
                ("1984", 0.94, 0.020),  # isolated non-progressing number
                ("正文第一行。", 0.16, 0.025),
                ("正文第二行。", 0.22, 0.025),
            ],
        ),
        2: _mk_page(
            2,
            [
                ("仅出现两页的眉题", 0.03, 0.020),
                ("正文第三行。", 0.16, 0.025),
                ("正文第四行。", 0.22, 0.025),
            ],
        ),
    }
    detected = detect_page_furniture(pages)
    assert detected == {}


def test_folio_prefix_suffix_standalone_and_body_preservation() -> None:
    """Verify prefix/suffix/standalone folios are removed while every body line survives."""

    body_lines = [
        "正文第一段第一句。",
        "正文第一段第二句。",
        "正文第一段第三句。",
    ]
    pages = {
        0: _mk_page(
            0,
            [
                ("10 译林古典丛书", 0.03, 0.020),
                *[(t, 0.16 + i * 0.06, 0.025) for i, t in enumerate(body_lines)],
            ],
        ),
        1: _mk_page(
            1,
            [
                ("译林古典丛书 11", 0.03, 0.020),
                *[(t, 0.16 + i * 0.06, 0.025) for i, t in enumerate(body_lines)],
            ],
        ),
        2: _mk_page(
            2,
            [
                ("12 译林古典丛书", 0.03, 0.020),
                *[(t, 0.16 + i * 0.06, 0.025) for i, t in enumerate(body_lines)],
            ],
        ),
        3: _mk_page(
            3,
            [("13", 0.94, 0.020), *[(t, 0.16 + i * 0.06, 0.025) for i, t in enumerate(body_lines)]],
        ),
        4: _mk_page(
            4,
            [("14", 0.94, 0.020), *[(t, 0.16 + i * 0.06, 0.025) for i, t in enumerate(body_lines)]],
        ),
    }
    detected = detect_page_furniture(pages)
    for p in range(5):
        assert 0 in detected.get(p, {})
        kept = [
            line.text for idx, line in enumerate(pages[p].lines) if idx not in detected.get(p, {})
        ]
        assert kept == body_lines
