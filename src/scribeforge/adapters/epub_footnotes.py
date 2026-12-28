"""EPUB 3 popup footnote linking and semantic table rendering helpers.

Shared by the EPUB 3, HTML5, and Markdown exporters so that:
1. Footnote blocks whose leading marker matches one or more inline references in
   the same chapter become standard EPUB 3 popup notes (``epub:type="noteref"``
   inline superscript links -> ``<aside epub:type="footnote">`` inside a
   chapter-end ``<section epub:type="footnotes">`` with ``role="doc-backlink"``
   return arrows). Duplicate footnote numbers within a chapter are disambiguated
   strictly by page locality; any ambiguous or unreferenced footnote stays
   safely in place so zero text is ever guessed or lost.
2. ``LineRole.TABLE`` blocks are parsed conservatively into semantic ``<table>``
   elements (``<thead>`` + ``<tbody>``) for EPUB 3 / HTML5 and GFM pipe tables
   for Markdown. When column structure cannot be parsed reliably without
   guessing, the original text is preserved intact in a readable fallback block.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from xml.sax.saxutils import quoteattr

from scribeforge.adapters.export_common import render_inline_markup, strip_inline_emphasis
from scribeforge.domain.flow import FlowDocument, FlowParagraph
from scribeforge.domain.paragraphs import LineRole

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

# Leading marker patterns for footnote definitions.
_DEF_MARKER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("circled", re.compile(r"^\s*([①-⑳㉑-㉟])\s*")),
    ("cjk_explicit", re.compile(r"^\s*(?:注|註)\s*(\d{1,3}|[①-⑳])[:：.\s]+")),
    ("bracketed", re.compile(r"^\s*(?:\[|【|〔)(\d{1,3})(?:\]|】|〕)\s*")),
    ("parenthesized", re.compile(r"^\s*(?:\(|（)(\d{1,3})(?:\)|）)\s*")),
    # OCR engines (notably PaddleOCR) frequently misread circled numerals (①-㉟)
    # as half-parenthesized digits like "1）" or "1)". Restrict to 1..35.
    ("half_paren", re.compile(r"^\s*([1-9]|[12]\d|3[0-5])\s*[)）]\s*(?=\S)")),
    ("superscript", re.compile(r"^\s*([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3})\s*")),
    ("symbol", re.compile(r"^\s*([*†‡§¶]{1,2})\s+")),
)

# Bare-digit / punctuation-delimited OCR marker fallback used strictly inside
# already-identified LineRole.FOOTNOTE blocks (e.g. "1圣牌：..." or "1. 释义").
# Excludes multi-digit numbers > 35 and date/unit suffixes ("15页", "3月").
_OCR_FOOTNOTE_BARE_DIGIT_RE = re.compile(
    r"^\s*([1-9]|[12]\d|3[0-5])(?![\d年月日号页章节卷册版元%％万千百十亿分秒时米克斤])"
    r"(?:[、.]\s*(?!\d)|\s+(?=\S)|(?=[\u4e00-\u9fff《「“]))"
)

# Leading OCR noise stripped only when extracting a "<headword>：explanation" gloss.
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
_DIALOGUE_OPEN_QUOTES = frozenset("“「『\"'")
_WRAPPER_QUOTE_CHARS = "《》“”「」『』\"'‘’()（）[]【】〔〕 \t\r\n"
_CONTEXT_TRAIL_STRIP = " \t\r\n”’」』》)）\"'，。、；;,.!！?？"

# Inline reference patterns inside body paragraphs.
_INLINE_MARKER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("circled", re.compile(r"([①-⑳㉑-㉟])")),
    ("cjk_explicit", re.compile(r"(?:注|註)\s*(\d{1,3}|[①-⑳])")),
    ("bracketed", re.compile(r"(?:\[|【|〔)(\d{1,3})(?:\]|】|〕)")),
    ("parenthesized", re.compile(r"(?<=\S)(?:\(|（)(\d{1,3})(?:\)|）)")),
    ("superscript", re.compile(r"([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3})")),
    ("symbol", re.compile(r"(?<=\S)([†‡§¶]|\*{1,2})(?=[\s,.;:，。；：]|$)")),
)

_HTML_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")
_UNESCAPED_PIPE_RE = re.compile(r"(?<!\\)\|")
_MULTI_SPACE_RE = re.compile(r" {2,}")


def _normalize_marker_key(style: str, raw_group: str) -> str:
    if style == "circled":
        return _CIRCLED_MAP.get(raw_group, raw_group)
    if style == "cjk_explicit":
        return _CIRCLED_MAP.get(raw_group, raw_group)
    if style == "superscript":
        return "".join(_SUPERSCRIPT_MAP.get(ch, ch) for ch in raw_group)
    if style == "symbol":
        return f"{_SYMBOL_MAP.get(raw_group[0], raw_group)}_{len(raw_group)}"
    return raw_group.lstrip("0") or "0"


def extract_footnote_marker_key(
    text: str,
    *,
    allow_ocr_bare_digit: bool = False,
) -> str | None:
    """Return a normalized marker key if ``text`` begins with a footnote marker.

    When ``allow_ocr_bare_digit`` is True (for blocks already classified as
    ``LineRole.FOOTNOTE``), also recognizes bare-digit / dotted OCR misreads of
    circled numerals such as ``1圣牌：...`` or ``1. 释义``.
    """

    stripped = strip_inline_emphasis(text)
    for style, pattern in _DEF_MARKER_PATTERNS:
        match = pattern.match(stripped)
        if match:
            return _normalize_marker_key(style, match.group(1))
    if allow_ocr_bare_digit:
        bare = _OCR_FOOTNOTE_BARE_DIGIT_RE.match(stripped)
        if bare:
            return _normalize_marker_key("bare_digit", bare.group(1))
    return None


_HEADWORD_TRAILING_PAREN_RE = re.compile(r"\s*[（(][^）)]{1,24}[）)]\s*$")


def _extract_footnote_headword(text: str) -> str | None:
    """Extract the glossed headword from a ``<term>：explanation`` footnote candidate.

    Returns ``None`` for dialogue lines (e.g. ``张三：“你好。”``), overly short
    fragments, or non-gloss sentences so term-anchored matching stays fail-closed.
    """

    plain = strip_inline_emphasis(text).strip()
    if not plain:
        return None
    cleaned = _LEADING_OCR_NOISE_RE.sub("", plain, count=1).strip()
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
    # Reject headwords that look like full clauses containing sentence punctuation.
    if any(ch in headword for ch in "，。！？；,;!?\n"):
        return None
    return headword


def _context_matches_headword(
    paragraphs: Sequence[FlowParagraph],
    body_index: int,
    body_plain: str,
    marker_start: int,
    headword: str,
) -> bool:
    """Return True when the text immediately before ``marker_start`` ends with ``headword``."""

    window_start = max(0, marker_start - len(headword) - 16)
    prefix = body_plain[window_start:marker_start]
    # If a verse/broken line split the headword across two adjacent paragraphs on
    # the same page (e.g. "远手" / "点①"), prepend the trailing fragment of the
    # immediately preceding non-footnote paragraph on that page.
    if len(prefix.strip()) < len(headword) and body_index > 0:
        prev_para = paragraphs[body_index - 1]
        cur_para = paragraphs[body_index]
        if (
            prev_para.role not in (LineRole.FOOTNOTE, LineRole.HEADING, LineRole.TABLE)
            and prev_para.end_page == cur_para.start_page
        ):
            prev_plain = strip_inline_emphasis(prev_para.text)
            prefix = prev_plain[-(len(headword) + 8) :] + prefix

    normalized_prefix = re.sub(r"[\r\n]+", "", prefix).rstrip(_CONTEXT_TRAIL_STRIP)
    if not normalized_prefix:
        return False
    return normalized_prefix.casefold().endswith(headword.casefold())


def _scan_inline_markers(text: str) -> list[tuple[int, int, str]]:
    """Return non-overlapping ``(start, end, marker_key)`` matches in reading order."""

    raw_matches: list[tuple[int, int, str]] = []
    for style, pattern in _INLINE_MARKER_PATTERNS:
        for match in pattern.finditer(text):
            key = _normalize_marker_key(style, match.group(1))
            raw_matches.append((match.start(), match.end(), key))
    if not raw_matches:
        return []
    raw_matches.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    selected: list[tuple[int, int, str]] = []
    cursor = 0
    for start, end, key in raw_matches:
        if start < cursor:
            continue
        selected.append((start, end, key))
        cursor = end
    return selected


@dataclass(frozen=True, slots=True)
class InlineNoterefTarget:
    """One exact inline footnote reference occurrence inside a body paragraph."""

    paragraph_index: int
    marker_key: str
    occurrence_index: int  # 0-based index among occurrences of marker_key in this paragraph
    note_id: str
    ref_id: str
    preview: str


@dataclass(frozen=True, slots=True)
class LinkedDocumentFootnote:
    """One footnote paragraph linked to one or more inline references in the same chapter."""

    paragraph_index: int
    note_id: str
    ref_ids: tuple[str, ...]
    marker_key: str
    paragraph: FlowParagraph

    @property
    def ref_id(self) -> str:
        """Primary (first) inline reference ID for backward-compatible callers."""

        return self.ref_ids[0]


@dataclass(frozen=True, slots=True)
class DocumentFootnotePlan:
    """Chapter-level plan mapping exact inline reference occurrences to popup footnotes."""

    inline_targets_by_paragraph: dict[int, tuple[InlineNoterefTarget, ...]]
    linked_footnotes: tuple[LinkedDocumentFootnote, ...]
    moved_paragraph_indices: frozenset[int]
    unlinked_inline_ref_count: int = 0


def _paragraph_covers_page(paragraph: FlowParagraph, page_index: int) -> bool:
    return paragraph.start_page <= page_index <= paragraph.end_page


def build_document_footnote_plan(document: FlowDocument) -> DocumentFootnotePlan:
    """Match footnote blocks to inline reference occurrences in ``document``.

    Disambiguation rules (strictly fail-closed, never guessing):
    * Every inline occurrence of a marker in a non-footnote paragraph is tracked
      independently with its exact ``(paragraph_index, marker_key, occurrence_index)``.
    * Pass 1 (marker-key matching):
      - Recognizes standard markers and OCR-mangled footnote markers (e.g. ``1）``,
        ``1)``, and bare-digit prefixes inside ``LineRole.FOOTNOTE`` blocks).
      - When a ``marker_key`` has exactly ONE footnote definition in the chapter,
        all inline occurrences of that ``marker_key`` in the chapter bind to it.
      - When a ``marker_key`` has MULTIPLE footnote definitions in the chapter:
        if two definitions share the same ``start_page``, they stay unlinked;
        otherwise each definition on page ``p`` binds to inline occurrences
        covering page ``p``. When a body paragraph spans multiple conflicting
        definition pages, a unique ``<headword>：`` gloss match against the
        text immediately preceding the inline marker disambiguates safely.
    * Pass 2 (missing/misread marker recovery on ``LineRole.FOOTNOTE``):
      - Any still-unlinked inline reference whose preceding term uniquely matches
        a ``<headword>：`` gloss on an unlinked ``LineRole.FOOTNOTE`` paragraph on
        the same page binds to it.
    * Pass 3 (OCR-demoted ``LineRole.BODY`` footnote recovery):
      - Any inline reference STILL unlinked after Passes 1–2 binds to a trailing
        ``LineRole.BODY`` paragraph on the same page ONLY when that paragraph
        follows the reference, contains no inline markers of its own, and is the
        unique ``<headword>：`` gloss matching the term before the inline marker.
    * A footnote definition with zero bound inline occurrences is NEVER moved.
    """

    # Discover every inline marker occurrence in non-footnote/heading/table paragraphs.
    # key -> list of (paragraph_index, occurrence_index, char_start, plain_text, paragraph)
    body_occurrences_by_key: dict[str, list[tuple[int, int, int, str, FlowParagraph]]] = {}
    all_inline_occurrences: list[tuple[int, int, int, str, str, FlowParagraph]] = []
    body_para_indices_with_inline: set[int] = set()

    for idx, paragraph in enumerate(document.paragraphs):
        if paragraph.role in (LineRole.FOOTNOTE, LineRole.HEADING, LineRole.TABLE):
            continue
        plain = strip_inline_emphasis(paragraph.text)
        per_key_count: dict[str, int] = {}
        for start, _end, key in _scan_inline_markers(plain):
            occ_idx = per_key_count.get(key, 0)
            per_key_count[key] = occ_idx + 1
            body_para_indices_with_inline.add(idx)
            body_occurrences_by_key.setdefault(key, []).append(
                (idx, occ_idx, start, plain, paragraph)
            )
            all_inline_occurrences.append((idx, occ_idx, start, key, plain, paragraph))

    if not all_inline_occurrences:
        return DocumentFootnotePlan({}, (), frozenset(), 0)

    # Collect footnote definitions grouped by normalized marker_key.
    defs_by_key: dict[str, list[tuple[int, FlowParagraph]]] = {}
    bare_digit_def_indices: set[int] = set()
    all_footnote_paragraphs: list[tuple[int, FlowParagraph]] = []
    headword_cache: dict[int, str | None] = {}

    def _headword_of(para_idx: int, para: FlowParagraph) -> str | None:
        if para_idx not in headword_cache:
            headword_cache[para_idx] = _extract_footnote_headword(para.text)
        return headword_cache[para_idx]

    for idx, paragraph in enumerate(document.paragraphs):
        if paragraph.role is LineRole.FOOTNOTE:
            all_footnote_paragraphs.append((idx, paragraph))
            strict_key = extract_footnote_marker_key(paragraph.text)
            if strict_key is not None:
                defs_by_key.setdefault(strict_key, []).append((idx, paragraph))
            else:
                ocr_key = extract_footnote_marker_key(paragraph.text, allow_ocr_bare_digit=True)
                if ocr_key is not None:
                    bare_digit_def_indices.add(idx)
                    defs_by_key.setdefault(ocr_key, []).append((idx, paragraph))

    def _bare_digit_conflicts_with_headword(
        fn_idx: int,
        fn_para: FlowParagraph,
        b_idx: int,
        b_plain: str,
        marker_start: int,
    ) -> bool:
        """Guard against OCR misreading e.g. '③昌族' as '1昌族' and hijacking '①'."""
        if fn_idx not in bare_digit_def_indices:
            return False
        hw = _headword_of(fn_idx, fn_para)
        if hw is None:
            return False
        if _context_matches_headword(document.paragraphs, b_idx, b_plain, marker_start, hw):
            return False
        # Only defer to Pass 2 if another inline ref on the same page actually matches hw.
        return any(
            _paragraph_covers_page(other_para, fn_para.start_page)
            and _context_matches_headword(
                document.paragraphs, other_idx, other_plain, other_start, hw
            )
            for other_idx, _other_occ, other_start, _other_key, other_plain, other_para in all_inline_occurrences
        )

    # Map footnote paragraph_index -> list of matched (body_para_idx, occ_idx)
    matched_by_def: dict[int, list[tuple[int, int]]] = {}
    def_key_by_index: dict[int, str] = {}
    def_para_by_index: dict[int, FlowParagraph] = {}
    bound_occurrences: set[tuple[int, str, int]] = set()

    def _bind(fn_idx: int, fn_para: FlowParagraph, key: str, b_idx: int, occ_idx: int) -> None:
        def_key_by_index[fn_idx] = key
        def_para_by_index[fn_idx] = fn_para
        matched_by_def.setdefault(fn_idx, []).append((b_idx, occ_idx))
        bound_occurrences.add((b_idx, key, occ_idx))

    # Pass 1: Marker-key matching with page locality & cross-page headword disambiguation.
    for key, defs in defs_by_key.items():
        occurrences = body_occurrences_by_key.get(key, ())
        if not occurrences:
            continue

        if len(defs) == 1:
            fn_idx, fn_para = defs[0]
            for b_idx, occ_idx, marker_start, b_plain, _b_para in occurrences:
                if _bare_digit_conflicts_with_headword(
                    fn_idx, fn_para, b_idx, b_plain, marker_start
                ):
                    continue
                _bind(fn_idx, fn_para, key, b_idx, occ_idx)
            continue

        # Multiple definitions share the same marker_key in this chapter.
        # Only definitions on a unique physical page can be disambiguated safely.
        page_counts: dict[int, int] = {}
        for _fn_idx, fn_para in defs:
            page_counts[fn_para.start_page] = page_counts.get(fn_para.start_page, 0) + 1

        unique_page_defs: dict[int, tuple[int, FlowParagraph]] = {
            fn_para.start_page: (fn_idx, fn_para)
            for fn_idx, fn_para in defs
            if page_counts[fn_para.start_page] == 1
        }
        all_def_pages = {fn_para.start_page for _fn_idx, fn_para in defs}

        for b_idx, occ_idx, marker_start, b_plain, b_para in occurrences:
            covering_pages = [p for p in all_def_pages if _paragraph_covers_page(b_para, p)]
            if len(covering_pages) == 1:
                target_page = covering_pages[0]
                if target_page in unique_page_defs:
                    fn_idx, fn_para = unique_page_defs[target_page]
                    if not _bare_digit_conflicts_with_headword(
                        fn_idx, fn_para, b_idx, b_plain, marker_start
                    ):
                        _bind(fn_idx, fn_para, key, b_idx, occ_idx)
                continue

            if len(covering_pages) > 1:
                # Paragraph spans multiple pages that each define this marker_key;
                # disambiguate ONLY if exactly one candidate's headword matches the
                # term immediately preceding this inline marker.
                term_matches: list[tuple[int, FlowParagraph]] = []
                for page_num in covering_pages:
                    candidate = unique_page_defs.get(page_num)
                    if candidate is None:
                        continue
                    c_idx, c_para = candidate
                    hw = _headword_of(c_idx, c_para)
                    if hw is not None and _context_matches_headword(
                        document.paragraphs, b_idx, b_plain, marker_start, hw
                    ):
                        term_matches.append((c_idx, c_para))
                if len(term_matches) == 1:
                    fn_idx, fn_para = term_matches[0]
                    _bind(fn_idx, fn_para, key, b_idx, occ_idx)

    # Pass 2: Recover unlinked LineRole.FOOTNOTE paragraphs whose marker was dropped
    # or misread by OCR (e.g. "远手点：..." or "1昌族：..." for "昌族③").
    for b_idx, occ_idx, marker_start, key, b_plain, b_para in all_inline_occurrences:
        if (b_idx, key, occ_idx) in bound_occurrences:
            continue
        fn_candidates: list[tuple[int, FlowParagraph]] = []
        for fn_idx, fn_para in all_footnote_paragraphs:
            if fn_idx in matched_by_def and def_key_by_index.get(fn_idx) != key:
                continue
            if not _paragraph_covers_page(b_para, fn_para.start_page):
                continue
            hw = _headword_of(fn_idx, fn_para)
            if hw is not None and _context_matches_headword(
                document.paragraphs, b_idx, b_plain, marker_start, hw
            ):
                fn_candidates.append((fn_idx, fn_para))
        if len(fn_candidates) == 1:
            fn_idx, fn_para = fn_candidates[0]
            _bind(fn_idx, fn_para, key, b_idx, occ_idx)

    # Pass 3: Recover OCR-demoted LineRole.BODY footnote definitions on the same page
    # strictly when the inline reference is STILL unlinked and a unique trailing
    # "<headword>：explanation" paragraph matches the term before the inline marker.
    if len(bound_occurrences) < len(all_inline_occurrences):
        body_gloss_candidates: list[tuple[int, FlowParagraph, str]] = []
        for q_idx, q_para in enumerate(document.paragraphs):
            if q_para.role is not LineRole.BODY:
                continue
            if q_idx in body_para_indices_with_inline:
                continue
            hw = _headword_of(q_idx, q_para)
            if hw is not None:
                body_gloss_candidates.append((q_idx, q_para, hw))

        for b_idx, occ_idx, marker_start, key, b_plain, b_para in all_inline_occurrences:
            if (b_idx, key, occ_idx) in bound_occurrences:
                continue
            body_matches: list[tuple[int, FlowParagraph]] = []
            for q_idx, q_para, hw in body_gloss_candidates:
                if q_idx <= b_idx:
                    continue
                if q_idx in matched_by_def and def_key_by_index.get(q_idx) != key:
                    continue
                if not _paragraph_covers_page(b_para, q_para.start_page):
                    continue
                if _context_matches_headword(document.paragraphs, b_idx, b_plain, marker_start, hw):
                    body_matches.append((q_idx, q_para))
            if len(body_matches) == 1:
                q_idx, q_para = body_matches[0]
                _bind(q_idx, q_para, key, b_idx, occ_idx)

    unlinked_inline_ref_count = len(all_inline_occurrences) - len(bound_occurrences)

    if not matched_by_def:
        return DocumentFootnotePlan({}, (), frozenset(), unlinked_inline_ref_count)

    # Emit linked footnotes in original document paragraph order so chapter-end
    # notes follow reading order and IDs are deterministic.
    inline_targets_mut: dict[int, list[InlineNoterefTarget]] = {}
    linked: list[LinkedDocumentFootnote] = []
    moved_indices: set[int] = set()

    for fn_seq, fn_idx in enumerate(sorted(matched_by_def), start=1):
        refs = matched_by_def[fn_idx]
        if not refs:
            continue
        fn_para = def_para_by_index[fn_idx]
        key = def_key_by_index[fn_idx]
        note_id = f"fn-{document.item_id}-{fn_seq}"
        preview = strip_inline_emphasis(fn_para.text).strip()

        ref_ids: list[str] = []
        for ref_seq, (b_idx, occ_idx) in enumerate(refs, start=1):
            ref_id = f"fnref-{document.item_id}-{fn_seq}-{ref_seq}"
            ref_ids.append(ref_id)
            inline_targets_mut.setdefault(b_idx, []).append(
                InlineNoterefTarget(
                    paragraph_index=b_idx,
                    marker_key=key,
                    occurrence_index=occ_idx,
                    note_id=note_id,
                    ref_id=ref_id,
                    preview=preview,
                )
            )

        linked.append(
            LinkedDocumentFootnote(
                paragraph_index=fn_idx,
                note_id=note_id,
                ref_ids=tuple(ref_ids),
                marker_key=key,
                paragraph=fn_para,
            )
        )
        moved_indices.add(fn_idx)

    inline_targets = {b_idx: tuple(items) for b_idx, items in inline_targets_mut.items()}
    return DocumentFootnotePlan(
        inline_targets_by_paragraph=inline_targets,
        linked_footnotes=tuple(linked),
        moved_paragraph_indices=frozenset(moved_indices),
        unlinked_inline_ref_count=unlinked_inline_ref_count,
    )


def inject_noteref_links(
    rendered_html: str,
    targets: Sequence[InlineNoterefTarget],
    *,
    epub_mode: bool,
) -> str:
    """Wrap exact targeted footnote marker occurrences with ``<a>`` noteref links.

    Operates strictly on text nodes outside XML/HTML tags, tracks occurrence
    indexes per ``marker_key`` so duplicate markers never overwrite each other,
    and preserves every verified character verbatim.
    """

    if not targets:
        return rendered_html

    target_by_occ: dict[tuple[str, int], InlineNoterefTarget] = {
        (target.marker_key, target.occurrence_index): target for target in targets
    }
    seen_counts: dict[str, int] = {}
    tokens = _HTML_TAG_SPLIT_RE.split(rendered_html)
    out: list[str] = []

    for token in tokens:
        if not token or token.startswith("<"):
            out.append(token)
            continue

        matches = _scan_inline_markers(token)
        if not matches:
            out.append(token)
            continue

        cursor = 0
        piece: list[str] = []
        for start, end, key in matches:
            occ_idx = seen_counts.get(key, 0)
            seen_counts[key] = occ_idx + 1
            target = target_by_occ.get((key, occ_idx))
            if target is None:
                continue
            raw_marker = token[start:end]
            piece.append(token[cursor:start])
            if epub_mode:
                piece.append(
                    f'<a epub:type="noteref" role="doc-noteref" class="noteref" '
                    f'id="{target.ref_id}" href="#{target.note_id}">'
                    f"<sup>{raw_marker}</sup></a>"
                )
            else:
                piece.append(
                    f'<a role="doc-noteref" class="noteref" id="{target.ref_id}" '
                    f'href="#{target.note_id}" title={quoteattr(target.preview)}>'
                    f"<sup>{raw_marker}</sup></a>"
                )
            cursor = end
        piece.append(token[cursor:])
        out.append("".join(piece))

    return "".join(out)


def inject_markdown_noterefs(
    text: str,
    targets: Sequence[InlineNoterefTarget],
) -> str:
    """Replace exact targeted footnote marker occurrences with ``[^note_id]`` refs."""

    if not targets:
        return text

    target_by_occ: dict[tuple[str, int], InlineNoterefTarget] = {
        (target.marker_key, target.occurrence_index): target for target in targets
    }
    matches = _scan_inline_markers(text)
    if not matches:
        return text

    seen_counts: dict[str, int] = {}
    cursor = 0
    piece: list[str] = []
    for start, end, key in matches:
        occ_idx = seen_counts.get(key, 0)
        seen_counts[key] = occ_idx + 1
        target = target_by_occ.get((key, occ_idx))
        if target is None:
            continue
        piece.append(text[cursor:start])
        piece.append(f"[^{target.note_id}]")
        cursor = end
    piece.append(text[cursor:])
    return "".join(piece)


def _render_backlinks(ref_ids: Sequence[str]) -> str:
    if len(ref_ids) == 1:
        return (
            f'<a href="#{ref_ids[0]}" role="doc-backlink" class="footnote-backlink" '
            f'aria-label="返回正文">↩</a>'
        )
    return "".join(
        f'<a href="#{ref_id}" role="doc-backlink" class="footnote-backlink" '
        f'aria-label="返回正文第{idx}处">↩{idx}</a>'
        for idx, ref_id in enumerate(ref_ids, start=1)
    )


def render_epub_footnotes_section(footnotes: Sequence[LinkedDocumentFootnote]) -> str:
    """Render chapter-end EPUB 3 popup footnotes section with back-links."""

    if not footnotes:
        return ""
    items: list[str] = []
    for note in footnotes:
        inline = render_inline_markup(note.paragraph.text)
        backlinks = _render_backlinks(note.ref_ids)
        items.append(
            f'<aside epub:type="footnote" role="doc-footnote" class="footnote" '
            f'id="{note.note_id}"><p>{inline}{backlinks}</p></aside>'
        )
    return (
        '<section epub:type="footnotes" role="doc-endnotes" class="footnotes">'
        f"{''.join(items)}</section>"
    )


def render_html5_footnotes_section(footnotes: Sequence[LinkedDocumentFootnote]) -> str:
    """Render chapter-end HTML5 footnotes section with back-links."""

    if not footnotes:
        return ""
    items: list[str] = []
    for note in footnotes:
        inline = render_inline_markup(note.paragraph.text)
        backlinks = _render_backlinks(note.ref_ids)
        items.append(
            f'<aside role="doc-footnote" class="footnote" id="{note.note_id}">'
            f"<p>{inline}{backlinks}</p></aside>"
        )
    return f'<section role="doc-endnotes" class="footnotes">{"".join(items)}</section>'


# ---------------------------------------------------------------------------
# Structured Table Parsing & Safe-Fallback Rendering
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TableParseResult:
    """Result of parsing a ``LineRole.TABLE`` block without guessing column structure."""

    rows: tuple[tuple[str, ...], ...]
    delimiter_mode: str  # "pipe" | "tab" | "spaces" | "unparsed"
    is_structured: bool
    has_header: bool


def _split_pipe_row(line: str) -> list[str]:
    """Split one pipe-delimited row while preserving escaped ``\\|`` and empty edge cells."""

    stripped = line.strip().removeprefix("|")
    if stripped.endswith("|") and not stripped.endswith(r"\|"):
        stripped = stripped[:-1]
    parts = _UNESCAPED_PIPE_RE.split(stripped)
    return [part.strip().replace(r"\|", "|") for part in parts]


def _has_unescaped_pipe(line: str) -> bool:
    return bool(_UNESCAPED_PIPE_RE.search(line))


def parse_table(text: str) -> TableParseResult:
    """Conservatively parse a ``LineRole.TABLE`` block into rows and cells.

    Requires a consistent delimiter across every non-empty row so OCR lines with
    missing delimiters or prose-like single-column lines are never guessed into
    arbitrary columns. Unparseable blocks return ``is_structured=False`` so
    exporters preserve the raw text verbatim.
    """

    raw_lines = [line for line in text.split("\n") if line.strip()]
    if not raw_lines:
        return TableParseResult(
            rows=(), delimiter_mode="unparsed", is_structured=False, has_header=False
        )

    # 1. Pipe-delimited table: every row must carry at least one unescaped pipe.
    if all(_has_unescaped_pipe(line) for line in raw_lines):
        parsed = [_split_pipe_row(line) for line in raw_lines]
        if any(len(row) >= 2 for row in parsed):
            max_cols = max(len(row) for row in parsed)
            normalized = tuple(tuple(row + [""] * (max_cols - len(row))) for row in parsed)
            return TableParseResult(
                rows=normalized,
                delimiter_mode="pipe",
                is_structured=True,
                has_header=len(normalized) >= 2,
            )

    # 2. Tab-delimited table: every row must carry at least one tab (preserving empty cells).
    if all("\t" in line for line in raw_lines):
        parsed = [[cell.strip() for cell in line.split("\t")] for line in raw_lines]
        if any(len(row) >= 2 for row in parsed):
            max_cols = max(len(row) for row in parsed)
            normalized = tuple(tuple(row + [""] * (max_cols - len(row))) for row in parsed)
            return TableParseResult(
                rows=normalized,
                delimiter_mode="tab",
                is_structured=True,
                has_header=len(normalized) >= 2,
            )

    # 3. Multi-space-delimited table: every row must split into >= 2 columns on 2+ spaces.
    if all(_MULTI_SPACE_RE.search(line.strip()) for line in raw_lines):
        parsed = [
            [cell.strip() for cell in _MULTI_SPACE_RE.split(line.strip())] for line in raw_lines
        ]
        if all(len(row) >= 2 for row in parsed):
            max_cols = max(len(row) for row in parsed)
            normalized = tuple(tuple(row + [""] * (max_cols - len(row))) for row in parsed)
            return TableParseResult(
                rows=normalized,
                delimiter_mode="spaces",
                is_structured=True,
                has_header=len(normalized) >= 2,
            )

    # Otherwise: missing delimiters or inconsistent structure -> do not guess.
    return TableParseResult(
        rows=(),
        delimiter_mode="unparsed",
        is_structured=False,
        has_header=False,
    )


def parse_table_rows(text: str) -> list[list[str]]:
    """Return parsed rows when structured, or single-cell raw rows when unparseable."""

    result = parse_table(text)
    if result.is_structured:
        return [list(row) for row in result.rows]
    return [[line.strip()] for line in text.split("\n") if line.strip()]


def render_table_html(text: str, *, xhtml: bool = True) -> str:
    """Render a ``LineRole.TABLE`` block as semantic ``<table>`` or safe raw fallback."""

    result = parse_table(text)
    if not result.is_structured:
        raw_lines = [line for line in text.split("\n") if line.strip()]
        if not raw_lines:
            return ""
        br = "<br/>" if xhtml else "<br>"
        joined = br.join(render_inline_markup(line) for line in raw_lines)
        return f'<div class="sf-table-fallback"><p>{joined}</p></div>'

    rows = result.rows
    parts = ['<table class="sf-table">']
    if result.has_header:
        header_cells = "".join(f"<th>{render_inline_markup(cell)}</th>" for cell in rows[0])
        parts.append(f"<thead><tr>{header_cells}</tr></thead>")
        body_rows = rows[1:]
    else:
        body_rows = rows

    body_html = "".join(
        "<tr>" + "".join(f"<td>{render_inline_markup(cell)}</td>" for cell in row) + "</tr>"
        for row in body_rows
    )
    parts.append(f"<tbody>{body_html}</tbody></table>")
    return "".join(parts)


def render_table_markdown(text: str) -> str:
    """Render a ``LineRole.TABLE`` block as a GFM table or preserved raw text fallback."""

    result = parse_table(text)
    if not result.is_structured:
        return text

    rows = result.rows

    def _fmt_row(cells: Sequence[str]) -> str:
        escaped = [cell.replace("|", r"\|") for cell in cells]
        return "| " + " | ".join(escaped) + " |"

    lines = [_fmt_row(rows[0]), "| " + " | ".join("---" for _ in rows[0]) + " |"]
    for row in rows[1:]:
        lines.append(_fmt_row(row))
    return "\n".join(lines)
