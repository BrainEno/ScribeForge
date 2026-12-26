"""Rebuild paragraphs from OCR lines.

An OCR engine returns *visual* lines: the typesetter's line breaks, not the
author's paragraphs. Exporting one `<p>` per visual line turns every printed line
into a paragraph, so a page of prose arrives as a column of fragments ending
mid-sentence. The six benchmark pages are 36 real paragraphs; re-broken at the
book's measure they are 161 visual lines, which is what the old exporter emitted:
161 `<p>` elements, 14 of them cut through a sentence.

The evidence for a paragraph boundary is the same one a human reader uses:

* **Indentation.** The first line of a paragraph starts further right than the
  body's left margin (Chinese books indent by two characters).
* **A short line.** The last line of a paragraph stops before the right margin,
  because the paragraph ended before the measure did.
* **A gap.** Extra space between lines marks a deliberate separation.
* **Punctuation.** A line ending in 。！？」 closes something; a line ending in ，
  or an ASCII letter has not finished.
* **Block type.** The engine already told us which lines are titles and
  footnotes; those are their own units no matter what the geometry says.

No single rule is trusted on its own. A full-measure line that happens to end in
a full stop is *not* a paragraph end — Chinese typesetters keep going in that
case — so punctuation alone only breaks a line when the geometry agrees (short
line) or is unavailable. Silence about geometry must not produce either extreme:
one paragraph per page or one per line.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from itertools import pairwise

from scribeforge.domain.ocr import BoundingBox, PageDirection

#: Characters that close a sentence, a quoted remark, or a parenthetical.
_TERMINAL_PUNCTUATION = frozenset("。！？；：…!?;:")
#: Closing marks that may follow terminal punctuation and still end a paragraph.
_CLOSING_MARKS = frozenset("”’」』）】》〉〕］\"')]")
#: Ornamental characters used as standalone literary scene-break dividers.
_SCENE_BREAK_CHARS = frozenset("*＊※◇◈◆●○•·▪▫★☆~～—―–-§❖✦✧")


def is_scene_break(text: str) -> bool:
    """True when ``text`` is a standalone literary scene-break ornament (e.g. ``* * *``)."""
    stripped = text.strip()
    if not stripped:
        return False
    compact = "".join(ch for ch in stripped if not ch.isspace())
    if not compact or len(compact) > 15:
        return False
    if not all(ch in _SCENE_BREAK_CHARS for ch in compact):
        return False
    # Require >= 2 characters for ambiguous dash/tilde marks so a stray hyphen never triggers.
    return not (len(compact) == 1 and compact in "-–—―~～·•")


#: How many characters of indentation count as "a new paragraph".
INDENT_CHARACTERS = 1.5
#: A line is "short" when it stops at least this many characters before the measure.
SHORT_LINE_CHARACTERS = 1.5
#: A vertical gap this many times the page's typical gap separates paragraphs.
GAP_RATIO = 1.6


class LineRole(str, Enum):
    """What a line is for, as far as export is concerned."""

    BODY = "body"
    HEADING = "heading"
    FOOTNOTE = "footnote"
    VERSE = "verse"
    BLOCKQUOTE = "blockquote"
    MARGINALIA = "marginalia"
    TABLE = "table"

    @property
    def is_standalone(self) -> bool:
        """A heading, footnote, or marginal note is its own unit."""

        return self in (LineRole.HEADING, LineRole.FOOTNOTE, LineRole.MARGINALIA)


@dataclass(frozen=True, slots=True)
class TextLine:
    """One accepted line, with whatever layout evidence survived verification."""

    text: str
    box: BoundingBox | None = None
    role: LineRole = LineRole.BODY

    @property
    def right(self) -> float:
        assert self.box is not None
        return self.box.x + self.box.width

    @property
    def bottom(self) -> float:
        assert self.box is not None
        return self.box.y + self.box.height


@dataclass(frozen=True, slots=True)
class Paragraph:
    """One paragraph as a reader would see it."""

    role: LineRole
    text: str


@dataclass(frozen=True, slots=True)
class PageMetrics:
    """Per-page layout measurements, derived from the lines themselves.

    Public because paragraph reconstruction and cross-page flow have to agree on
    what "short line" and "indented line" mean. Two copies of that rule would drift,
    and the drift shows up as a paragraph joined on one page and split on the next.
    """

    left_margin: float
    measure_right: float
    character_width: float
    line_gap: float

    @property
    def indent_threshold(self) -> float:
        return self.character_width * INDENT_CHARACTERS

    @property
    def short_threshold(self) -> float:
        return self.character_width * SHORT_LINE_CHARACTERS

    @property
    def gap_threshold(self) -> float:
        return self.line_gap * GAP_RATIO

    def is_short(self, line: TextLine) -> bool:
        """Whether ``line`` stops well before the page's right edge."""

        if line.box is None:
            return False
        return (self.measure_right - line.right) > self.short_threshold

    def is_indented(self, line: TextLine) -> bool:
        """Whether ``line`` starts to the right of the body's left margin."""

        if line.box is None:
            return False
        return (line.box.x - self.left_margin) > self.indent_threshold


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def measure_page(lines: Sequence[TextLine]) -> PageMetrics | None:
    """Measure the page, or report that there is nothing to measure."""

    measured = [(line, line.box) for line in lines if line.box is not None]
    boxes = [box for _, box in measured if box is not None]
    if len(boxes) < 2:
        return None

    left_margin = min(box.x for box in boxes)
    measure_right = max(box.x + box.width for box in boxes)
    positive_heights = sorted(box.height for box in boxes if box.height > 0)
    base_height = positive_heights[0] if positive_heights else 0.0
    single_line_widths: list[float] = []
    multiline_widths: list[float] = []
    for line, box in measured:
        if box is None or not line.text or box.width <= 0:
            continue
        # Paragraph-level OCR engines emit multi-line paragraphs as a single tall
        # bounding box; prefer genuine single-line boxes when present and account
        # for leading (~1.45x line height) when only multi-line boxes exist.
        if base_height > 0 and box.height > base_height * 1.8:
            approx_lines = max(2, round(box.height / (base_height * 1.45)))
            multiline_widths.append((box.width * approx_lines) / len(line.text))
        else:
            single_line_widths.append(box.width / len(line.text))
    widths = single_line_widths or multiline_widths
    character_width = _median(widths) if widths else 0.02

    gaps: list[float] = []
    ordered = sorted(measured, key=lambda pair: (pair[1].y, pair[1].x))
    for (_, previous), (_, current) in pairwise(ordered):
        assert previous is not None and current is not None
        gap = current.y - (previous.y + previous.height)
        if gap >= 0:
            gaps.append(gap)
    line_gap = _median(gaps) if gaps else 0.0

    return PageMetrics(
        left_margin=left_margin,
        measure_right=measure_right,
        character_width=character_width,
        line_gap=line_gap,
    )


