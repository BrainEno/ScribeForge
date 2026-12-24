"""Deep book structure recovery: hierarchical TOC, literary genres, and cross-page repair.

Provides commercial-grade structural intelligence for digitized books:
- Multi-level TOC hierarchy builder (Part / Volume / Chapter / Section / Subsection)
  across CJK, English, and Roman numeral conventions, with numbering anomaly detection
  (skipped chapters, duplicate numbering, abrupt hierarchy jumps).
- Literary & academic block classifier: Poetry / Stanza, Drama Dialogue / Stage Direction,
  Epigraph, Blockquote, Illustration / Table Caption, Heading, and Body Prose.
- Cross-page continuity repair:
  - English/Latin end-of-page de-hyphenation (preserving genuine hyphenated compounds)
  - CJK mid-sentence cross-page stitching when a page break splits a sentence
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum


class LiteraryBlockKind(str, Enum):
    """Semantic literary/editorial role of a text block."""

    HEADING = "heading"
    BODY_PROSE = "body_prose"
    POETRY_STANZA = "poetry_stanza"
    DRAMA_DIALOGUE = "drama_dialogue"
    STAGE_DIRECTION = "stage_direction"
    EPIGRAPH = "epigraph"
    BLOCKQUOTE = "blockquote"
    CAPTION = "caption"


class TocAnomalyKind(str, Enum):
    """Structural anomaly detected in a book's chapter/section hierarchy."""

    MISSING_SEQUENCE_NUMBER = "missing_sequence_number"
    DUPLICATE_SEQUENCE_NUMBER = "duplicate_sequence_number"
    OUT_OF_ORDER_NUMBER = "out_of_order_number"
    LEVEL_SKIP_JUMP = "level_skip_jump"


@dataclass(frozen=True)
class HeadingCandidate:
    """Candidate heading observed on a specific page."""

    page_number: int
    text: str
    font_size: float = 16.0
    block_id: str = ""


@dataclass(frozen=True)
class TocEntry:
    """Normalized table-of-contents node with parsed level and ordinal."""

    entry_id: str
    level: int  # 1 = Part/Volume, 2 = Chapter, 3 = Section, 4 = Subsection
    title: str
    page_number: int
    ordinal: int | None
    parent_id: str | None = None
    block_id: str = ""


@dataclass(frozen=True)
class TocAnomaly:
    """Diagnostic warning about a numbering or hierarchy irregularity in the TOC."""

    kind: TocAnomalyKind
    page_number: int
    entry_id: str
    message: str


@dataclass(frozen=True)
class BookTocTree:
    """Complete recovered hierarchical TOC and structural anomaly diagnostics."""

    entries: tuple[TocEntry, ...]
    anomalies: tuple[TocAnomaly, ...]
    max_depth: int

    def to_summary_dict(self) -> dict[str, object]:
        return {
            "entry_count": len(self.entries),
            "max_depth": self.max_depth,
            "anomaly_count": len(self.anomalies),
            "anomalies": [
                {
                    "kind": a.kind.value,
                    "page_number": a.page_number,
                    "message": a.message,
                }
                for a in self.anomalies
            ],
        }


@dataclass(frozen=True)
class LiteraryBlockInput:
    """Input block for literary genre / formatting classification."""

    block_id: str
    page_number: int
    lines: tuple[str, ...]
    left_indent_ratio: float = 0.0
    right_margin_ratio: float = 0.0
    font_size: float = 12.0
    body_font_size: float = 12.0
    is_italic: bool = False
    follows_heading: bool = False


@dataclass(frozen=True)
class ClassifiedLiteraryBlock:
    """Output of literary genre classifier with confidence and rationale."""

    block_id: str
    page_number: int
    kind: LiteraryBlockKind
    confidence: float
    rationale: str


