"""EPUB 3 popup footnote linking and semantic table rendering helpers.

Shared by the EPUB 3 and HTML5 / Markdown exporters so that:
1. Footnote blocks whose leading marker matches an inline reference in the same
   chapter become standard EPUB 3 popup notes (``epub:type="noteref"`` inline
   superscript link -> ``<aside epub:type="footnote">`` inside a chapter-end
   ``<section epub:type="footnotes">`` with a ``role="doc-backlink"`` return
   arrow). Unmatched footnotes remain safely in place so zero text is ever lost.
2. ``LineRole.TABLE`` blocks are parsed into semantic ``<table>`` elements
   (``<thead>`` + ``<tbody>``) for EPUB 3 / HTML5 and GFM pipe tables for
   Markdown while preserving every verified character.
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
    ("superscript", re.compile(r"^\s*([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3})\s*")),
    ("symbol", re.compile(r"^\s*([*†‡§¶]{1,2})\s+")),
)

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
_TABLE_PIPE_RE = re.compile(r"\s*\|\s*")
_TABLE_GAP_RE = re.compile(r"\t+|\s{2,}")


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


def extract_footnote_marker_key(text: str) -> str | None:
    """Return a normalized marker key if ``text`` begins with a footnote marker."""

    stripped = strip_inline_emphasis(text)
    for style, pattern in _DEF_MARKER_PATTERNS:
        match = pattern.match(stripped)
        if match:
            return _normalize_marker_key(style, match.group(1))
    return None


@dataclass(frozen=True, slots=True)
class LinkedDocumentFootnote:
    """One footnote paragraph linked to an inline reference in the same chapter."""

    paragraph_index: int
    note_id: str
    ref_id: str
    marker_key: str
    paragraph: FlowParagraph


@dataclass(frozen=True, slots=True)
class DocumentFootnotePlan:
    """Chapter-level plan mapping inline references to popup footnotes."""

    # paragraph_index -> list of (marker_key, note_id, ref_id, plain_preview)
    inline_targets_by_paragraph: dict[int, list[tuple[str, str, str, str]]]
    linked_footnotes: tuple[LinkedDocumentFootnote, ...]
    moved_paragraph_indices: frozenset[int]


def build_document_footnote_plan(document: FlowDocument) -> DocumentFootnotePlan:
    """Match ``LineRole.FOOTNOTE`` blocks to inline reference markers in ``document``.

    Matches on the same physical page first, then falls back to the rest of the
    chapter. Only footnotes that match an inline reference are moved to the
    chapter's end-of-section popup footnotes block; unlinked footnotes stay in
    place so no verified text is ever silently reordered without a link.
    """

    footnote_candidates: list[tuple[int, str, FlowParagraph]] = []
    for idx, paragraph in enumerate(document.paragraphs):
        if paragraph.role is LineRole.FOOTNOTE:
            key = extract_footnote_marker_key(paragraph.text)
            if key is not None:
                footnote_candidates.append((idx, key, paragraph))

    if not footnote_candidates:
        return DocumentFootnotePlan({}, (), frozenset())

    # Discover all inline marker occurrences in non-footnote paragraphs.
    # Each entry: (paragraph_index, start_page, marker_key)
    body_markers: list[tuple[int, int, str]] = []
    for idx, paragraph in enumerate(document.paragraphs):
        if paragraph.role in (LineRole.FOOTNOTE, LineRole.HEADING, LineRole.TABLE):
            continue
        plain = strip_inline_emphasis(paragraph.text)
        seen_in_para: set[str] = set()
        for style, pattern in _INLINE_MARKER_PATTERNS:
            for match in pattern.finditer(plain):
                key = _normalize_marker_key(style, match.group(1))
                if key not in seen_in_para:
                    seen_in_para.add(key)
                    body_markers.append((idx, paragraph.start_page, key))

    used_body_keys: set[tuple[int, str]] = set()
    inline_targets: dict[int, list[tuple[str, str, str, str]]] = {}
    linked: list[LinkedDocumentFootnote] = []
    moved_indices: set[int] = set()

    for fn_seq, (fn_idx, key, fn_para) in enumerate(footnote_candidates, start=1):
        # Prefer same-page match, then chapter-wide match.
        chosen_body_idx: int | None = None
        for b_idx, b_page, b_key in body_markers:
            if (
                b_key == key
                and b_page == fn_para.start_page
                and (b_idx, b_key) not in used_body_keys
            ):
                chosen_body_idx = b_idx
                break
        if chosen_body_idx is None:
            for b_idx, _b_page, b_key in body_markers:
                if b_key == key and (b_idx, b_key) not in used_body_keys:
                    chosen_body_idx = b_idx
                    break
        if chosen_body_idx is None:
            continue

        used_body_keys.add((chosen_body_idx, key))
        note_id = f"fn-{document.item_id}-{fn_seq}"
        ref_id = f"fnref-{document.item_id}-{fn_seq}"
        preview = strip_inline_emphasis(fn_para.text).strip()
        inline_targets.setdefault(chosen_body_idx, []).append((key, note_id, ref_id, preview))
        linked.append(
            LinkedDocumentFootnote(
                paragraph_index=fn_idx,
                note_id=note_id,
                ref_id=ref_id,
                marker_key=key,
                paragraph=fn_para,
            )
        )
        moved_indices.add(fn_idx)

    return DocumentFootnotePlan(
        inline_targets_by_paragraph=inline_targets,
        linked_footnotes=tuple(linked),
        moved_paragraph_indices=frozenset(moved_indices),
    )


def inject_noteref_links(
    rendered_html: str,
    targets: Sequence[tuple[str, str, str, str]],
    *,
    epub_mode: bool,
) -> str:
    """Wrap matched footnote markers in ``rendered_html`` with ``<a>`` noteref links.

    Operates strictly on text nodes outside XML/HTML tags and preserves the exact
    characters of the matched marker so zero verified text is added or lost.
    """

    if not targets:
        return rendered_html

    remaining: dict[str, tuple[str, str, str]] = {
        key: (note_id, ref_id, preview) for key, note_id, ref_id, preview in targets
    }
    tokens = _HTML_TAG_SPLIT_RE.split(rendered_html)
    out: list[str] = []

    for token in tokens:
        if not token or token.startswith("<") or not remaining:
            out.append(token)
            continue

        # Find all non-overlapping matches in this text node whose key is pending.
        candidates: list[tuple[int, int, str]] = []
        for style, pattern in _INLINE_MARKER_PATTERNS:
            for match in pattern.finditer(token):
                key = _normalize_marker_key(style, match.group(1))
                if key in remaining:
                    candidates.append((match.start(), match.end(), key))
        if not candidates:
            out.append(token)
            continue

        candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))
        cursor = 0
        piece: list[str] = []
        for start, end, key in candidates:
            if start < cursor or key not in remaining:
                continue
            note_id, ref_id, preview = remaining.pop(key)
            raw_marker = token[start:end]
            piece.append(token[cursor:start])
            if epub_mode:
                piece.append(
                    f'<a epub:type="noteref" role="doc-noteref" class="noteref" '
                    f'id="{ref_id}" href="#{note_id}"><sup>{raw_marker}</sup></a>'
                )
            else:
                piece.append(
                    f'<a role="doc-noteref" class="noteref" id="{ref_id}" '
                    f'href="#{note_id}" title={quoteattr(preview)}>'
                    f"<sup>{raw_marker}</sup></a>"
                )
            cursor = end
        piece.append(token[cursor:])
        out.append("".join(piece))

    return "".join(out)


def inject_markdown_noterefs(
    text: str,
    targets: Sequence[tuple[str, str, str, str]],
) -> str:
    """Replace matched footnote markers in Markdown text with ``[^note_id]`` refs."""

    if not targets:
        return text

    remaining: dict[str, str] = {key: note_id for key, note_id, _ref_id, _preview in targets}
    candidates: list[tuple[int, int, str]] = []
    for style, pattern in _INLINE_MARKER_PATTERNS:
        for match in pattern.finditer(text):
            key = _normalize_marker_key(style, match.group(1))
            if key in remaining:
                candidates.append((match.start(), match.end(), key))
    if not candidates:
        return text

    candidates.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    cursor = 0
    piece: list[str] = []
    for start, end, key in candidates:
        if start < cursor or key not in remaining:
            continue
        note_id = remaining.pop(key)
        piece.append(text[cursor:start])
        piece.append(f"[^{note_id}]")
        cursor = end
    piece.append(text[cursor:])
    return "".join(piece)


def render_epub_footnotes_section(footnotes: Sequence[LinkedDocumentFootnote]) -> str:
    """Render chapter-end EPUB 3 popup footnotes section with back-links."""

    if not footnotes:
        return ""
    items: list[str] = []
    for note in footnotes:
        inline = render_inline_markup(note.paragraph.text)
        items.append(
            f'<aside epub:type="footnote" role="doc-footnote" class="footnote" '
            f'id="{note.note_id}"><p>{inline}'
            f'<a href="#{note.ref_id}" role="doc-backlink" class="footnote-backlink" '
            f'aria-label="返回正文">↩</a></p></aside>'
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
        items.append(
            f'<aside role="doc-footnote" class="footnote" id="{note.note_id}">'
            f"<p>{inline}"
            f'<a href="#{note.ref_id}" role="doc-backlink" class="footnote-backlink" '
            f'aria-label="返回正文">↩</a></p></aside>'
        )
    return f'<section role="doc-endnotes" class="footnotes">{"".join(items)}</section>'


def parse_table_rows(text: str) -> list[list[str]]:
    """Split a ``LineRole.TABLE`` block into rows and cells without dropping text."""

    raw_lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not raw_lines:
        return []

    rows: list[list[str]] = []
    for line in raw_lines:
        if "|" in line:
            trimmed = line.strip("|").strip()
            cells = [cell.strip() for cell in _TABLE_PIPE_RE.split(trimmed)]
        elif "\t" in line or "  " in line:
            cells = [cell.strip() for cell in _TABLE_GAP_RE.split(line)]
        else:
            cells = [line]
        rows.append(cells)

    max_cols = max((len(row) for row in rows), default=1)
    return [row + [""] * (max_cols - len(row)) for row in rows]


def render_table_html(text: str) -> str:
    """Render a ``LineRole.TABLE`` block as semantic XHTML / HTML5 ``<table>``."""

    rows = parse_table_rows(text)
    if not rows:
        return ""

    parts = ['<table class="sf-table">']
    if len(rows) >= 2:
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
    """Render a ``LineRole.TABLE`` block as a GitHub-flavored Markdown table."""

    rows = parse_table_rows(text)
    if not rows:
        return ""

    def _fmt_row(cells: Sequence[str]) -> str:
        escaped = [cell.replace("|", r"\|") for cell in cells]
        return "| " + " | ".join(escaped) + " |"

    lines = [_fmt_row(rows[0]), "| " + " | ".join("---" for _ in rows[0]) + " |"]
    for row in rows[1:]:
        lines.append(_fmt_row(row))
    return "\n".join(lines)
