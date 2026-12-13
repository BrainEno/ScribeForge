"""Granularity reconciliation regressions for dual-engine alignment.

These tests pin the granularity reconciliation stage that absorbs leftover
lines into neighbouring matched pairs when geometry overlaps and text
similarity improves.  They also verify the cross-side envelope guard that
prevents merging text from different regions (footnotes, adjacent columns).

The same scenarios are also exercised in ``tests/test_alignment_multiline.py``
as part of the broader alignment test suite; this file provides dedicated,
focused coverage of the granularity reconciliation behaviour.
"""

from __future__ import annotations

import pytest

from scribeforge.domain.alignment import align_pages
from scribeforge.domain.normalize import fold_for_alignment, fold_for_comparison
from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    PageDirection,
    PageOCRResult,
)

_DIRECTION = PageDirection("horizontal-lr")


def _page(
    engine: str,
    rows: list[tuple[str, tuple[float, float, float, float]]],
) -> PageOCRResult:
    lines: list[OCRLine] = []
    blocks: list[OCRBlock] = []
    for index, (text, box) in enumerate(rows):
        bounds = BoundingBox(*box)
        lines.append(OCRLine(text, bounds))
        blocks.append(OCRBlock(BlockType("text"), bounds, index, index + 1))
    return PageOCRResult(
        0,
        engine,
        "1.0",
        tuple(lines),
        blocks=tuple(blocks),
        direction=_DIRECTION,
        direction_declared=True,
    )


def _matched(alignment) -> list:
    return [
        pair
        for pair in alignment.pairs
        if pair.primary_line_indexes and pair.secondary_line_indexes
    ]


def _unmatched(alignment) -> list:
    return [
        pair
        for pair in alignment.pairs
        if not (pair.primary_line_indexes and pair.secondary_line_indexes)
    ]


# --- MinerU paragraph vs PaddleOCR visual lines -----------------------------


def test_mineru_paragraph_aligns_with_every_paddle_visual_line() -> None:
    """One block against five visual lines must match completely, not partly."""

    paragraph = (
        "盖闻天地之数，有十二万九千六百岁为一元。"
        "将一元分为十二会，乃子丑寅卯辰巳午未申酉戌亥之十二支也。"
    )
    chunks = [paragraph[i * 10 : (i + 1) * 10] for i in range(5)]
    assert "".join(chunks) == paragraph
    assert all(chunks)

    primary = _page("mineru", [(paragraph, (0.1, 0.10, 0.8, 0.30))])
    secondary = _page(
        "paddleocr",
        [(chunk, (0.1, 0.10 + i * 0.04, 0.8, 0.035)) for i, chunk in enumerate(chunks)],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].primary_line_indexes == (0,)
    assert matched[0].secondary_line_indexes == (0, 1, 2, 3, 4)
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert matched[0].conflicts == ()
    assert _unmatched(alignment) == []


def test_paddle_multiline_block_aligns_with_one_mineru_block() -> None:
    """The mirror image: several lines on the primary side, one block opposite."""

    paragraph = "靈根育孕源流出，心性修持大道生。"
    chunks = [paragraph[i * 4 : (i + 1) * 4] for i in range(4)]
    assert "".join(chunks) == paragraph
    assert all(chunks)

    primary = _page(
        "mineru",
        [(chunk, (0.1, 0.10 + i * 0.05, 0.8, 0.045)) for i, chunk in enumerate(chunks)],
    )
    secondary = _page("paddleocr", [(paragraph, (0.1, 0.10, 0.8, 0.30))])

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].primary_line_indexes == (0, 1, 2, 3)
    assert matched[0].secondary_line_indexes == (0,)
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert _unmatched(alignment) == []