@dataclass(frozen=True)
class CrossPageBoundary:
    """Pair of consecutive page-end and next-page-start paragraphs for continuity repair."""

    left_page: int
    right_page: int
    left_text: str
    right_text: str
    right_starts_with_indent: bool = False
    right_is_heading: bool = False


@dataclass(frozen=True)
class CrossPageRepairResult:
    """Outcome of cross-page de-hyphenation or sentence stitching."""

    left_page: int
    right_page: int
    should_merge: bool
    repair_kind: str  # "none" | "en_dehyphenate" | "en_keep_compound_hyphen" | "cjk_sentence_join" | "latin_sentence_join"
    merged_text: str
    confidence: float


# ---------------------------------------------------------------------------
# Numeral parsing (Arabic, CJK, Roman)
# ---------------------------------------------------------------------------

_CJK_DIGITS: dict[str, int] = {
    "零": 0,
    "〇": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "兩": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
}
_ROMAN_VALS: dict[str, int] = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def parse_ordinal_token(token: str) -> int | None:
    """Parse Arabic, Chinese, or Roman numeral string into an integer ordinal."""
    cleaned = token.strip()
    if not cleaned:
        return None
    if cleaned.isdigit():
        return int(cleaned)
    upper = cleaned.upper()
    if all(ch in _ROMAN_VALS for ch in upper):
        total = 0
        prev = 0
        for ch in reversed(upper):
            val = _ROMAN_VALS[ch]
            if val < prev:
                total -= val
            else:
                total += val
                prev = val
        return total if total > 0 else None

    # Chinese numerals up to 999
    if all(ch in _CJK_DIGITS or ch in {"十", "百"} for ch in cleaned):
        total = 0
        current = 0
        for ch in cleaned:
            if ch == "百":
                total += (current or 1) * 100
                current = 0
            elif ch == "十":
                total += (current or 1) * 10
                current = 0
            else:
                current = _CJK_DIGITS[ch]
        total += current
        return total if total > 0 else None
    return None


_LEVEL_PATTERNS: tuple[tuple[int, re.Pattern[str]], ...] = (
    # Level 1: Part / Volume / Book / 卷 / 部 / 篇
    (
        1,
        re.compile(
            r"^\s*(?:第\s*([零〇一二两兩三四五六七八九十百\d]+)\s*[卷部篇编編]|"
            r"(?:part|volume|vol\.?|book)\s+([\dIVXivx]+))\b",
            re.IGNORECASE,
        ),
    ),
    # Level 2: Chapter / 回 / 章
    (
        2,
        re.compile(
            r"^\s*(?:第\s*([零〇一二两兩三四五六七八九十百\d]+)\s*[章回]|"
            r"(?:chapter|chap\.?)\s+([\dIVXivx]+))\b",
            re.IGNORECASE,
        ),
    ),
    # Level 3: Section / 节 / decimal 1.2
    (
        3,
        re.compile(
            r"^\s*(?:第\s*([零〇一二两兩三四五六七八九十百\d]+)\s*[节節]|"
            r"(?:section|sec\.?)\s+([\dIVXivx]+)|"
            r"\d+\.(\d+)(?!\.\d)\s+\S)",
            re.IGNORECASE,
        ),
    ),
    # Level 4: Subsection 1.2.3
    (4, re.compile(r"^\s*\d+\.\d+\.(\d+)\s+\S")),
)


def infer_heading_level_and_ordinal(text: str, font_size: float = 16.0) -> tuple[int, int | None]:
    """Infer hierarchical TOC level (1..4) and numeric ordinal from heading text."""
    stripped = text.strip()
    for level, pattern in _LEVEL_PATTERNS:
        m = pattern.match(stripped)
        if m:
            token = next((g for g in m.groups() if g), "")
            return level, parse_ordinal_token(token)
    if font_size >= 20.0:
        return 1, None
    if font_size >= 16.0:
        return 2, None
    return 3, None


