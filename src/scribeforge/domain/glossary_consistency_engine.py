"""Full-book glossary and terminology consistency engine backed by SQLite.

Designed for 300–600 page digitized books where OCR introduces subtle recurring
inconsistencies in proper nouns, historical titles, CJK variants, and technical
terms. Integrates directly with ``CommercialEditorialStore`` so every scan,
batch replacement, and rollback is durable and auditable.
"""

from __future__ import annotations

import csv
import io
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scribeforge.storage.commercial_store import (
    CommercialEditorialStore,
    GlossaryOccurrenceRecord,
    GlossaryTermRecord,
)

# High-frequency CJK OCR homoglyph / shape-confusion families in aged prints
CJK_OCR_CONFUSION_GROUPS: tuple[str, ...] = (
    "己已巳",
    "戊戌戍戎",
    "末未",
    "辩辨瓣辫",
    "候侯",
    "茶荼",
    "日曰",
    "大太犬",
    "土士",
    "王玉主",
    "干千于",
    "人入八",
    "免兔",
    "拆折",
    "赢羸嬴",
    "复復複",
    "历歷曆",
    "台臺檯颱",
    "后後",
    "发發髮",
)

_CONFUSION_LOOKUP: dict[str, str] = {}
for _group in CJK_OCR_CONFUSION_GROUPS:
    for _ch in _group:
        _CONFUSION_LOOKUP[_ch] = _group


@dataclass(frozen=True, slots=True)
class BookTextBlock:
    """One text block on a page to scan or rewrite for glossary consistency."""

    page_index: int
    block_id: str
    text: str

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any], default_page: int = 0) -> BookTextBlock:
        return cls(
            page_index=int(data.get("page_index", default_page)),
            block_id=str(data.get("block_id", f"p{default_page}-b0")),
            text=str(data.get("text", "")),
        )


@dataclass(frozen=True, slots=True)
class DetectedGlossaryHit:
    """Single detected alias/variant occurrence prior to persistence."""

    term_id: int
    canonical_term: str
    page_index: int
    block_id: str
    matched_text: str
    suggested_text: str
    start_offset: int
    end_offset: int
    context_snippet: str
    match_reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "term_id": self.term_id,
            "canonical_term": self.canonical_term,
            "page_index": self.page_index,
            "block_id": self.block_id,
            "matched_text": self.matched_text,
            "suggested_text": self.suggested_text,
            "start_offset": self.start_offset,
            "end_offset": self.end_offset,
            "context_snippet": self.context_snippet,
            "match_reason": self.match_reason,
        }


@dataclass(frozen=True, slots=True)
class GlossaryScanSummary:
    """Aggregated result of scanning a book against its SQLite glossary."""

    project_id: int
    terms_checked: int
    blocks_scanned: int
    hits_found: int
    persisted_occurrences: tuple[GlossaryOccurrenceRecord, ...]
    hits_by_term: dict[str, int]
    pages_affected: tuple[int, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "terms_checked": self.terms_checked,
            "blocks_scanned": self.blocks_scanned,
            "hits_found": self.hits_found,
            "pages_affected": list(self.pages_affected),
            "hits_by_term": dict(self.hits_by_term),
            "occurrences": [occ.to_dict() for occ in self.persisted_occurrences],
        }


@dataclass(frozen=True, slots=True)
class BatchApplyResult:
    """Outcome of applying a batch of glossary replacements."""

    project_id: int
    batch_token: str
    applied_occurrence_count: int
    modified_block_count: int
    updated_blocks: tuple[BookTextBlock, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "batch_token": self.batch_token,
            "applied_occurrence_count": self.applied_occurrence_count,
            "modified_block_count": self.modified_block_count,
            "updated_blocks": [
                {
                    "page_index": b.page_index,
                    "block_id": b.block_id,
                    "text": b.text,
                }
                for b in self.updated_blocks
            ],
        }


def _extract_context(text: str, start: int, end: int, radius: int = 24) -> str:
    lo = max(0, start - radius)
    hi = min(len(text), end + radius)
    prefix = "…" if lo > 0 else ""
    suffix = "…" if hi < len(text) else ""
    snippet = text[lo:hi].replace("\n", " ").strip()
    return f"{prefix}{snippet}{suffix}"


def _build_cjk_variant_pattern(canonical: str) -> re.Pattern[str] | None:
    """Build a regex matching single-character OCR homoglyph confusions of canonical."""
    if len(canonical) < 2:
        return None
    parts: list[str] = []
    has_confusion = False
    for ch in canonical:
        group = _CONFUSION_LOOKUP.get(ch)
        if group is not None:
            has_confusion = True
            parts.append(f"[{re.escape(group)}]")
        else:
            parts.append(re.escape(ch))
    if not has_confusion:
        return None
    return re.compile("".join(parts))