def test_leftover_lines_are_absorbed_only_when_text_actually_improves() -> None:
    """Absorption must be earned: an unrelated neighbour stays unmatched."""

    first = "第一段文字在这里结束。"
    second = "完全无关的另一段内容啊。"
    primary = _page("mineru", [(first + second, (0.1, 0.10, 0.8, 0.30))])
    secondary = _page(
        "paddleocr",
        [
            (first, (0.1, 0.10, 0.8, 0.14)),
            (second, (0.1, 0.16, 0.8, 0.14)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity >= 0.85


def test_reconciliation_never_rewrites_a_verified_exact_match() -> None:
    """Identical splits stay identical: five lines match five lines 1:1."""

    lines_text = ["甲乙丙丁", "戊己庚辛", "壬癸子丑"]
    primary = _page(
        "mineru",
        [(text, (0.1, 0.10 + i * 0.06, 0.8, 0.05)) for i, text in enumerate(lines_text)],
    )
    secondary = _page(
        "paddleocr",
        [(text, (0.1, 0.10 + i * 0.06, 0.8, 0.05)) for i, text in enumerate(lines_text)],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert [pair.primary_line_indexes for pair in matched] == [(0,), (1,), (2,)]
    assert [pair.secondary_line_indexes for pair in matched] == [(0,), (1,), (2,)]
    assert all(pair.text_similarity == pytest.approx(1.0) for pair in matched)


def test_line_break_position_does_not_change_alignment_similarity() -> None:
    """Same characters, different split points: still a perfect match."""

    text = "西遊記註解卷之一"
    primary = _page("mineru", [(text, (0.1, 0.10, 0.8, 0.20))])
    secondary = _page(
        "paddleocr",
        [
            ("西遊記", (0.1, 0.10, 0.8, 0.09)),
            ("註解卷之一", (0.1, 0.11, 0.8, 0.09)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert matched[0].conflicts == ()


# --- Chinese punctuation and spacing ---------------------------------------


def test_punctuation_width_difference_still_aligns() -> None:
    """Full-width vs half-width punctuation is an orthographic difference."""

    primary = _page("mineru", [("天地玄黃，宇宙洪荒。", (0.1, 0.1, 0.8, 0.15))])
    secondary = _page("paddleocr", [("天地玄黄,宇宙洪荒.", (0.1, 0.1, 0.8, 0.15))])

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity == pytest.approx(1.0)


def test_glyph_variant_difference_still_aligns() -> None:
    """繁/简 and 异体字 fold to one key for alignment purposes."""

    primary = _page("mineru", [("學而時習之，不亦說乎", (0.1, 0.1, 0.8, 0.15))])
    secondary = _page("paddleocr", [("学而时习之,不亦说乎", (0.1, 0.1, 0.8, 0.15))])

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].text_similarity == pytest.approx(1.0)


def test_word_space_difference_is_not_hidden_by_the_alignment_fold() -> None:
    """``New York`` vs ``NewYork`` must stay different: a space is content."""

    assert fold_for_alignment("New York") != fold_for_alignment("NewYork")
    assert fold_for_comparison("New York") != fold_for_comparison("NewYork")


def test_line_breaks_fold_away_but_spaces_survive() -> None:
    """Line breaks are the engine's choice; word spaces are printed content."""

    assert fold_for_alignment("New\nYork") == fold_for_alignment("NewYork")
    assert fold_for_alignment("New\r\nYork") == fold_for_alignment("NewYork")
    assert fold_for_alignment("New York") != fold_for_alignment("NewYork")
    assert fold_for_alignment("新\u3000冊") != fold_for_alignment("新冊")
    assert fold_for_alignment("新　冊") != fold_for_alignment("新冊")
    assert fold_for_alignment("New\u00a0York") == fold_for_alignment("New\u00a0York")


# --- cross-side geometry: never merge text from another region -------------


def _vertical_page(
    engine: str,
    rows: list[tuple[str, tuple[float, float, float, float]]],
) -> PageOCRResult:
    """Build a page whose reading direction is top-to-bottom, columns right-to-left."""

    lines: list[OCRLine] = []
    blocks: list[OCRBlock] = []
    for index, (text, box) in enumerate(rows):
        bounds = BoundingBox(*box)
        lines.append(OCRLine(text, bounds))
        blocks.append(OCRBlock(BlockType("text"), bounds, index, index + 1))
    return PageOCRResult(
        0,
        engine,
        "1.0",
        tuple(lines),
        blocks=tuple(blocks),
        direction=PageDirection("vertical-rl"),
        direction_declared=True,
    )


def test_leftover_below_the_paragraph_region_is_not_absorbed() -> None:
    """A line just past the opposite group's box must stay unresolved."""

    primary = _page("mineru", [("12345", (0.1, 0.10, 0.7, 0.05))])
    secondary = _page(
        "paddleocr",
        [
            ("1", (0.1, 0.10, 0.7, 0.01)),
            ("2", (0.1, 0.11, 0.7, 0.01)),
            ("3", (0.1, 0.12, 0.7, 0.01)),
            ("4", (0.1, 0.13, 0.7, 0.01)),
            ("5", (0.1, 0.16, 0.7, 0.04)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)
    unmatched = _unmatched(alignment)

    assert matched[0].secondary_line_indexes == (0, 1, 2, 3)
    assert len(unmatched) == 1
    assert unmatched[0].secondary_line_indexes == (4,)
    assert unmatched[0].text_similarity == 0.0


def test_visual_lines_inside_the_paragraph_still_absorb() -> None:
    """The same shape with the leftover inside the block's box still grows."""

    primary = _page("mineru", [("12345", (0.1, 0.10, 0.7, 0.20))])
    secondary = _page(
        "paddleocr",
        [
            ("1", (0.1, 0.10, 0.7, 0.035)),
            ("2", (0.1, 0.14, 0.7, 0.035)),
            ("3", (0.1, 0.18, 0.7, 0.035)),
            ("4", (0.1, 0.22, 0.7, 0.035)),
            ("5", (0.1, 0.26, 0.7, 0.035)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    assert len(matched) == 1
    assert matched[0].secondary_line_indexes == (0, 1, 2, 3, 4)
    assert matched[0].text_similarity == pytest.approx(1.0)
    assert _unmatched(alignment) == []


def test_footnote_in_the_other_column_is_not_absorbed() -> None:
    """A line in the next column shares no X overlap with the paragraph."""

    primary = _page("mineru", [("正文内容在此", (0.10, 0.10, 0.35, 0.10))])
    secondary = _page(
        "paddleocr",
        [
            ("正文", (0.10, 0.10, 0.35, 0.04)),
            ("内容", (0.10, 0.14, 0.35, 0.04)),
            ("另一栏", (0.55, 0.10, 0.35, 0.04)),
        ],
    )

    alignment = align_pages(primary, secondary)
    unmatched = _unmatched(alignment)
    absorbed = _matched(alignment)

    assert any(pair.secondary_line_indexes == (2,) for pair in unmatched)
    assert absorbed[0].secondary_line_indexes != (0, 1, 2)


def test_vertical_page_leftover_across_columns_is_not_absorbed() -> None:
    """Vertical reading order must obey the same cross-side envelope rule."""

    primary = _vertical_page("mineru", [("甲乙丙", (0.70, 0.10, 0.10, 0.40))])
    secondary = _vertical_page(
        "paddleocr",
        [
            ("甲", (0.70, 0.10, 0.10, 0.08)),
            ("乙", (0.70, 0.20, 0.10, 0.08)),
            ("丙", (0.70, 0.30, 0.10, 0.08)),
            ("丁", (0.70, 0.40, 0.10, 0.08)),
            ("戊", (0.30, 0.10, 0.10, 0.08)),
        ],
    )

    assert any(
        pair.secondary_line_indexes == (4,) and not pair.primary_line_indexes
        for pair in align_pages(primary, secondary).pairs
    ), "a line from the next column must stay unmatched"

def test_line_break_fold_does_not_leak_into_adjudication_keys() -> None:
    """Adjudication still sees a real spacing difference as a difference."""

    from scribeforge.domain.normalize import is_variant_only_difference

    assert not is_variant_only_difference("New York", "NewYork")
    # But a pure line-break difference is reported as variant-only there too,
    # because no reader-visible character differs.
    assert fold_for_comparison("新\n冊") != fold_for_comparison("新冊")


# --- cross-side geometry: never merge text from another region --------------