def ends_sentence(text: str) -> bool:
    """True when ``text`` closes a sentence, ignoring trailing quotation marks."""

    stripped = text.rstrip()
    while stripped and stripped[-1] in _CLOSING_MARKS:
        stripped = stripped[:-1].rstrip()
    return bool(stripped) and stripped[-1] in _TERMINAL_PUNCTUATION


def _closing_only(text: str) -> bool:
    """True when a line carries nothing but closing marks and punctuation."""

    stripped = text.strip()
    return bool(stripped) and all(
        character in _CLOSING_MARKS or character in _TERMINAL_PUNCTUATION for character in stripped
    )


def _is_latin(character: str) -> bool:
    return character.isascii() and (character.isalnum())


def join_lines(left: str, right: str) -> str:
    """Join two visual lines the way a typesetter would have set them.

    Chinese text is joined with nothing: a paragraph is a continuous run of
    characters and the printed line break carries no information. A break that
    falls inside a Latin word or a number, though, needs a space — the typesetter
    moved the whole word down, so ``两条相碰撞的矢量线（vect`` + ``or）`` must read
    ``vector``, not ``vect or``; here the ``or`` belongs to the next word and the
    two are only separable by that space.
    """

    if not left:
        return right
    if not right:
        return left
    if _is_latin(left[-1]) and _is_latin(right[0]):
        return f"{left} {right}"
    return left + right


#: Maximum width ratio (of body measure) for short poetic/verse lines.
VERSE_MAX_WIDTH_RATIO = 0.72
#: Minimum consecutive lines required to recognise a verse or blockquote block.
MIN_SPECIAL_BLOCK_LINES = 2
#: Minimum left indent (in character widths) for verse/blockquote blocks so
#: consecutive 2-character-indented short prose paragraphs (e.g. dialogue or
#: chapter title lines) are never misclassified as poetry.
BLOCK_INDENT_CHARACTERS = 2.5


def _is_block_indented(line: TextLine, geometry: PageMetrics) -> bool:
    if line.box is None:
        return False
    return (line.box.x - geometry.left_margin) > geometry.character_width * BLOCK_INDENT_CHARACTERS