def build_hierarchical_toc(candidates: Sequence[HeadingCandidate]) -> BookTocTree:
    """Build a multi-level TOC tree and detect sequence/hierarchy anomalies."""
    if not candidates:
        return BookTocTree(entries=(), anomalies=(), max_depth=0)

    entries: list[TocEntry] = []
    anomalies: list[TocAnomaly] = []
    parent_stack: list[TocEntry] = []
    last_ordinal_by_scope: dict[tuple[int, str | None], int] = {}
    seen_ordinals_by_scope: dict[tuple[int, str | None], set[int]] = {}
    prev_level: int | None = None

    for idx, cand in enumerate(candidates, start=1):
        level, ordinal = infer_heading_level_and_ordinal(cand.text, cand.font_size)
        entry_id = f"toc_{idx}"

        while parent_stack and parent_stack[-1].level >= level:
            parent_stack.pop()
        parent_id = parent_stack[-1].entry_id if parent_stack else None

        if prev_level is not None and (level - prev_level) >= 2:
            anomalies.append(
                TocAnomaly(
                    kind=TocAnomalyKind.LEVEL_SKIP_JUMP,
                    page_number=cand.page_number,
                    entry_id=entry_id,
                    message=f"Heading level jumped from L{prev_level} to L{level}: {cand.text!r}",
                )
            )

        scope_key = (level, parent_id)
        if ordinal is not None:
            seen_set = seen_ordinals_by_scope.setdefault(scope_key, set())
            if ordinal in seen_set:
                anomalies.append(
                    TocAnomaly(
                        kind=TocAnomalyKind.DUPLICATE_SEQUENCE_NUMBER,
                        page_number=cand.page_number,
                        entry_id=entry_id,
                        message=f"Duplicate L{level} number {ordinal}: {cand.text!r}",
                    )
                )
            else:
                last_ord = last_ordinal_by_scope.get(scope_key)
                if last_ord is not None:
                    if ordinal < last_ord:
                        anomalies.append(
                            TocAnomaly(
                                kind=TocAnomalyKind.OUT_OF_ORDER_NUMBER,
                                page_number=cand.page_number,
                                entry_id=entry_id,
                                message=f"Out-of-order L{level} number {ordinal} after {last_ord}",
                            )
                        )
                    elif ordinal > last_ord + 1:
                        missing = ", ".join(str(n) for n in range(last_ord + 1, ordinal))
                        anomalies.append(
                            TocAnomaly(
                                kind=TocAnomalyKind.MISSING_SEQUENCE_NUMBER,
                                page_number=cand.page_number,
                                entry_id=entry_id,
                                message=f"Missing L{level} number(s) [{missing}] before {ordinal}",
                            )
                        )
                seen_set.add(ordinal)
                last_ordinal_by_scope[scope_key] = ordinal

        entry = TocEntry(
            entry_id=entry_id,
            level=level,
            title=cand.text.strip(),
            page_number=cand.page_number,
            ordinal=ordinal,
            parent_id=parent_id,
            block_id=cand.block_id,
        )
        entries.append(entry)
        parent_stack.append(entry)
        prev_level = level

    max_depth = max(e.level for e in entries)
    return BookTocTree(
        entries=tuple(entries),
        anomalies=tuple(anomalies),
        max_depth=max_depth,
    )


# ---------------------------------------------------------------------------
# Literary Block Classifier (Poetry, Drama, Epigraph, Blockquote, Caption)
# ---------------------------------------------------------------------------

_CAPTION_RE = re.compile(
    r"^\s*(?:fig(?:ure)?\.?|table|plate|illustration|图|圖|表|插图|插圖)\s*[\d一二三四五六七八九十]+",
    re.IGNORECASE,
)
_DRAMA_SPEAKER_RE = re.compile(r"^\s*(?:[A-Z][A-Z\s'.-]{1,22}[.:]|[一-鿿]{1,5}\s*[：:])\s+\S")
_STAGE_DIR_RE = re.compile(r"^\s*(?:\[.+\]|\(.+\)|（.+）|【.+】)\s*$")
_EPIGRAPH_ATTR_RE = re.compile(r"^\s*(?:——|--|—|―)\s*\S+")


