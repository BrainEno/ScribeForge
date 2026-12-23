"""Commercial proper-noun glossary, OCR spelling-drift detector, and back-of-book index builder.

Extracts recurring named entities, book titles (`《...》`), and capitalized terms across
all pages of a digitized book, flags likely OCR spelling drift variants via bounded
Levenshtein distance, and compiles a publication-ready back-of-book index with
compressed page ranges (e.g. `12–15, 28, 41–43`).
"""

from __future__ import annotations

import html
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field


@dataclass(frozen=True)
class IndexEntry:
    """Single canonical term in a back-of-book index."""

    term: str
    category: str  # "book_title" | "proper_noun" | "custom_term"
    pages: tuple[int, ...]
    occurrence_count: int
    formatted_page_ranges: str


@dataclass(frozen=True)
class SpellingDriftCandidate:
    """Suspected OCR spelling drift between a high-frequency canonical term and a rare variant."""

    canonical_term: str
    canonical_count: int
    variant_term: str
    variant_count: int
    variant_pages: tuple[int, ...]
    edit_distance: int


@dataclass(frozen=True)
class BookGlossaryAndIndex:
    """Complete book glossary, spelling-drift audit, and formatted back-of-book index."""

    entries: tuple[IndexEntry, ...]
    drift_candidates: tuple[SpellingDriftCandidate, ...]
    total_unique_terms: int
    diagnostics: tuple[str, ...] = field(default_factory=tuple)

    def to_markdown_index(self) -> str:
        """Render a clean Markdown back-of-book index."""
        lines = ["# Index", ""]
        for entry in self.entries:
            lines.append(f"- **{entry.term}** — {entry.formatted_page_ranges}")
        return "\n".join(lines)

    def to_html_index(self) -> str:
        """Render a semantic HTML5 `<section epub:type="index">` block."""
        parts = ['<section epub:type="index" class="sf-index">', "  <h2>Index</h2>", "  <ul>"]
        for entry in self.entries:
            term_esc = html.escape(entry.term)
            rng_esc = html.escape(entry.formatted_page_ranges)
            parts.append(f'    <li><span class="sf-index-term">{term_esc}</span>, {rng_esc}</li>')
        parts.extend(["  </ul>", "</section>"])
        return "\n".join(parts)


_BOOK_TITLE_RE = re.compile(r"《([\u4e00-\u9fffA-Za-z0-9·・\s]{2,28})》")
_LATIN_PROPER_RE = re.compile(r"\b([A-Z][a-z]{3,20}(?:\s+[A-Z][a-z]{3,20})?)\b")
_STOP_PROPER_WORDS: frozenset[str] = frozenset(
    {
        "The",
        "This",
        "That",
        "These",
        "Those",
        "When",
        "Where",
        "While",
        "After",
        "Before",
        "Chapter",
        "Section",
        "Part",
        "Book",
        "Page",
        "Table",
        "Figure",
        "However",
        "Therefore",
        "Meanwhile",
    }
)


def compress_page_ranges(pages: Sequence[int]) -> str:
    """Compress sorted page numbers into publishing range notation (e.g. '1–3, 7, 10–12')."""
    unique = sorted(set(pages))
    if not unique:
        return ""
    ranges: list[str] = []
    start = prev = unique[0]
    for p in unique[1:]:
        if p == prev + 1:
            prev = p
        else:
            ranges.append(f"{start}" if start == prev else f"{start}–{prev}")
            start = prev = p
    ranges.append(f"{start}" if start == prev else f"{start}–{prev}")
    return ", ".join(ranges)