def classify_layout_roles(
    lines: Sequence[TextLine],
    geometry: PageMetrics | None,
    *,
    vertical: bool,
) -> list[TextLine]:
    """Infer verse (poetry/ballads) and blockquote roles from page geometry.

    Only reclassifies ``LineRole.BODY`` lines that carry bounding boxes on
    horizontal pages when a clear multi-line indented block is observed:

    - **Verse (`LineRole.VERSE`)**: >= 2 consecutive indented short lines
      (stopping well before ``measure_right``, width <= 72% of body measure)
      with consistent left alignment or centering. Line breaks are preserved.
    - **Blockquote (`LineRole.BLOCKQUOTE`)**: >= 2 consecutive lines where
      *every* line is indented past the body left margin (unlike a normal
      paragraph where only line 1 is indented) and at least one line reaches
      prose measure (> 72% of body measure).
    """

    result = list(lines)
    if vertical or geometry is None:
        return result
    measure_width = geometry.measure_right - geometry.left_margin
    if measure_width <= 0.0:
        return result

    n = len(result)
    i = 0
    while i < n:
        line = result[i]
        if (
            line.role is not LineRole.BODY
            or not line.text.strip()
            or line.box is None
            or not _is_block_indented(line, geometry)
        ):
            i += 1
            continue

        # Gather maximal contiguous run of block-indented BODY lines (breaking on
        # vertical gaps so adjacent verse and blockquote blocks stay distinct).
        run_end = i
        while run_end < n:
            cand = result[run_end]
            if (
                cand.role is not LineRole.BODY
                or not cand.text.strip()
                or cand.box is None
                or not _is_block_indented(cand, geometry)
            ):
                break
            if run_end > i:
                prev_box = result[run_end - 1].box
                if (
                    prev_box is not None
                    and geometry.line_gap > 0.0
                    and (cand.box.y - (prev_box.y + prev_box.height)) > geometry.line_gap * 1.6
                ):
                    break
            run_end += 1

        run = result[i:run_end]
        if len(run) >= MIN_SPECIAL_BLOCK_LINES:
            short_flags = [
                item.box is not None
                and geometry.is_short(item)
                and item.box.width <= measure_width * VERSE_MAX_WIDTH_RATIO
                for item in run
            ]

            # Step 1: Identify maximal contiguous sub-runs of >= 2 short indented
            # lines with consistent alignment (left, alternating, or centered) as
            # VERSE so adjacent prose first-lines or blockquotes never absorb them.
            verse_ranges: list[tuple[int, int]] = []
            k = 0
            while k < len(run):
                if not short_flags[k]:
                    k += 1
                    continue
                v_end = k
                while v_end < len(run) and short_flags[v_end]:
                    v_end += 1
                if v_end - k >= MIN_SPECIAL_BLOCK_LINES:
                    sub = run[k:v_end]
                    xs = [item.box.x for item in sub if item.box is not None]
                    centers = [
                        item.box.x + item.box.width / 2.0 for item in sub if item.box is not None
                    ]
                    left_spread = max(xs) - min(xs)
                    center_spread = max(centers) - min(centers)
                    consistent_verse = (
                        left_spread <= max(geometry.character_width * 4.5, 0.10)
                        or center_spread <= 0.08
                    )
                    if consistent_verse:
                        verse_ranges.append((k, v_end))
                k = v_end

            for v_start, v_end in verse_ranges:
                for offset in range(v_start, v_end):
                    item = result[i + offset]
                    result[i + offset] = TextLine(item.text, item.box, LineRole.VERSE)

            # Step 2: Classify any remaining contiguous non-verse sub-runs of >= 2
            # lines that include at least one full-measure line and share a left
            # margin as BLOCKQUOTE; single indented prose lines stay BODY.
            gap_start = 0
            for v_start, v_end in [*verse_ranges, (len(run), len(run))]:
                if v_start - gap_start >= MIN_SPECIAL_BLOCK_LINES:
                    sub = run[gap_start:v_start]
                    has_full = any(not flag for flag in short_flags[gap_start:v_start])
                    xs = [item.box.x for item in sub if item.box is not None]
                    left_spread = max(xs) - min(xs)
                    if has_full and left_spread <= max(geometry.character_width * 2.5, 0.05):
                        for offset in range(gap_start, v_start):
                            item = result[i + offset]
                            result[i + offset] = TextLine(item.text, item.box, LineRole.BLOCKQUOTE)
                gap_start = v_end

        i = max(i + 1, run_end)
    return result