def classify_literary_block(block: LiteraryBlockInput) -> ClassifiedLiteraryBlock:
    """Classify a text block into its semantic literary/editorial type."""
    lines = [ln.strip() for ln in block.lines if ln.strip()]
    if not lines:
        return ClassifiedLiteraryBlock(
            block.block_id, block.page_number, LiteraryBlockKind.BODY_PROSE, 0.5, "empty_block"
        )

    joined = " ".join(lines)
    if len(lines) <= 2 and _CAPTION_RE.match(lines[0]):
        return ClassifiedLiteraryBlock(
            block.block_id, block.page_number, LiteraryBlockKind.CAPTION, 0.94, "caption_prefix"
        )

    if block.font_size >= block.body_font_size * 1.25 and len(lines) <= 2 and len(joined) <= 80:
        return ClassifiedLiteraryBlock(
            block.block_id,
            block.page_number,
            LiteraryBlockKind.HEADING,
            0.90,
            "larger_heading_font",
        )

    if (
        len(lines) == 1
        and _STAGE_DIR_RE.match(lines[0])
        and (block.is_italic or len(lines[0]) <= 60)
    ):
        return ClassifiedLiteraryBlock(
            block.block_id,
            block.page_number,
            LiteraryBlockKind.STAGE_DIRECTION,
            0.88,
            "bracketed_stage_direction",
        )

    if (
        block.follows_heading
        and (
            block.is_italic
            or any(_EPIGRAPH_ATTR_RE.match(ln) for ln in lines[-1:])
            or block.left_indent_ratio >= 0.14
        )
        and len(lines) <= 8
    ):
        return ClassifiedLiteraryBlock(
            block.block_id,
            block.page_number,
            LiteraryBlockKind.EPIGRAPH,
            0.89,
            "post_heading_attributed_or_indented_epigraph",
        )

    # Drama dialogue: speaker cue prefixes
    speaker_hits = sum(1 for ln in lines if _DRAMA_SPEAKER_RE.match(ln))
    if speaker_hits >= 1 and (len(lines) == 1 or speaker_hits / len(lines) >= 0.45):
        return ClassifiedLiteraryBlock(
            block.block_id,
            block.page_number,
            LiteraryBlockKind.DRAMA_DIALOGUE,
            0.87,
            "drama_speaker_cue",
        )

    # Poetry / stanza: >= 3 short lines with significant right-margin whitespace or uniform meter
    if len(lines) >= 3:
        lengths = [len(ln) for ln in lines]
        max_len = max(lengths)
        avg_len = sum(lengths) / len(lengths)
        # Classical CJK regulated verse (5-char or 7-char lines) or modern short-line verse
        cjk_short_verse = max_len <= 24 and avg_len <= 18.0
        western_short_verse = max_len <= 52 and block.right_margin_ratio >= 0.22
        if cjk_short_verse or western_short_verse:
            return ClassifiedLiteraryBlock(
                block.block_id,
                block.page_number,
                LiteraryBlockKind.POETRY_STANZA,
                0.86,
                f"short_verse_lines={len(lines)},avg_len={avg_len:.1f}",
            )

    # Blockquote: indented on left (and optionally right) with multi-line prose
    if block.left_indent_ratio >= 0.08 and (block.right_margin_ratio >= 0.05 or block.is_italic):
        return ClassifiedLiteraryBlock(
            block.block_id,
            block.page_number,
            LiteraryBlockKind.BLOCKQUOTE,
            0.84,
            "indented_blockquote",
        )

    return ClassifiedLiteraryBlock(
        block.block_id, block.page_number, LiteraryBlockKind.BODY_PROSE, 0.92, "default_body_prose"
    )


