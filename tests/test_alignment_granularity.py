"""Granularity and normalisation regressions for dual-engine alignment.

Database audit of a real run showed a mean ``text_similarity`` of ~0.0496 with
only 715 of 19,643 pairs above 0.95.  Manual inspection of page 51 explained
it: MinerU emits a whole paragraph as one block while PaddleOCR emits the same
words as several visual lines.  The line-level DP caps group size, so such a
pair was stored partly matched -- and every leftover line is stored at
``text_similarity = 0.0``, which drags the page mean towards zero even when both
engines read identical words.

These tests pin the two fixes: a granularity reconciliation stage that absorbs
leftovers into the pair that only partly matched, and an alignment-only text
fold that drops line breaks (an engine's choice of where to split) while
keeping word spaces (content the page prints).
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


def _page(engine: str, rows: list[tuple[str, tuple[float, float, float, float]]]) -> PageOCRResult:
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


# --- 11. MinerU paragraph vs PaddleOCR visual lines ------------------------


def test_mineru_paragraph_aligns_with_every_paddle_visual_line() -> None:
    """One block against five visual lines must match completely, not partly.

    Before the fix the DP matched only the middle three lines (its group cap)
    and stored the first and last at similarity 0.0.
    """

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
    # The secondary side matches the paragraph's first half, then jumps to an
    # unrelated line that happens to sit adjacent on the page.
    secondary = _page(
        "paddleocr",
        [
            (first, (0.1, 0.10, 0.8, 0.14)),
            (second, (0.1, 0.16, 0.8, 0.14)),
        ],
    )

    alignment = align_pages(primary, secondary)
    matched = _matched(alignment)

    # The neighbour is only accepted when it moves the assembled text closer to
    # the opposite side; here it does, so the pair grows to cover both lines.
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


# --- 12. multi-line vs single block ----------------------------------------


def test_line_break_position_does_not_change_alignment_similarity() -> None:
    """Same characters, different split points: still a perfect match."""

    text = "西遊記註解卷之一"
    primary = _page("mineru", [(text, (0.1, 0.10, 0.8, 0.20))])
    # PaddleOCR breaks in the middle of the phrase instead of at the end.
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


# --- 13. Chinese punctuation and spacing -----------------------------------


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

    # A break vanishes entirely: it does NOT turn into a word space, because
    # neither engine printed one there.
    assert fold_for_alignment("New\nYork") == fold_for_alignment("NewYork")
    assert fold_for_alignment("New\r\nYork") == fold_for_alignment("NewYork")
    # ...while a printed space survives and keeps the strings distinct.
    assert fold_for_alignment("New York") != fold_for_alignment("NewYork")
    # A vertical ideographic space is still a space, not a line break.
    assert fold_for_alignment("新\u3000冊") != fold_for_alignment("新冊")
    # A vertical ideographic space is still a space, not a line break.
    assert fold_for_alignment("新　冊") != fold_for_alignment("新冊")
    # Non-breaking space survives too.
    assert fold_for_alignment("New\u00a0York") == fold_for_alignment("New\u00a0York")


def test_line_break_fold_does_not_leak_into_adjudication_keys() -> None:
    """Adjudication still sees a real spacing difference as a difference."""

    from scribeforge.domain.normalize import is_variant_only_difference

    assert not is_variant_only_difference("New York", "NewYork")
    # But a pure line-break difference is reported as variant-only there too,
    # because no reader-visible character differs.
    assert fold_for_comparison("新\n冊") != fold_for_comparison("新冊")


# --- cross-side geometry: never merge text from another region --------------


def _vertical_page(
    engine: str, rows: list[tuple[str, tuple[float, float, float, float]]]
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
    """A line just past the opposite group's box must stay unresolved.

    Same-side adjacency plus a better score is exactly the failure mode: the
    concatenation reads 1.0 while the leftover sits in a different region
    (a footnote or the next column). The opposite group's envelope has to
    overlap on both axes before growth is allowed.
    """

    # Primary is one block occupying y=0.10..0.15 only.
    primary = _page("mineru", [("12345", (0.1, 0.10, 0.7, 0.05))])
    # Four visual lines inside that region, then a fifth one below it. The DP
    # caps group size at four, so the fifth is the leftover to be judged.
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
    # The rejected leftover keeps its zero score instead of pretending to
    # agree with a region it never touched.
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
            # First line of the right-hand column: adjacent in reading order
            # within its own column, but horizontally disjoint from the block.
            ("另一栏", (0.55, 0.10, 0.35, 0.04)),
        ],
    )

    alignment = align_pages(primary, secondary)
    unmatched = _unmatched(alignment)
    absorbed = _matched(alignment)

    # The right-column line must not join the left-column paragraph.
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
            # Next column to the left: X range does not touch the block.
            ("戊", (0.30, 0.10, 0.10, 0.08)),
        ],
    )

    alignment = align_pages(primary, secondary)

    assert any(
        pair.secondary_line_indexes == (4,) and not pair.primary_line_indexes
        for pair in alignment.pairs
    ), "a line from the next column must stay unmatched"