def _starts_new_paragraph(
    previous: TextLine,
    current: TextLine,
    geometry: PageMetrics | None,
    *,
    vertical: bool,
) -> bool:
    """Decide whether ``current`` begins a new paragraph after ``previous``."""

    if current.role is not previous.role:
        return True
    if current.role.is_standalone:
        # A title or a footnote is one unit; two consecutive ones are two units.
        return True
    if not previous.text.strip() or is_scene_break(previous.text) or is_scene_break(current.text):
        return True

    if current.role is LineRole.TABLE:
        # Consecutive table lines stay in one table block until a blank line or
        # another semantic role begins.
        return False

    if current.role is LineRole.VERSE:
        # Consecutive verse lines belong to the same stanza unless separated by
        # a deliberate vertical stanza gap.
        if geometry is not None and previous.box is not None and current.box is not None:
            gap = current.box.y - previous.bottom
            return gap > geometry.gap_threshold and geometry.line_gap > 0
        return False

    if vertical:
        # A vertical column is a paragraph fragment: it ends a paragraph only when
        # the column ends a sentence. Indentation and measure do not apply.
        return ends_sentence(previous.text)

    if geometry is None:
        # Text-only fallback: punctuation is the only evidence left. Splitting at
        # every full stop is closer to the truth than one paragraph per line, and
        # it is the same rule the vertical splice uses.
        return ends_sentence(previous.text)

    assert previous.box is not None and current.box is not None
    indented = (current.box.x - geometry.left_margin) > geometry.indent_threshold
    previous_short = (geometry.measure_right - previous.right) > geometry.short_threshold
    gap = current.box.y - previous.bottom
    separated = gap > geometry.gap_threshold and geometry.line_gap > 0

    if separated:
        return True
    if current.role is LineRole.BLOCKQUOTE:
        # Inside a blockquote, every line is indented past the body margin, so
        # only a short sentence-ending line (or gap above) starts a new paragraph.
        return ends_sentence(previous.text) and previous_short
    if indented and previous_short:
        # Both signals agree, which is the common case: a paragraph ended short and
        # the next one was indented.
        return True
    if ends_sentence(previous.text):
        # Punctuation alone is not enough: a full-measure line can end in a full
        # stop and continue on the next line. Demand corroboration from layout — the
        # next line indented, or the closed line short enough that the paragraph
        # cannot have filled the measure.
        return indented or previous_short
    # No punctuation, no indent: the sentence continues.
    return False


def assemble_paragraphs(
    lines: Sequence[TextLine], direction: PageDirection
) -> tuple[Paragraph, ...]:
    """Group reading-order lines into paragraphs with their roles."""

    kept: list[TextLine] = []
    for line in lines:
        if not line.text.strip():
            # A blank line is an explicit separator: keep it as one, with its role,
            # so the break survives into the export instead of being filtered away.
            kept.append(TextLine("", line.box, line.role))
            continue
        kept.append(line)
    if not any(line.text.strip() for line in kept):
        return ()

    geometry = measure_page([line for line in kept if line.text.strip()])
    vertical = direction.is_vertical
    kept = classify_layout_roles(kept, geometry, vertical=vertical)
    paragraphs: list[Paragraph] = []
    role = LineRole.BODY
    text = ""
    previous: TextLine | None = None

    for current in kept:
        if not current.text.strip():
            if text:
                paragraphs.append(Paragraph(role, text))
            role, text, previous = LineRole.BODY, "", None
            continue
        if not text:
            role, text, previous = current.role, current.text.strip(), current
            continue
        if _closing_only(current.text) and current.role is role:
            # A line of nothing but quotation marks belongs to the sentence it
            # closes, and it also ends that sentence: leaving the marks in their own
            # paragraph would orphan them, joining the next line onto them would
            # merge two paragraphs.
            paragraphs.append(Paragraph(role, join_lines(text, current.text.strip())))
            role, text, previous = LineRole.BODY, "", None
            continue
        assert previous is not None
        if _starts_new_paragraph(previous, current, geometry, vertical=vertical):
            paragraphs.append(Paragraph(role, text))
            role, text = current.role, current.text.strip()
        elif role in (LineRole.VERSE, LineRole.TABLE):
            text = f"{text}\n{current.text.strip()}"
        else:
            text = join_lines(text, current.text.strip())
        previous = current
    if text:
        paragraphs.append(Paragraph(role, text))
    return tuple(paragraphs)


#: Backwards-compatible private aliases: the names were module-private before the
#: flow layer needed them, and renaming callers of a private helper is churn without
#: benefit.
_ends_sentence = ends_sentence
_join = join_lines
_geometry = measure_page