# ---------------------------------------------------------------------------
# Cross-Page Continuity Repair (EN De-Hyphenation & CJK Sentence Stitching)
# ---------------------------------------------------------------------------

_KEEP_HYPHEN_PREFIXES: frozenset[str] = frozenset(
    {
        "self",
        "well",
        "co",
        "ex",
        "non",
        "pre",
        "post",
        "anti",
        "semi",
        "multi",
        "cross",
        "all",
        "half",
        "mid",
        "sub",
    }
)
_CJK_CHAR_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_TERMINAL_ANY_RE = re.compile(r"[。！？；：.!?;:”’」』》】]\s*$")
_HYPHEN_END_WORD_RE = re.compile(r"([A-Za-z]{2,})-$")
_LOWER_START_WORD_RE = re.compile(r"^([a-z]{2,})")


def repair_cross_page_boundary(boundary: CrossPageBoundary) -> CrossPageRepairResult:
    """Evaluate and repair a page break splitting a word or sentence."""
    left = boundary.left_text.rstrip()
    right = boundary.right_text.lstrip()
    if not left or not right or boundary.right_is_heading:
        return CrossPageRepairResult(
            left_page=boundary.left_page,
            right_page=boundary.right_page,
            should_merge=False,
            repair_kind="none",
            merged_text=f"{left}\n\n{right}".strip(),
            confidence=0.95,
        )

    # Case 1: English / Latin hyphenated line-break across page boundary
    left_m = _HYPHEN_END_WORD_RE.search(left)
    right_m = _LOWER_START_WORD_RE.match(right)
    if left_m and right_m:
        prefix = left_m.group(1).lower()
        if prefix in _KEEP_HYPHEN_PREFIXES:
            return CrossPageRepairResult(
                left_page=boundary.left_page,
                right_page=boundary.right_page,
                should_merge=True,
                repair_kind="en_keep_compound_hyphen",
                merged_text=left + right,
                confidence=0.91,
            )
        return CrossPageRepairResult(
            left_page=boundary.left_page,
            right_page=boundary.right_page,
            should_merge=True,
            repair_kind="en_dehyphenate",
            merged_text=left[:-1] + right,
            confidence=0.94,
        )

    # If next page starts with an explicit paragraph indent, do NOT merge
    if boundary.right_starts_with_indent:
        return CrossPageRepairResult(
            left_page=boundary.left_page,
            right_page=boundary.right_page,
            should_merge=False,
            repair_kind="none",
            merged_text=f"{left}\n\n{right}",
            confidence=0.92,
        )

    # If left ends with terminal sentence punctuation, do NOT merge
    if _TERMINAL_ANY_RE.search(left):
        return CrossPageRepairResult(
            left_page=boundary.left_page,
            right_page=boundary.right_page,
            should_merge=False,
            repair_kind="none",
            merged_text=f"{left}\n\n{right}",
            confidence=0.93,
        )

    # Case 2: CJK mid-sentence continuation across page break
    if _CJK_CHAR_RE.search(left[-1]) or _CJK_CHAR_RE.search(right[0]):
        return CrossPageRepairResult(
            left_page=boundary.left_page,
            right_page=boundary.right_page,
            should_merge=True,
            repair_kind="cjk_sentence_join",
            merged_text=left + right,
            confidence=0.90,
        )

    # Case 3: Latin mid-sentence continuation when next page starts lowercase or comma
    if right[0].islower():
        return CrossPageRepairResult(
            left_page=boundary.left_page,
            right_page=boundary.right_page,
            should_merge=True,
            repair_kind="latin_sentence_join",
            merged_text=f"{left} {right}",
            confidence=0.88,
        )

    return CrossPageRepairResult(
        left_page=boundary.left_page,
        right_page=boundary.right_page,
        should_merge=False,
        repair_kind="none",
        merged_text=f"{left}\n\n{right}",
        confidence=0.80,
    )
