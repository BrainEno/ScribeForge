"""Cross-page footnote/endnote linker and EPUB 3 / Markdown emitter.

Handles real-world scholarly and literary book footnotes:
- Inline reference markers: circled numerals (①-⑳), bracketed ([1], 【1】, 〔1〕),
  parenthesized ((1), （1）), Unicode superscripts (¹²³), CJK explicit (注1, 註1),
  and traditional typographic symbols (*, †, ‡, §, ¶).
- Page-bottom footnote definition extraction and hanging-indent continuation lines.
- Cross-page footnote continuation stitching when a long note spills onto the next page.
- Bidirectional pairing with orphan-reference and unreferenced-definition diagnostics.
- Commercial EPUB 3 (`epub:type="noteref"` / `<aside epub:type="footnote">`) and
  Markdown (`[^id]`) emitters with safe HTML escaping.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum


class MarkerStyle(str, Enum):
    """Typographic style of a footnote reference or definition marker."""

    CIRCLED = "circled"
    BRACKETED = "bracketed"
    PARENTHESIZED = "parenthesized"
    SUPERSCRIPT = "superscript"
    CJK_EXPLICIT = "cjk_explicit"
    SYMBOL = "symbol"


_CIRCLED_MAP: dict[str, str] = {chr(0x2460 + i): str(i + 1) for i in range(20)}
_CIRCLED_MAP.update({chr(0x3251 + i): str(21 + i) for i in range(15)})

_SUPERSCRIPT_MAP: dict[str, str] = {
    "⁰": "0",
    "¹": "1",
    "²": "2",
    "³": "3",
    "⁴": "4",
    "⁵": "5",
    "⁶": "6",
    "⁷": "7",
    "⁸": "8",
    "⁹": "9",
}
_SYMBOL_MAP: dict[str, str] = {
    "*": "sym_1",
    "†": "sym_2",
    "‡": "sym_3",
    "§": "sym_4",
    "¶": "sym_5",
}

_TERMINAL_PUNCT_RE = re.compile(r"[。！？.!?…”’」』）)]\s*$")

# Inline marker patterns (ordered from most explicit to most subtle)
_INLINE_PATTERNS: tuple[tuple[MarkerStyle, re.Pattern[str]], ...] = (
    (MarkerStyle.CIRCLED, re.compile(r"([①-⑳㉑-㉟])")),
    (MarkerStyle.CJK_EXPLICIT, re.compile(r"(?:注|註)\s*(\d{1,3}|[①-⑳])")),
    (MarkerStyle.BRACKETED, re.compile(r"(?:\[|【|〔)(\d{1,3})(?:\]|】|〕)")),
    (MarkerStyle.SUPERSCRIPT, re.compile(r"([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3})")),
    (MarkerStyle.SYMBOL, re.compile(r"(?<=\S)([†‡§¶]|\*{1,2})(?=[\s,.;:，。；：]|$)")),
)

# Shared OCR footnote marker & headword helpers (single source of truth for
# both domain/footnote_linker.py and adapters/epub_footnotes.py).
HALF_PAREN_OCR_MARKER_RE = re.compile(r"^\s*([1-9]|[12]\d|3[0-5])\s*[)）]\s*(?=\S)")
BARE_DIGIT_OCR_MARKER_RE = re.compile(
    r"^\s*([1-9]|[12]\d|3[0-5])(?![\d年月日号页章节卷册版元%％万千百十亿分秒时米克斤])"
    r"(?:[、.]\s*(?!\d)|\s+(?=\S)|(?=[\u4e00-\u9fff《「“]))"
)

_LEADING_OCR_NOISE_RE = re.compile(
    r"^\s*(?:"
    r"[①-⑳㉑-㉟]"
    r"|(?:注|註)\s*(?:\d{1,3}|[①-⑳])[:：.\s]+"
    r"|(?:\[|【|〔)\d{1,3}(?:\]|】|〕)"
    r"|(?:\(|（)\d{1,3}(?:\)|）)"
    r"|(?:[1-9]|[12]\d|3[0-5])\s*[)）]\s*(?:\d\s*)?"
    r"|[)）?？]"
    r"|[OD0](?=[\u4e00-\u9fff《「“])"
    r"|(?:[1-9]|[12]\d|3[0-5])(?:[、.\s]+|[a-zA-Z](?=[\u4e00-\u9fff])|(?=[\u4e00-\u9fff《「“]))"
    r"|[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3}"
    r"|[*†‡§¶]{1,2}\s+"
    r")\s*"
)
_HEADWORD_GLOSS_RE = re.compile(
    r"^([《“「『\"']?[^：:\n]{1,24}[》”」』\"']?)\s*[：:]\s*(.+)$",
    re.DOTALL,
)
_HEADWORD_TRAILING_PAREN_RE = re.compile(r"\s*[（(][^）)]{1,24}[）)]\s*$")
_DIALOGUE_OPEN_QUOTES = frozenset("“「『\"'")
_WRAPPER_QUOTE_CHARS = "《》“”「」『』\"'‘’()（）[]【】〔〕 \t\r\n"
CONTEXT_TRAIL_STRIP = " \t\r\n”’」』》)）\"'，。、；;,.!！?？"
_NEWLINE_RE = re.compile(r"[\r\n]+")


def extract_gloss_headword(text: str) -> str | None:
    """Extract the glossed headword from a ``<term>：explanation`` footnote candidate.

    Strips leading OCR marker noise and trailing parenthetical qualifiers
    (e.g. birth/death years), and rejects dialogue lines, overly short
    fragments, and clause-like prefixes containing sentence punctuation.
    """

    stripped = text.strip()
    if not stripped:
        return None
    cleaned = _LEADING_OCR_NOISE_RE.sub("", stripped, count=1).strip()
    match = _HEADWORD_GLOSS_RE.match(cleaned)
    if not match:
        return None
    raw_headword = match.group(1).strip()
    explanation = match.group(2).strip()
    if len(explanation) < 4 or explanation[0] in _DIALOGUE_OPEN_QUOTES:
        return None
    headword = _HEADWORD_TRAILING_PAREN_RE.sub("", raw_headword).strip(_WRAPPER_QUOTE_CHARS)
    if len(headword) < 2:
        return None
    if any(ch in headword for ch in "，。！？；,;!?\n"):
        return None
    # Reject time-like prefixes such as "时间是12:30：..." where ASCII ":" is inside digits.
    sep_pos = match.end(1)
    if (
        sep_pos + 1 < len(cleaned)
        and cleaned[sep_pos] == ":"
        and raw_headword[-1:].isdigit()
        and cleaned[sep_pos + 1].isdigit()
    ):
        return None
    return headword


def context_ends_with_headword(prefix: str, headword: str) -> bool:
    """Return True when ``prefix`` (text immediately before an inline marker) ends with ``headword``."""

    normalized_prefix = _NEWLINE_RE.sub("", prefix).rstrip(CONTEXT_TRAIL_STRIP)
    if not normalized_prefix:
        return False
    return normalized_prefix.casefold().endswith(headword.casefold())


# Footnote definition line prefix patterns (only applied to footnote-zone lines)
_DEF_PATTERNS: tuple[tuple[MarkerStyle, re.Pattern[str]], ...] = (
    (MarkerStyle.CIRCLED, re.compile(r"^\s*([①-⑳㉑-㉟])\s*(.+)$")),
    (MarkerStyle.CJK_EXPLICIT, re.compile(r"^\s*(?:注|註)\s*(\d{1,3}|[①-⑳])[:：.\s]+(.+)$")),
    (MarkerStyle.BRACKETED, re.compile(r"^\s*(?:\[|【|〔)(\d{1,3})(?:\]|】|〕)\s*(.+)$")),
    (MarkerStyle.PARENTHESIZED, re.compile(r"^\s*(?:\(|（)(\d{1,3})(?:\)|）)\s*(.+)$")),
    # OCR half-parenthesized numeral (e.g. "1）斯特诺：..." or "1) ...")
    (
        MarkerStyle.PARENTHESIZED,
        re.compile(r"^\s*([1-9]|[12]\d|3[0-5])\s*[)）]\s*(.+)$"),
    ),
    (MarkerStyle.SUPERSCRIPT, re.compile(r"^\s*([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3})\s*(.+)$")),
    (MarkerStyle.SYMBOL, re.compile(r"^\s*([*†‡§¶]{1,2})\s+(.+)$")),
    # Bare-digit / dotted OCR misread of circled numerals strictly inside footnote zone
    (
        MarkerStyle.CIRCLED,
        re.compile(
            r"^\s*([1-9]|[12]\d|3[0-5])(?![\d年月日号页章节卷册版元%％万千百十亿分秒时米克斤])"
            r"(?:[、.]\s*(?!\d)|\s+(?=\S)|(?=[\u4e00-\u9fff《「“]))(.+)$"
        ),
    ),
)


@dataclass(frozen=True)
class PageTextLine:
    """Single line of text on a page with geometry and font-size metadata."""

    page_number: int
    line_index: int
    text: str
    y0: float
    y1: float
    x0: float = 0.0
    x1: float = 1000.0
    font_size: float = 12.0
    page_height: float = 1400.0
    is_footnote_zone_hint: bool = False


@dataclass(frozen=True)
class InlineFootnoteRef:
    """Detected inline footnote reference marker inside body text."""

    ref_id: str
    page_number: int
    line_index: int
    raw_marker: str
    normalized_key: str
    style: MarkerStyle
    char_start: int
    char_end: int


@dataclass(frozen=True)
class FootnoteDefinition:
    """Extracted footnote definition, potentially stitched across multiple pages."""

    note_id: str
    page_number: int
    end_page_number: int
    raw_marker: str
    normalized_key: str
    style: MarkerStyle
    body_text: str
    source_line_indices: tuple[tuple[int, int], ...]
    stitched_across_pages: bool = False


@dataclass(frozen=True)
class LinkedFootnotePair:
    """Verified link between an inline reference and its footnote definition."""

    link_id: str
    reference: InlineFootnoteRef
    definition: FootnoteDefinition
    match_scope: str  # "same_page" | "nearby_page" | "endnote_fallback"


@dataclass(frozen=True)
class FootnoteLinkReport:
    """Complete book-level footnote extraction, stitching, and linking result."""

    references: tuple[InlineFootnoteRef, ...]
    definitions: tuple[FootnoteDefinition, ...]
    links: tuple[LinkedFootnotePair, ...]
    orphan_references: tuple[InlineFootnoteRef, ...]
    unreferenced_definitions: tuple[FootnoteDefinition, ...]
    stitched_count: int
    diagnostics: tuple[str, ...] = field(default_factory=tuple)

    @property
    def link_rate(self) -> float:
        if not self.references:
            return 1.0
        return len(self.links) / len(self.references)

    def to_summary_dict(self) -> dict[str, object]:
        return {
            "reference_count": len(self.references),
            "definition_count": len(self.definitions),
            "linked_count": len(self.links),
            "orphan_reference_count": len(self.orphan_references),
            "unreferenced_definition_count": len(self.unreferenced_definitions),
            "stitched_across_pages_count": self.stitched_count,
            "link_rate": round(self.link_rate, 4),
            "diagnostics": list(self.diagnostics),
        }


def normalize_marker_key(raw_token: str, style: MarkerStyle) -> str:
    """Normalize a marker token across typographic styles into a comparable key."""
    token = raw_token.strip()
    if style == MarkerStyle.CIRCLED:
        return _CIRCLED_MAP.get(token, token)
    if style == MarkerStyle.SUPERSCRIPT:
        digits = "".join(_SUPERSCRIPT_MAP.get(ch, ch) for ch in token)
        return digits
    if style == MarkerStyle.CJK_EXPLICIT:
        return _CIRCLED_MAP.get(token, token)
    if style == MarkerStyle.SYMBOL:
        if token == "**":
            return "sym_1_double"
        return _SYMBOL_MAP.get(token, token)
    return token


def _is_footnote_zone_line(
    line: PageTextLine,
    median_body_font_size: float,
    bottom_zone_start_ratio: float = 0.68,
) -> bool:
    if line.is_footnote_zone_hint:
        return True
    ph = max(line.page_height, 1.0)
    in_bottom = (line.y0 / ph) >= bottom_zone_start_ratio
    smaller_font = line.font_size <= median_body_font_size * 0.92
    return in_bottom and smaller_font


def _match_definition_prefix(text: str) -> tuple[MarkerStyle, str, str, str] | None:
    """If line starts a footnote definition, return (style, raw_marker, key, body)."""
    for style, pattern in _DEF_PATTERNS:
        m = pattern.match(text)
        if not m:
            continue
        raw_token = m.group(1)
        body = m.group(2).strip()
        if not body:
            continue
        # Guard against numbered body lists like "(1) First item" when not in footnote zone
        key = normalize_marker_key(raw_token, style)
        return style, raw_token, key, body
    return None


def detect_inline_references(
    body_lines: Sequence[PageTextLine],
) -> list[InlineFootnoteRef]:
    """Scan body lines for inline footnote reference markers."""
    refs: list[InlineFootnoteRef] = []
    seen_spans: set[tuple[int, int, int, int]] = set()
    counter = 0

    for line in body_lines:
        text = line.text
        if not text.strip():
            continue
        for style, pattern in _INLINE_PATTERNS:
            for match in pattern.finditer(text):
                start, end = match.span()
                # Avoid overlapping matches from multiple patterns on the same characters
                if any(
                    p == line.page_number and li == line.line_index and not (end <= s or start >= e)
                    for p, li, s, e in seen_spans
                ):
                    continue
                token = match.group(1)
                # Guard: ignore years like [1998] or large numbers > 250
                key = normalize_marker_key(token, style)
                if key.isdigit() and int(key) > 250:
                    continue
                seen_spans.add((line.page_number, line.line_index, start, end))
                counter += 1
                refs.append(
                    InlineFootnoteRef(
                        ref_id=f"ref_p{line.page_number}_{counter}",
                        page_number=line.page_number,
                        line_index=line.line_index,
                        raw_marker=match.group(0),
                        normalized_key=key,
                        style=style,
                        char_start=start,
                        char_end=end,
                    )
                )
    return refs


def _join_continuation_text(existing: str, continuation: str) -> str:
    left = existing.rstrip()
    right = continuation.lstrip()
    if not left:
        return right
    if not right:
        return left
    if left.endswith("-") and right[0].isascii() and right[0].isalpha():
        return left[:-1] + right
    # CJK continuation without extra space
    if ord(left[-1]) > 0x2E80 or ord(right[0]) > 0x2E80:
        return left + right
    return f"{left} {right}"


def extract_and_stitch_definitions(
    footnote_lines: Sequence[PageTextLine],
) -> tuple[list[FootnoteDefinition], int]:
    """Extract footnote definitions and stitch multi-line / cross-page continuations."""
    ordered = sorted(footnote_lines, key=lambda ln: (ln.page_number, ln.y0, ln.line_index))
    definitions: list[FootnoteDefinition] = []
    stitched_across_pages = 0
    counter = 0

    for line in ordered:
        stripped = line.text.strip()
        if not stripped:
            continue
        # Skip horizontal separator rules like "________" or "--------"
        if len(stripped) >= 3 and set(stripped) <= {"_", "-", "—", "─", " "}:
            continue

        matched = _match_definition_prefix(stripped)
        if matched is not None:
            style, raw_token, key, body = matched
            counter += 1
            definitions.append(
                FootnoteDefinition(
                    note_id=f"fn_p{line.page_number}_{counter}",
                    page_number=line.page_number,
                    end_page_number=line.page_number,
                    raw_marker=raw_token,
                    normalized_key=key,
                    style=style,
                    body_text=body,
                    source_line_indices=((line.page_number, line.line_index),),
                    stitched_across_pages=False,
                )
            )
            continue

        # Continuation line: attach to previous open definition on same page or page - 1.
        # Do NOT glue a new unmarked "<headword>：explanation" gloss onto a completed
        # previous definition (e.g. when OCR dropped the leading circled numeral).
        if definitions:
            prev = definitions[-1]
            is_new_unmarked_gloss = (
                bool(_TERMINAL_PUNCT_RE.search(prev.body_text))
                and extract_gloss_headword(stripped) is not None
            )
            same_page = prev.end_page_number == line.page_number and not is_new_unmarked_gloss
            next_page_spill = (
                line.page_number == prev.end_page_number + 1
                and not _TERMINAL_PUNCT_RE.search(prev.body_text)
            )
            if same_page or next_page_spill:
                crossed = prev.stitched_across_pages or next_page_spill
                if next_page_spill and not prev.stitched_across_pages:
                    stitched_across_pages += 1
                definitions[-1] = FootnoteDefinition(
                    note_id=prev.note_id,
                    page_number=prev.page_number,
                    end_page_number=line.page_number,
                    raw_marker=prev.raw_marker,
                    normalized_key=prev.normalized_key,
                    style=prev.style,
                    body_text=_join_continuation_text(prev.body_text, stripped),
                    source_line_indices=(
                        *prev.source_line_indices,
                        (line.page_number, line.line_index),
                    ),
                    stitched_across_pages=crossed,
                )

    return definitions, stitched_across_pages


def link_book_footnotes(
    pages_lines: Sequence[PageTextLine],
    *,
    bottom_zone_start_ratio: float = 0.68,
    allow_endnote_fallback: bool = True,
) -> FootnoteLinkReport:
    """Partition body vs footnote lines, stitch cross-page notes, and pair references."""
    if not pages_lines:
        return FootnoteLinkReport(
            references=(),
            definitions=(),
            links=(),
            orphan_references=(),
            unreferenced_definitions=(),
            stitched_count=0,
            diagnostics=("no_lines_provided",),
        )

    upper_fs = sorted(
        ln.font_size
        for ln in pages_lines
        if ln.font_size > 0.0 and (ln.y0 / max(ln.page_height, 1.0)) < bottom_zone_start_ratio
    )
    all_fs = sorted(ln.font_size for ln in pages_lines if ln.font_size > 0.0)
    basis_fs = upper_fs if upper_fs else all_fs
    median_fs = basis_fs[len(basis_fs) // 2] if basis_fs else 12.0

    body_lines: list[PageTextLine] = []
    footnote_lines: list[PageTextLine] = []
    for ln in pages_lines:
        if _is_footnote_zone_line(ln, median_fs, bottom_zone_start_ratio=bottom_zone_start_ratio):
            footnote_lines.append(ln)
        else:
            body_lines.append(ln)

    references = detect_inline_references(body_lines)
    definitions, stitched_count = extract_and_stitch_definitions(footnote_lines)

    used_def_ids: set[str] = set()
    links: list[LinkedFootnotePair] = []
    orphans: list[InlineFootnoteRef] = []

    for ref in references:
        matched_def: FootnoteDefinition | None = None
        scope = ""

        # Priority 1: Exact key on same page
        for defn in definitions:
            if defn.note_id in used_def_ids:
                continue
            if defn.page_number == ref.page_number and defn.normalized_key == ref.normalized_key:
                matched_def = defn
                scope = "same_page"
                break

        # Priority 2: Nearby page (+1) for layout spill
        if matched_def is None:
            for defn in definitions:
                if defn.note_id in used_def_ids:
                    continue
                if (
                    defn.page_number == ref.page_number + 1
                    and defn.normalized_key == ref.normalized_key
                ):
                    matched_def = defn
                    scope = "nearby_page"
                    break

        # Priority 3: Endnote fallback (definition located later in chapter/book)
        if matched_def is None and allow_endnote_fallback:
            for defn in definitions:
                if defn.note_id in used_def_ids:
                    continue
                if defn.page_number > ref.page_number and defn.normalized_key == ref.normalized_key:
                    matched_def = defn
                    scope = "endnote_fallback"
                    break

        if matched_def is not None:
            used_def_ids.add(matched_def.note_id)
            links.append(
                LinkedFootnotePair(
                    link_id=f"link_{len(links) + 1}",
                    reference=ref,
                    definition=matched_def,
                    match_scope=scope,
                )
            )
        else:
            orphans.append(ref)

    # Priority 4 (fail-closed): recover same-page footnote-zone definitions whose
    # leading marker was dropped or misread by OCR (e.g. "远手点：..." or "1昌族：...").
    if orphans and footnote_lines:
        body_by_key = {(ln.page_number, ln.line_index): ln.text for ln in body_lines}
        consumed_line_keys: set[tuple[int, int]] = {
            src
            for defn in definitions
            if defn.note_id in used_def_ids
            for src in defn.source_line_indices
        }
        remaining_orphans: list[InlineFootnoteRef] = []
        for ref in orphans:
            ref_line_text = body_by_key.get((ref.page_number, ref.line_index), "")
            prefix = ref_line_text[max(0, ref.char_start - 32) : ref.char_start]
            if not prefix:
                remaining_orphans.append(ref)
                continue

            # 4a: Unreferenced parsed definition on the same page with misread marker number.
            def_matches: list[FootnoteDefinition] = []
            for defn in definitions:
                if defn.note_id in used_def_ids or defn.page_number != ref.page_number:
                    continue
                hw = extract_gloss_headword(defn.body_text)
                if hw is not None and context_ends_with_headword(prefix, hw):
                    def_matches.append(defn)
            if len(def_matches) == 1:
                chosen = def_matches[0]
                used_def_ids.add(chosen.note_id)
                consumed_line_keys.update(chosen.source_line_indices)
                links.append(
                    LinkedFootnotePair(
                        link_id=f"link_{len(links) + 1}",
                        reference=ref,
                        definition=chosen,
                        match_scope="same_page_term_recovery",
                    )
                )
                continue

            # 4b: Unmarked footnote-zone line on the same page (dropped ① marker).
            line_matches: list[PageTextLine] = []
            for fline in footnote_lines:
                if fline.page_number != ref.page_number:
                    continue
                if (fline.page_number, fline.line_index) in consumed_line_keys:
                    continue
                hw = extract_gloss_headword(fline.text)
                if hw is not None and context_ends_with_headword(prefix, hw):
                    line_matches.append(fline)
            if len(line_matches) == 1:
                chosen_line = line_matches[0]
                recovered_def = FootnoteDefinition(
                    note_id=f"fn_p{chosen_line.page_number}_rec_{len(definitions) + 1}",
                    page_number=chosen_line.page_number,
                    end_page_number=chosen_line.page_number,
                    raw_marker=ref.raw_marker,
                    normalized_key=ref.normalized_key,
                    style=ref.style,
                    body_text=chosen_line.text.strip(),
                    source_line_indices=((chosen_line.page_number, chosen_line.line_index),),
                    stitched_across_pages=False,
                )
                definitions.append(recovered_def)
                used_def_ids.add(recovered_def.note_id)
                consumed_line_keys.add((chosen_line.page_number, chosen_line.line_index))
                links.append(
                    LinkedFootnotePair(
                        link_id=f"link_{len(links) + 1}",
                        reference=ref,
                        definition=recovered_def,
                        match_scope="same_page_term_recovery",
                    )
                )
                continue

            remaining_orphans.append(ref)
        orphans = remaining_orphans

    unreferenced = [d for d in definitions if d.note_id not in used_def_ids]
    diagnostics: list[str] = []
    if stitched_count > 0:
        diagnostics.append(f"cross_page_footnotes_stitched:{stitched_count}")
    if orphans:
        diagnostics.append(f"orphan_inline_references:{len(orphans)}")
    if unreferenced:
        diagnostics.append(f"unreferenced_footnote_definitions:{len(unreferenced)}")

    return FootnoteLinkReport(
        references=tuple(references),
        definitions=tuple(definitions),
        links=tuple(links),
        orphan_references=tuple(orphans),
        unreferenced_definitions=tuple(unreferenced),
        stitched_count=stitched_count,
        diagnostics=tuple(diagnostics),
    )


def render_epub3_noteref(pair: LinkedFootnotePair) -> str:
    """Emit EPUB 3 semantic inline noteref anchor for a linked footnote."""
    note_id = html.escape(pair.definition.note_id, quote=True)
    ref_id = html.escape(pair.reference.ref_id, quote=True)
    label = html.escape(pair.reference.normalized_key)
    return (
        f'<a id="{ref_id}" epub:type="noteref" role="doc-noteref" '
        f'href="#{note_id}" class="sf-noteref"><sup>{label}</sup></a>'
    )


def render_epub3_footnote_aside(pair: LinkedFootnotePair) -> str:
    """Emit EPUB 3 semantic `<aside epub:type="footnote">` block with back-link."""
    note_id = html.escape(pair.definition.note_id, quote=True)
    ref_id = html.escape(pair.reference.ref_id, quote=True)
    label = html.escape(pair.definition.normalized_key)
    body = html.escape(pair.definition.body_text)
    return (
        f'<aside id="{note_id}" epub:type="footnote" role="doc-footnote" class="sf-footnote">'
        f'<p><a href="#{ref_id}" class="sf-footnote-backlink" role="doc-backlink">{label}.</a> '
        f"{body}</p></aside>"
    )


def render_markdown_footnotes(pairs: Sequence[LinkedFootnotePair]) -> str:
    """Emit standard Pandoc/GFM footnote definition block."""
    lines = [f"[^{p.definition.note_id}]: {p.definition.body_text}" for p in pairs]
    return "\n".join(lines)