def _scan_block_for_term(
    block: BookTextBlock,
    term: GlossaryTermRecord,
) -> list[DetectedGlossaryHit]:
    hits: list[DetectedGlossaryHit] = []
    flags = 0 if term.case_sensitive else re.IGNORECASE
    seen_spans: set[tuple[int, int]] = set()

    # 1. Explicit alias rules
    for alias in term.aliases:
        if not alias:
            continue
        if term.match_mode == "regex":
            try:
                pattern = re.compile(alias, flags)
            except re.error:
                continue
            reason = "regex_alias"
        else:
            pattern = re.compile(re.escape(alias), flags)
            reason = "exact_alias"

        for match in pattern.finditer(block.text):
            span = (match.start(), match.end())
            matched = match.group(0)
            if not matched or matched == term.canonical_term or span in seen_spans:
                continue
            seen_spans.add(span)
            hits.append(
                DetectedGlossaryHit(
                    term_id=term.term_id,
                    canonical_term=term.canonical_term,
                    page_index=block.page_index,
                    block_id=block.block_id,
                    matched_text=matched,
                    suggested_text=term.canonical_term,
                    start_offset=match.start(),
                    end_offset=match.end(),
                    context_snippet=_extract_context(block.text, match.start(), match.end()),
                    match_reason=reason,
                )
            )

    # 2. CJK homoglyph/shape-variant matching when match_mode == "cjk_variant"
    if term.match_mode == "cjk_variant":
        cjk_pat = _build_cjk_variant_pattern(term.canonical_term)
        if cjk_pat is not None:
            for match in cjk_pat.finditer(block.text):
                span = (match.start(), match.end())
                matched = match.group(0)
                if matched == term.canonical_term or span in seen_spans:
                    continue
                # Ensure at most 1-2 character edit distance to avoid false positives
                diffs = sum(1 for a, b in zip(matched, term.canonical_term, strict=False) if a != b)
                if 1 <= diffs <= max(1, len(term.canonical_term) // 2):
                    seen_spans.add(span)
                    hits.append(
                        DetectedGlossaryHit(
                            term_id=term.term_id,
                            canonical_term=term.canonical_term,
                            page_index=block.page_index,
                            block_id=block.block_id,
                            matched_text=matched,
                            suggested_text=term.canonical_term,
                            start_offset=match.start(),
                            end_offset=match.end(),
                            context_snippet=_extract_context(
                                block.text, match.start(), match.end()
                            ),
                            match_reason="cjk_homoglyph_variant",
                        )
                    )

    return hits


def scan_book_glossary_consistency(
    store: CommercialEditorialStore,
    project_id: int,
    blocks: Sequence[BookTextBlock | Mapping[str, Any]],
    *,
    persist: bool = True,
) -> GlossaryScanSummary:
    """Scan all blocks in a book against project glossary rules and optionally persist hits."""
    store.initialize()
    terms = store.list_glossary_terms(project_id)
    normalized_blocks = [
        b if isinstance(b, BookTextBlock) else BookTextBlock.from_mapping(b) for b in blocks
    ]

    all_hits: list[DetectedGlossaryHit] = []
    hits_by_term: dict[str, int] = {}
    affected_pages: set[int] = set()

    for blk in normalized_blocks:
        if not blk.text.strip():
            continue
        for term in terms:
            found = _scan_block_for_term(blk, term)
            for hit in found:
                all_hits.append(hit)
                hits_by_term[term.canonical_term] = hits_by_term.get(term.canonical_term, 0) + 1
                affected_pages.add(hit.page_index)

    persisted: tuple[GlossaryOccurrenceRecord, ...] = ()
    if persist:
        persisted = tuple(
            store.replace_pending_occurrences(
                project_id,
                [
                    {
                        "term_id": h.term_id,
                        "page_index": h.page_index,
                        "block_id": h.block_id,
                        "matched_text": h.matched_text,
                        "suggested_text": h.suggested_text,
                        "context_snippet": h.context_snippet,
                    }
                    for h in all_hits
                ],
            )
        )

    return GlossaryScanSummary(
        project_id=project_id,
        terms_checked=len(terms),
        blocks_scanned=len(normalized_blocks),
        hits_found=len(all_hits),
        persisted_occurrences=persisted,
        hits_by_term=hits_by_term,
        pages_affected=tuple(sorted(affected_pages)),
    )


def apply_glossary_fixes_to_blocks(
    store: CommercialEditorialStore,
    project_id: int,
    blocks: Sequence[BookTextBlock | Mapping[str, Any]],
    *,
    occurrence_ids: Sequence[int] | None = None,
) -> BatchApplyResult:
    """Apply pending glossary occurrences to text blocks and record a rollback batch token."""
    store.initialize()
    pending = store.list_glossary_occurrences(project_id, status="pending", limit=5000)
    if occurrence_ids is not None:
        allowed = {int(i) for i in occurrence_ids}
        selected = [occ for occ in pending if occ.occurrence_id in allowed]
    else:
        selected = pending

    occ_by_key: dict[tuple[int, str], list[GlossaryOccurrenceRecord]] = {}
    for occ in selected:
        occ_by_key.setdefault((occ.page_index, occ.block_id), []).append(occ)

    normalized_blocks = [
        b if isinstance(b, BookTextBlock) else BookTextBlock.from_mapping(b) for b in blocks
    ]
    updated_blocks: list[BookTextBlock] = []
    modified_count = 0
    applied_ids: list[int] = []

    for blk in normalized_blocks:
        key = (blk.page_index, blk.block_id)
        block_occs = occ_by_key.get(key)
        if not block_occs:
            updated_blocks.append(blk)
            continue
        new_text = blk.text
        # Apply longer matches first to avoid partial substring clobbering
        ordered_occs = sorted(
            block_occs,
            key=lambda o: len(o.matched_text),
            reverse=True,
        )
        changed = False
        for occ in ordered_occs:
            if occ.matched_text and occ.matched_text in new_text:
                new_text = new_text.replace(occ.matched_text, occ.suggested_text)
                applied_ids.append(occ.occurrence_id)
                changed = True
        if changed:
            modified_count += 1
        updated_blocks.append(
            BookTextBlock(
                page_index=blk.page_index,
                block_id=blk.block_id,
                text=new_text,
            )
        )

    batch_token, updated_rows = store.apply_occurrence_batch(
        project_id,
        applied_ids,
        target_status="applied",
    )
    return BatchApplyResult(
        project_id=project_id,
        batch_token=batch_token,
        applied_occurrence_count=updated_rows,
        modified_block_count=modified_count,
        updated_blocks=tuple(updated_blocks),
    )


def export_glossary_to_csv(
    store: CommercialEditorialStore,
    project_id: int,
    output_path: Path,
    *,
    include_utf8_bom: bool = True,
) -> int:
    """Export project glossary terms to UTF-8 CSV (with optional BOM for Windows Excel)."""
    store.initialize()
    terms = store.list_glossary_terms(project_id)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(
        ["canonical_term", "aliases", "category", "match_mode", "case_sensitive", "notes"]
    )
    for t in terms:
        writer.writerow(
            [
                t.canonical_term,
                "|".join(t.aliases),
                t.category,
                t.match_mode,
                "true" if t.case_sensitive else "false",
                t.notes,
            ]
        )
    encoding = "utf-8-sig" if include_utf8_bom else "utf-8"
    output_path.write_text(buf.getvalue(), encoding=encoding)
    return len(terms)


def import_glossary_from_file(
    store: CommercialEditorialStore,
    project_id: int,
    input_path: Path,
) -> list[GlossaryTermRecord]:
    """Import glossary terms from UTF-8/UTF-8-BOM CSV or JSON into SQLite."""
    store.initialize()
    raw = input_path.read_text(encoding="utf-8-sig")
    imported: list[GlossaryTermRecord] = []

    if input_path.suffix.lower() == ".json":
        payload = json.loads(raw)
        items = payload.get("terms", payload) if isinstance(payload, dict) else payload
        if not isinstance(items, list):
            raise ValueError("JSON glossary must be a list or an object with a 'terms' list")
        for item in items:
            if not isinstance(item, Mapping):
                continue
            canonical = str(item.get("canonical_term", "")).strip()
            if not canonical:
                continue
            raw_aliases = item.get("aliases", ())
            aliases = (
                [str(a) for a in raw_aliases]
                if isinstance(raw_aliases, list)
                else [a for a in str(raw_aliases).split("|") if a.strip()]
            )
            imported.append(
                store.upsert_glossary_term(
                    project_id,
                    canonical_term=canonical,
                    aliases=aliases,
                    category=str(item.get("category", "general")),
                    match_mode=str(item.get("match_mode", "exact")),
                    case_sensitive=bool(item.get("case_sensitive", True)),
                    notes=str(item.get("notes", "")),
                )
            )
        return imported

    reader = csv.DictReader(io.StringIO(raw))
    for row in reader:
        canonical = str(row.get("canonical_term", "")).strip()
        if not canonical:
            continue
        aliases_raw = str(row.get("aliases", ""))
        aliases = [a.strip() for a in aliases_raw.split("|") if a.strip()]
        case_raw = str(row.get("case_sensitive", "true")).strip().lower()
        imported.append(
            store.upsert_glossary_term(
                project_id,
                canonical_term=canonical,
                aliases=aliases,
                category=str(row.get("category", "general")).strip() or "general",
                match_mode=str(row.get("match_mode", "exact")).strip() or "exact",
                case_sensitive=case_raw not in {"false", "0", "no"},
                notes=str(row.get("notes", "")).strip(),
            )
        )
    return imported


__all__ = [
    "CJK_OCR_CONFUSION_GROUPS",
    "BatchApplyResult",
    "BookTextBlock",
    "DetectedGlossaryHit",
    "GlossaryScanSummary",
    "apply_glossary_fixes_to_blocks",
    "export_glossary_to_csv",
    "import_glossary_from_file",
    "scan_book_glossary_consistency",
]