def bounded_levenshtein(a: str, b: str, max_dist: int = 2) -> int:
    """Compute Levenshtein distance capped at `max_dist + 1` for fast drift detection."""
    if abs(len(a) - len(b)) > max_dist:
        return max_dist + 1
    if a == b:
        return 0
    prev_row = list(range(len(b) + 1))
    for i, ch_a in enumerate(a, start=1):
        curr_row = [i]
        row_min = i
        for j, ch_b in enumerate(b, start=1):
            cost = 0 if ch_a == ch_b else 1
            val = min(prev_row[j] + 1, curr_row[j - 1] + 1, prev_row[j - 1] + cost)
            curr_row.append(val)
            row_min = min(row_min, val)
        if row_min > max_dist:
            return max_dist + 1
        prev_row = curr_row
    return prev_row[-1]


def build_book_glossary_and_index(
    pages: Mapping[int, Sequence[str]],
    *,
    custom_terms: Sequence[str] = (),
    min_occurrences_for_index: int = 1,
) -> BookGlossaryAndIndex:
    """Extract book titles, proper nouns, and custom terms; detect OCR drift; build index."""
    term_pages: dict[tuple[str, str], set[int]] = {}
    term_counts: dict[tuple[str, str], int] = {}

    def _record(term: str, cat: str, page_num: int) -> None:
        key = (term, cat)
        term_pages.setdefault(key, set()).add(page_num)
        term_counts[key] = term_counts.get(key, 0) + 1

    compiled_custom = [
        (t.strip(), re.compile(re.escape(t.strip()))) for t in custom_terms if t.strip()
    ]

    for page_num in sorted(pages):
        for line in pages[page_num]:
            if not line.strip():
                continue
            for m in _BOOK_TITLE_RE.finditer(line):
                _record(m.group(1).strip(), "book_title", page_num)
            for m in _LATIN_PROPER_RE.finditer(line):
                tok = m.group(1).strip()
                if tok not in _STOP_PROPER_WORDS:
                    _record(tok, "proper_noun", page_num)
            for raw_term, pat in compiled_custom:
                for _ in pat.finditer(line):
                    _record(raw_term, "custom_term", page_num)

    # Detect OCR spelling drift: high-frequency canonical term (>= 3) vs rare 1-edit variant
    by_category: dict[str, list[tuple[str, int, set[int]]]] = {}
    for (term, cat), cnt in term_counts.items():
        by_category.setdefault(cat, []).append((term, cnt, term_pages[(term, cat)]))

    drift_candidates: list[SpellingDriftCandidate] = []
    for items in by_category.values():
        items.sort(key=lambda x: (-x[1], x[0]))
        canonicals = [it for it in items if it[1] >= 3 and len(it[0]) >= 3]
        rares = [it for it in items if it[1] <= 2 and len(it[0]) >= 3]
        for c_term, c_cnt, _ in canonicals:
            for r_term, r_cnt, r_pages in rares:
                if r_term == c_term or c_cnt < r_cnt * 2:
                    continue
                dist = bounded_levenshtein(c_term, r_term, max_dist=1)
                if dist == 1:
                    drift_candidates.append(
                        SpellingDriftCandidate(
                            canonical_term=c_term,
                            canonical_count=c_cnt,
                            variant_term=r_term,
                            variant_count=r_cnt,
                            variant_pages=tuple(sorted(r_pages)),
                            edit_distance=dist,
                        )
                    )

    entries: list[IndexEntry] = []
    for (term, cat), page_set in sorted(
        term_pages.items(), key=lambda kv: (kv[0][0].lower(), kv[0][1])
    ):
        cnt = term_counts[(term, cat)]
        if cnt < min_occurrences_for_index:
            continue
        sorted_pages = tuple(sorted(page_set))
        entries.append(
            IndexEntry(
                term=term,
                category=cat,
                pages=sorted_pages,
                occurrence_count=cnt,
                formatted_page_ranges=compress_page_ranges(sorted_pages),
            )
        )

    diagnostics: list[str] = []
    if drift_candidates:
        diagnostics.append(f"suspected_ocr_spelling_drift:{len(drift_candidates)}")

    return BookGlossaryAndIndex(
        entries=tuple(entries),
        drift_candidates=tuple(drift_candidates),
        total_unique_terms=len(entries),
        diagnostics=tuple(diagnostics),
    )
