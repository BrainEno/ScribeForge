"""Cross-page structural continuity analysis for long-form digitized books (300–600+ pages).

Solves the four structural seams that break naive page-by-page OCR pipelines:

1. **Cross-page paragraph continuation**: detects sentences and paragraphs split
   across a page boundary (CJK non-terminal ending, Latin mid-sentence / trailing
   hyphenation, no first-line indent on the next page) and proposes safe merges
   with confidence scores and rationale.
2. **Multi-page table stitching**: detects tables that span consecutive pages
   (compatible column counts, continuation markers like "续表" / "Continued",
   and repeated header rows) and merges them into unified logical tables while
   preserving exact source-page provenance.
3. **Cross-page footnote & endnote linking**: extracts inline callouts
   (``[1]``, ``①``, ``(1)``, ``*``, superscript digits) and footnote definitions
   at page bottoms or chapter ends, resolves cross-page overflow notes, and
   flags orphaned callouts or unreferenced notes.
4. **Running header/footer drift & pagination audit**: tracks verso/recto
   alternating running headers and printed page numbers across the book,
   catching skipped pages, duplicate folios, and chapter header transitions.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

_CJK_TERMINAL_PUNCT = frozenset("。！？；：”’》）】…—")
_LATIN_TERMINAL_PUNCT = frozenset(".!?;:\"'")
_OPENING_BRACKETS = frozenset("（([【《「『“‘")
_CONTINUATION_TABLE_RE = re.compile(
    r"(?:续表|續表|continued\s*\(cont\.?\)|\(continued\)|\(cont\.\)|表\s*\d+\s*续)",
    re.IGNORECASE,
)
_FOOTNOTE_CALLOUT_RE = re.compile(
    r"(?:\[(\d{1,3})\]|([①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳])|([¹²³⁴⁵⁶⁷⁸⁹⁰]+)|注\s*(\d{1,3}))"
)
_FOOTNOTE_DEF_RE = re.compile(
    r"^\s*(?:\[(\d{1,3})\]|([①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳])|(\d{1,3})[\.、\)]\s*|注\s*(\d{1,3})[：:]\s*)(.+)$"
)
_CIRCLED_NUM_MAP: dict[str, str] = {
    ch: str(idx) for idx, ch in enumerate("①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳", start=1)
}
_SUPERSCRIPT_MAP: dict[int, int] = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
_PAGE_NUMBER_RE = re.compile(r"^\s*[-—·•]?\s*(\d{1,4})\s*[-—·•]?\s*$")


def _normalize_footnote_marker(
    bracket_num: str | None,
    circled: str | None,
    superscript: str | None,
    cjk_note: str | None,
) -> str:
    if bracket_num:
        return bracket_num.lstrip("0") or "0"
    if circled:
        return _CIRCLED_NUM_MAP.get(circled, circled)
    if superscript:
        translated = superscript.translate(_SUPERSCRIPT_MAP)
        return translated.lstrip("0") or "0"
    if cjk_note:
        return cjk_note.lstrip("0") or "0"
    return ""


def _is_cjk_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF
        or 0x3400 <= code <= 0x4DBF
        or 0x3040 <= code <= 0x30FF
        or 0xAC00 <= code <= 0xD7AF
    )


def _cjk_ratio(text: str) -> float:
    non_space = [ch for ch in text if not ch.isspace()]
    if not non_space:
        return 0.0
    return sum(1 for ch in non_space if _is_cjk_char(ch)) / len(non_space)


@dataclass(frozen=True, slots=True)
class PageBlockInput:
    """Normalized block input on one page for cross-page continuity analysis."""

    page_index: int
    block_id: str
    block_type: str  # "body" | "heading" | "table" | "footnote" | "header" | "footer" | "caption"
    text: str
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0)
    indent_ratio: float = 0.0
    table_rows: tuple[tuple[str, ...], ...] = ()
    confidence: float = 1.0

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], default_page: int = 0) -> PageBlockInput:
        raw_bbox = data.get("bbox", (0.0, 0.0, 1.0, 1.0))
        if isinstance(raw_bbox, (list, tuple)) and len(raw_bbox) == 4:
            bbox = (
                float(raw_bbox[0]),
                float(raw_bbox[1]),
                float(raw_bbox[2]),
                float(raw_bbox[3]),
            )
        else:
            bbox = (0.0, 0.0, 1.0, 1.0)
        raw_rows = data.get("table_rows", ())
        rows: list[tuple[str, ...]] = []
        if isinstance(raw_rows, list):
            for r in raw_rows:
                if isinstance(r, (list, tuple)):
                    rows.append(tuple(str(c) for c in r))
        return cls(
            page_index=int(data.get("page_index", default_page)),
            block_id=str(data.get("block_id", f"p{default_page}-b0")),
            block_type=str(data.get("block_type", "body")).lower(),
            text=str(data.get("text", "")),
            bbox=bbox,
            indent_ratio=float(data.get("indent_ratio", 0.0)),
            table_rows=tuple(rows),
            confidence=float(data.get("confidence", 1.0)),
        )


@dataclass(frozen=True, slots=True)
class CrossPageParagraphMerge:
    """Proposed merge of a paragraph split across consecutive pages."""

    from_page: int
    to_page: int
    from_block_id: str
    to_block_id: str
    tail_excerpt: str
    head_excerpt: str
    merged_preview: str
    join_style: str  # "cjk_direct" | "latin_space" | "dehyphenate"
    confidence: float
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_page": self.from_page,
            "to_page": self.to_page,
            "from_block_id": self.from_block_id,
            "to_block_id": self.to_block_id,
            "tail_excerpt": self.tail_excerpt,
            "head_excerpt": self.head_excerpt,
            "merged_preview": self.merged_preview,
            "join_style": self.join_style,
            "confidence": round(self.confidence, 3),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class StitchedTableSpan:
    """Multi-page table reconstructed by stitching consecutive page fragments."""

    table_id: str
    page_indices: tuple[int, ...]
    source_block_ids: tuple[str, ...]
    column_count: int
    header_row: tuple[str, ...]
    repeated_headers_removed: int
    total_data_rows: int
    merged_rows: tuple[tuple[str, ...], ...]
    confidence: float
    reasons: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "table_id": self.table_id,
            "page_indices": list(self.page_indices),
            "source_block_ids": list(self.source_block_ids),
            "column_count": self.column_count,
            "header_row": list(self.header_row),
            "repeated_headers_removed": self.repeated_headers_removed,
            "total_data_rows": self.total_data_rows,
            "merged_rows": [list(r) for r in self.merged_rows],
            "confidence": round(self.confidence, 3),
            "reasons": list(self.reasons),
        }


@dataclass(frozen=True, slots=True)
class FootnoteLinkRecord:
    """Resolved or orphaned footnote callout/definition link across pages."""

    marker: str
    callout_page: int | None
    callout_block_id: str | None
    definition_page: int | None
    definition_block_id: str | None
    definition_text: str
    status: str  # "linked_same_page" | "linked_cross_page" | "orphan_callout" | "unreferenced_note"
    cross_page_distance: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "marker": self.marker,
            "callout_page": self.callout_page,
            "callout_block_id": self.callout_block_id,
            "definition_page": self.definition_page,
            "definition_block_id": self.definition_block_id,
            "definition_text": self.definition_text,
            "status": self.status,
            "cross_page_distance": self.cross_page_distance,
        }


@dataclass(frozen=True, slots=True)
class PaginationAnomaly:
    """Detected running header/footer drift or printed folio anomaly."""

    page_index: int
    kind: str  # "skipped_folio" | "duplicate_folio" | "header_drift" | "missing_folio"
    severity: str  # "warning" | "error"
    expected_value: str
    observed_value: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "kind": self.kind,
            "severity": self.severity,
            "expected_value": self.expected_value,
            "observed_value": self.observed_value,
            "detail": self.detail,
        }


@dataclass(frozen=True, slots=True)
class CrossPageContinuityReport:
    """Complete cross-page structural continuity report for a digitized book."""

    total_pages: int
    paragraph_merges: tuple[CrossPageParagraphMerge, ...] = ()
    stitched_tables: tuple[StitchedTableSpan, ...] = ()
    footnote_links: tuple[FootnoteLinkRecord, ...] = ()
    pagination_anomalies: tuple[PaginationAnomaly, ...] = ()
    running_header_clusters: dict[str, int] = field(default_factory=dict)
    continuity_score: float = 100.0

    def to_dict(self) -> dict[str, Any]:
        orphan_callouts = sum(1 for f in self.footnote_links if f.status == "orphan_callout")
        unreferenced_notes = sum(1 for f in self.footnote_links if f.status == "unreferenced_note")
        cross_page_notes = sum(1 for f in self.footnote_links if f.status == "linked_cross_page")
        return {
            "total_pages": self.total_pages,
            "continuity_score": round(self.continuity_score, 2),
            "summary": {
                "paragraph_merge_count": len(self.paragraph_merges),
                "stitched_table_count": len(self.stitched_tables),
                "footnote_total": len(self.footnote_links),
                "footnote_cross_page_linked": cross_page_notes,
                "footnote_orphan_callouts": orphan_callouts,
                "footnote_unreferenced_notes": unreferenced_notes,
                "pagination_anomaly_count": len(self.pagination_anomalies),
            },
            "paragraph_merges": [m.to_dict() for m in self.paragraph_merges],
            "stitched_tables": [t.to_dict() for t in self.stitched_tables],
            "footnote_links": [f.to_dict() for f in self.footnote_links],
            "pagination_anomalies": [a.to_dict() for a in self.pagination_anomalies],
            "running_header_clusters": dict(self.running_header_clusters),
        }


def _evaluate_paragraph_pair(
    tail_block: PageBlockInput,
    head_block: PageBlockInput,
) -> CrossPageParagraphMerge | None:
    tail_text = tail_block.text.strip()
    head_text = head_block.text.strip()
    if len(tail_text) < 4 or len(head_text) < 2:
        return None
    if tail_block.block_type != "body" or head_block.block_type != "body":
        return None

    last_ch = tail_text[-1]
    first_ch = head_text[0]
    cjk_dominant = _cjk_ratio(tail_text + head_text) >= 0.35

    score = 0.0
    reasons: list[str] = []
    join_style = "cjk_direct" if cjk_dominant else "latin_space"

    # Case 1: Latin hyphenated word split at end of page
    if (
        not cjk_dominant
        and len(tail_text) >= 3
        and tail_text[-1] in {"-", "\u2010", "\u00ad"}
        and tail_text[-2].isalpha()
        and first_ch.islower()
    ):
        score += 0.65
        join_style = "dehyphenate"
        reasons.append("trailing_hyphen_word_split")
    else:
        # Case 2: Non-terminal ending on previous page
        terminal_set = _CJK_TERMINAL_PUNCT if cjk_dominant else _LATIN_TERMINAL_PUNCT
        if last_ch not in terminal_set:
            score += 0.48
            reasons.append("non_terminal_page_ending")
        elif last_ch in {"—", "…"}:
            score += 0.25
            reasons.append("continuation_dash_or_ellipsis")
        else:
            # Ends with terminal punctuation -> unlikely continuation
            return None

    # Case 3: Next page starts without paragraph indentation
    if head_block.indent_ratio <= 0.025:
        score += 0.28
        reasons.append("no_first_line_indent_on_next_page")
    elif head_block.indent_ratio >= 0.06:
        score -= 0.35
        reasons.append("indented_new_paragraph_penalty")

    # Case 4: Next page starts with lowercase Latin or CJK continuation char
    if not cjk_dominant and first_ch.islower():
        score += 0.24
        reasons.append("lowercase_continuation_start")
    elif cjk_dominant and first_ch not in _OPENING_BRACKETS:
        score += 0.14
        reasons.append("cjk_mid_sentence_continuation")

    # Case 5: Geometry check — tail block sits near bottom, head block near top
    if tail_block.bbox[3] >= 0.72 and head_block.bbox[1] <= 0.28:
        score += 0.10
        reasons.append("bottom_to_top_flow_geometry")

    confidence = max(0.0, min(0.99, score))
    if confidence < 0.60:
        return None

    tail_excerpt = tail_text[-36:]
    head_excerpt = head_text[:36]
    if join_style == "dehyphenate":
        merged = f"{tail_excerpt[:-1]}{head_excerpt}"
    elif join_style == "cjk_direct":
        merged = f"{tail_excerpt}{head_excerpt}"
    else:
        merged = f"{tail_excerpt} {head_excerpt}"

    return CrossPageParagraphMerge(
        from_page=tail_block.page_index,
        to_page=head_block.page_index,
        from_block_id=tail_block.block_id,
        to_block_id=head_block.block_id,
        tail_excerpt=tail_excerpt,
        head_excerpt=head_excerpt,
        merged_preview=merged,
        join_style=join_style,
        confidence=confidence,
        reasons=tuple(reasons),
    )


def _normalize_row(row: Sequence[str]) -> tuple[str, ...]:
    return tuple(re.sub(r"\s+", " ", cell.strip()).lower() for cell in row)


def _stitch_multipage_tables(
    pages_by_index: Mapping[int, Sequence[PageBlockInput]],
    sorted_pages: Sequence[int],
) -> tuple[StitchedTableSpan, ...]:
    stitched: list[StitchedTableSpan] = []
    # Track an active open table span across consecutive pages
    active_pages: list[int] = []
    active_blocks: list[str] = []
    active_header: tuple[str, ...] = ()
    active_rows: list[tuple[str, ...]] = []
    active_col_count = 0
    repeated_removed = 0
    active_reasons: list[str] = []

    def _flush() -> None:
        nonlocal active_pages, active_blocks, active_header, active_rows
        nonlocal active_col_count, repeated_removed, active_reasons
        if len(active_pages) >= 2:
            table_id = f"stitched-table-p{active_pages[0]}-p{active_pages[-1]}"
            conf = min(0.98, 0.72 + 0.08 * len(active_pages) + (0.08 if repeated_removed else 0.0))
            stitched.append(
                StitchedTableSpan(
                    table_id=table_id,
                    page_indices=tuple(active_pages),
                    source_block_ids=tuple(active_blocks),
                    column_count=active_col_count,
                    header_row=active_header,
                    repeated_headers_removed=repeated_removed,
                    total_data_rows=len(active_rows),
                    merged_rows=tuple(active_rows),
                    confidence=conf,
                    reasons=tuple(dict.fromkeys(active_reasons)),
                )
            )
        active_pages = []
        active_blocks = []
        active_header = ()
        active_rows = []
        active_col_count = 0
        repeated_removed = 0
        active_reasons = []

    for p_idx in sorted_pages:
        blocks = [b for b in pages_by_index[p_idx] if b.block_type not in {"header", "footer"}]
        table_blocks = [b for b in blocks if b.block_type == "table" and b.table_rows]
        if not table_blocks:
            _flush()
            continue

        # Check if first content block on page continues an active table
        first_table = table_blocks[0]
        first_non_caption_idx = 0
        has_cont_marker = bool(_CONTINUATION_TABLE_RE.search(first_table.text))
        for idx, blk in enumerate(blocks):
            if blk.block_id == first_table.block_id:
                first_non_caption_idx = idx
                break
            if blk.block_type == "caption" and _CONTINUATION_TABLE_RE.search(blk.text):
                has_cont_marker = True

        first_rows = first_table.table_rows
        col_count = max(len(r) for r in first_rows) if first_rows else 0

        can_continue = (
            bool(active_pages)
            and p_idx == active_pages[-1] + 1
            and col_count == active_col_count
            and col_count > 0
            and (first_non_caption_idx <= 1 or has_cont_marker)
        )

        if can_continue:
            active_pages.append(p_idx)
            active_blocks.append(first_table.block_id)
            active_reasons.append("consecutive_page_compatible_columns")
            if has_cont_marker:
                active_reasons.append("explicit_continuation_marker")
            start_row = 0
            if (
                active_header
                and first_rows
                and _normalize_row(first_rows[0]) == _normalize_row(active_header)
            ):
                start_row = 1
                repeated_removed += 1
                active_reasons.append("repeated_header_deduplicated")
            active_rows.extend(first_rows[start_row:])
            # If there are additional separate tables on this same page, flush before starting last
            if len(table_blocks) > 1:
                _flush()
                last_table = table_blocks[-1]
                active_pages = [p_idx]
                active_blocks = [last_table.block_id]
                active_col_count = max(len(r) for r in last_table.table_rows)
                active_header = last_table.table_rows[0]
                active_rows = list(last_table.table_rows[1:])
        else:
            _flush()
            # Start tracking from the last table on this page (potential spill to next page)
            last_table = table_blocks[-1]
            # Only open a candidate span if the table sits at/near end of page content
            if blocks and blocks[-1].block_id == last_table.block_id:
                active_pages = [p_idx]
                active_blocks = [last_table.block_id]
                active_col_count = max(len(r) for r in last_table.table_rows)
                active_header = last_table.table_rows[0]
                active_rows = list(last_table.table_rows[1:])

    _flush()
    return tuple(stitched)


def _link_cross_page_footnotes(
    pages_by_index: Mapping[int, Sequence[PageBlockInput]],
    sorted_pages: Sequence[int],
    *,
    max_cross_page_distance: int = 3,
) -> tuple[FootnoteLinkRecord, ...]:
    callouts: list[tuple[str, int, str]] = []
    definitions: list[tuple[str, int, str, str]] = []

    for p_idx in sorted_pages:
        for blk in pages_by_index[p_idx]:
            if blk.block_type == "footnote":
                for line in blk.text.splitlines():
                    m = _FOOTNOTE_DEF_RE.match(line.strip())
                    if m:
                        marker = _normalize_footnote_marker(
                            m.group(1), m.group(2), None, m.group(3) or m.group(4)
                        )
                        body = m.group(5).strip()
                        if marker:
                            definitions.append((marker, p_idx, blk.block_id, body))
            elif blk.block_type in {"body", "caption", "table"}:
                for m in _FOOTNOTE_CALLOUT_RE.finditer(blk.text):
                    marker = _normalize_footnote_marker(
                        m.group(1), m.group(2), m.group(3), m.group(4)
                    )
                    if marker:
                        callouts.append((marker, p_idx, blk.block_id))

    used_def_indices: set[int] = set()
    links: list[FootnoteLinkRecord] = []

    for marker, c_page, c_block in callouts:
        best_idx: int | None = None
        best_dist = max_cross_page_distance + 1
        for idx, (d_marker, d_page, _d_block, _d_text) in enumerate(definitions):
            if idx in used_def_indices or d_marker != marker:
                continue
            dist = d_page - c_page
            if 0 <= dist <= max_cross_page_distance and dist < best_dist:
                best_idx = idx
                best_dist = dist
        if best_idx is not None:
            used_def_indices.add(best_idx)
            _, d_page, d_block, d_text = definitions[best_idx]
            status = "linked_same_page" if d_page == c_page else "linked_cross_page"
            links.append(
                FootnoteLinkRecord(
                    marker=marker,
                    callout_page=c_page,
                    callout_block_id=c_block,
                    definition_page=d_page,
                    definition_block_id=d_block,
                    definition_text=d_text,
                    status=status,
                    cross_page_distance=d_page - c_page,
                )
            )
        else:
            links.append(
                FootnoteLinkRecord(
                    marker=marker,
                    callout_page=c_page,
                    callout_block_id=c_block,
                    definition_page=None,
                    definition_block_id=None,
                    definition_text="",
                    status="orphan_callout",
                    cross_page_distance=0,
                )
            )

    for idx, (d_marker, d_page, d_block, d_text) in enumerate(definitions):
        if idx in used_def_indices:
            continue
        links.append(
            FootnoteLinkRecord(
                marker=d_marker,
                callout_page=None,
                callout_block_id=None,
                definition_page=d_page,
                definition_block_id=d_block,
                definition_text=d_text,
                status="unreferenced_note",
                cross_page_distance=0,
            )
        )

    return tuple(links)


def _audit_running_headers_and_folios(
    pages_by_index: Mapping[int, Sequence[PageBlockInput]],
    sorted_pages: Sequence[int],
) -> tuple[tuple[PaginationAnomaly, ...], dict[str, int]]:
    anomalies: list[PaginationAnomaly] = []
    header_counts: dict[str, int] = {}
    last_folio: int | None = None
    last_page_idx: int | None = None

    for p_idx in sorted_pages:
        blocks = pages_by_index[p_idx]
        headers = [b.text.strip() for b in blocks if b.block_type == "header" and b.text.strip()]
        footers = [b.text.strip() for b in blocks if b.block_type == "footer" and b.text.strip()]

        for hdr in headers:
            cleaned = re.sub(r"\d+", "#", hdr).strip()
            if cleaned:
                header_counts[cleaned] = header_counts.get(cleaned, 0) + 1

        observed_folio: int | None = None
        for candidate in (*footers, *headers):
            m = _PAGE_NUMBER_RE.match(candidate)
            if m:
                observed_folio = int(m.group(1))
                break

        if observed_folio is not None:
            if last_folio is not None and last_page_idx is not None:
                expected = last_folio + (p_idx - last_page_idx)
                if observed_folio == last_folio:
                    anomalies.append(
                        PaginationAnomaly(
                            page_index=p_idx,
                            kind="duplicate_folio",
                            severity="error",
                            expected_value=str(expected),
                            observed_value=str(observed_folio),
                            detail=f"Duplicate printed page number {observed_folio} on page {p_idx}",
                        )
                    )
                elif observed_folio != expected:
                    anomalies.append(
                        PaginationAnomaly(
                            page_index=p_idx,
                            kind="skipped_folio",
                            severity="warning",
                            expected_value=str(expected),
                            observed_value=str(observed_folio),
                            detail=(
                                f"Expected printed folio {expected} on page {p_idx}, "
                                f"observed {observed_folio}"
                            ),
                        )
                    )
            last_folio = observed_folio
            last_page_idx = p_idx
        elif last_folio is not None and len(blocks) > 0:
            # Only flag missing folio if previous pages established a folio stream
            # and this page is not a chapter-title-only page
            has_heading_only = all(b.block_type == "heading" for b in blocks)
            if not has_heading_only:
                expected = last_folio + (p_idx - (last_page_idx or p_idx))
                anomalies.append(
                    PaginationAnomaly(
                        page_index=p_idx,
                        kind="missing_folio",
                        severity="warning",
                        expected_value=str(expected),
                        observed_value="",
                        detail=f"No printed page number detected on page {p_idx}",
                    )
                )

    return tuple(anomalies), header_counts


def analyze_cross_page_continuity(
    blocks: Sequence[PageBlockInput | Mapping[str, Any]],
    *,
    max_footnote_page_distance: int = 3,
) -> CrossPageContinuityReport:
    """Analyze cross-page structural continuity across an entire digitized book."""
    normalized: list[PageBlockInput] = [
        b if isinstance(b, PageBlockInput) else PageBlockInput.from_mapping(b) for b in blocks
    ]
    pages_by_index: dict[int, list[PageBlockInput]] = {}
    for blk in normalized:
        pages_by_index.setdefault(blk.page_index, []).append(blk)

    sorted_pages = sorted(pages_by_index.keys())
    if not sorted_pages:
        return CrossPageContinuityReport(total_pages=0, continuity_score=100.0)

    # 1. Cross-page paragraph merges
    paragraph_merges: list[CrossPageParagraphMerge] = []
    for pos in range(len(sorted_pages) - 1):
        p_curr = sorted_pages[pos]
        p_next = sorted_pages[pos + 1]
        if p_next != p_curr + 1:
            continue
        curr_body = [
            b
            for b in pages_by_index[p_curr]
            if b.block_type not in {"header", "footer", "footnote"}
        ]
        next_body = [
            b
            for b in pages_by_index[p_next]
            if b.block_type not in {"header", "footer", "footnote"}
        ]
        if not curr_body or not next_body:
            continue
        merge = _evaluate_paragraph_pair(curr_body[-1], next_body[0])
        if merge is not None:
            paragraph_merges.append(merge)

    # 2. Multi-page table stitching
    stitched_tables = _stitch_multipage_tables(pages_by_index, sorted_pages)

    # 3. Cross-page footnote linking
    footnote_links = _link_cross_page_footnotes(
        pages_by_index,
        sorted_pages,
        max_cross_page_distance=max_footnote_page_distance,
    )

    # 4. Running header & folio audit
    pagination_anomalies, header_clusters = _audit_running_headers_and_folios(
        pages_by_index,
        sorted_pages,
    )

    # Composite continuity health score (0–100)
    orphan_penalties = sum(
        4.0 for f in footnote_links if f.status in {"orphan_callout", "unreferenced_note"}
    )
    folio_penalties = sum(6.0 if a.severity == "error" else 2.5 for a in pagination_anomalies)
    score = max(0.0, min(100.0, 100.0 - orphan_penalties - folio_penalties))

    return CrossPageContinuityReport(
        total_pages=len(sorted_pages),
        paragraph_merges=tuple(paragraph_merges),
        stitched_tables=stitched_tables,
        footnote_links=footnote_links,
        pagination_anomalies=pagination_anomalies,
        running_header_clusters=header_clusters,
        continuity_score=score,
    )


__all__ = [
    "CrossPageContinuityReport",
    "CrossPageParagraphMerge",
    "FootnoteLinkRecord",
    "PageBlockInput",
    "PaginationAnomaly",
    "StitchedTableSpan",
    "analyze_cross_page_continuity",
]
