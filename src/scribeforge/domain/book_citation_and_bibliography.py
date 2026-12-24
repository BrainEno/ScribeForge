"""Scholarly citation extraction, bibliography parsing, cross-linking & formatting.

Supports academic monographs, translated classics, and research books:
1. Parses raw OCR bibliography lines into structured ``BibliographyEntry`` items
   (Chinese GB/T 7714 ``[M]/[J]/[D]`` and Western author-year patterns).
2. Extracts in-text citations: numeric ``[12]``, Western author-year
   ``(Smith, 1998, p. 42)``, and Chinese parenthetical ``（王力，1980：125）``.
3. Cross-links in-text citations to bibliography entries, flagging orphan
   citations and uncited bibliography items.
4. Formats entries into GB/T 7714-2015, Chicago Notes & Bibliography, MLA 9th,
   and BibTeX (``.bib``).
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum


class EntryKind(str, Enum):
    """Bibliographic source type."""

    BOOK = "book"
    ARTICLE = "article"
    THESIS = "thesis"
    CHAPTER = "chapter"
    ARCHIVE = "archive"
    UNKNOWN = "unknown"


class CitationStyle(str, Enum):
    """Supported scholarly output styles."""

    GBT_7714 = "gbt_7714"
    CHICAGO = "chicago"
    MLA = "mla"
    BIBTEX = "bibtex"


@dataclass(frozen=True, slots=True)
class BibliographyEntry:
    """Structured scholarly bibliography entry."""

    entry_id: str
    index_number: int | None
    authors: tuple[str, ...]
    year: int | None
    title: str
    kind: EntryKind
    publisher: str = ""
    location: str = ""
    container: str = ""
    pages: str = ""
    doi: str = ""
    raw_text: str = ""

    @property
    def primary_author(self) -> str:
        return self.authors[0] if self.authors else "Unknown"

    @property
    def bibtex_key(self) -> str:
        surname = re.sub(
            r"[^A-Za-z0-9\u4e00-\u9fff]+", "", self.primary_author.split(",")[0].split()[-1]
        )
        year_part = str(self.year) if self.year else "nd"
        return f"{surname.lower() or 'ref'}{year_part}_{self.entry_id}"


@dataclass(frozen=True, slots=True)
class InTextCitation:
    """In-text citation detected in body prose."""

    page_number: int
    raw_match: str
    style: str  # "numeric", "western_author_year", "cjk_author_year"
    ref_number: int | None = None
    author: str = ""
    year: int | None = None
    locator: str = ""


@dataclass(frozen=True, slots=True)
class CitationCrossCheckReport:
    """Cross-linking diagnostics between body citations and bibliography."""

    entries: tuple[BibliographyEntry, ...]
    citations: tuple[InTextCitation, ...]
    matched_pairs: tuple[tuple[InTextCitation, str], ...]
    orphan_citations: tuple[InTextCitation, ...]
    uncited_entry_ids: tuple[str, ...]

    @property
    def link_rate(self) -> float:
        if not self.citations:
            return 1.0
        return round(len(self.matched_pairs) / len(self.citations), 4)

    def to_markdown(self) -> str:
        lines = [
            "# 学术引文与参考文献核查报告",
            "",
            f"- 参考文献条目数: {len(self.entries)}",
            f"- 正文引文总数: {len(self.citations)}",
            f"- 成功关联率: {self.link_rate * 100:.1f}%",
            f"- 孤立引文（正文引用但书目缺失）: {len(self.orphan_citations)}",
            f"- 未被引用的书目条目: {len(self.uncited_entry_ids)}",
        ]
        if self.orphan_citations:
            lines.extend(["", "## 孤立引文清单"])
            for cit in self.orphan_citations:
                lines.append(f"- P.{cit.page_number}: `{cit.raw_match}`")
        return "\n".join(lines)


_GBT_RE = re.compile(
    r"^(?:\[(?P<num>\d+)\]\s*)?(?P<authors>[^.。]+?)[.。]\s*"
    r"(?P<title>[^\[.。]+?)\s*\[(?P<code_type>[MJDCNR])\]\s*[.。]\s*"
    r"(?:(?P<loc>[^:：.。]+?)\s*[:：]\s*)?"
    r"(?P<pub>[^,，.。]+?)\s*[,，]\s*(?P<year>(?:18|19|20)\d{2})"
    r"(?:\s*[:：,，]\s*(?P<pages>[0-9\-–—]+))?"
)

_WESTERN_BIB_RE = re.compile(
    r"^(?:\[(?P<num>\d+)\]\s*)?"
    r"(?P<authors>[A-Z][A-Za-z\-'\s,&.]+?)\s*"
    r"\((?P<year>(?:18|19|20)\d{2})\)[.,]?\s*"
    r"(?P<title>[^.]+)\.\s*"
    r"(?:(?P<loc>[A-Za-z\s]+?)\s*:\s*)?"
    r"(?P<pub>[^.]+)?\.?"
)

_DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")

_NUMERIC_CITE_RE = re.compile(r"\[(\d{1,3})(?:\s*[,，]\s*(?:pp?\.\s*)?([0-9\-–]+))?\]")
_WESTERN_CITE_RE = re.compile(
    r"\(([A-Z][A-Za-z\-']+(?:\s+et\s+al\.)?(?:\s*(?:&|and)\s*[A-Z][A-Za-z\-']+)?)"
    r"\s*,\s*((?:18|19|20)\d{2})(?:\s*[,:]\s*(?:pp?\.\s*)?([0-9\-–]+))?\)"
)
_CJK_CITE_RE = re.compile(
    r"[（(]([\u4e00-\u9fff·]{2,12})\s*[，,]\s*((?:18|19|20)\d{2})(?:\s*[：:,，]\s*([0-9\-–]+))?[）)]"
)

_TYPE_CODE_MAP: Mapping[str, EntryKind] = {
    "M": EntryKind.BOOK,
    "J": EntryKind.ARTICLE,
    "D": EntryKind.THESIS,
    "C": EntryKind.CHAPTER,
    "N": EntryKind.ARCHIVE,
    "R": EntryKind.ARCHIVE,
}


def _split_authors(raw: str) -> tuple[str, ...]:
    cleaned = raw.strip().rstrip(".,。，")
    if not cleaned:
        return ()
    parts = re.split(r"\s*(?:、|;|；|\band\b|&)\s*", cleaned)
    return tuple(p.strip() for p in parts if p.strip())


def parse_bibliography_line(line: str, *, fallback_index: int = 1) -> BibliographyEntry | None:
    """Parse a single raw bibliography line into a ``BibliographyEntry``."""
    stripped = line.strip()
    if len(stripped) < 10:
        return None
    doi_match = _DOI_RE.search(stripped)
    doi = doi_match.group(1) if doi_match else ""

    gbt = _GBT_RE.match(stripped)
    if gbt:
        num_str = gbt.group("num")
        idx_num = int(num_str) if num_str else None
        kind = _TYPE_CODE_MAP.get(gbt.group("code_type"), EntryKind.UNKNOWN)
        pub_or_container = (gbt.group("pub") or "").strip()
        return BibliographyEntry(
            entry_id=f"ref_{idx_num or fallback_index}",
            index_number=idx_num,
            authors=_split_authors(gbt.group("authors")),
            year=int(gbt.group("year")),
            title=gbt.group("title").strip().strip("《》"),
            kind=kind,
            publisher="" if kind == EntryKind.ARTICLE else pub_or_container,
            container=pub_or_container if kind == EntryKind.ARTICLE else "",
            location=(gbt.group("loc") or "").strip(),
            pages=(gbt.group("pages") or "").strip(),
            doi=doi,
            raw_text=stripped,
        )

    west = _WESTERN_BIB_RE.match(stripped)
    if west:
        num_str = west.group("num")
        idx_num = int(num_str) if num_str else None
        return BibliographyEntry(
            entry_id=f"ref_{idx_num or fallback_index}",
            index_number=idx_num,
            authors=_split_authors(west.group("authors")),
            year=int(west.group("year")),
            title=west.group("title").strip(),
            kind=EntryKind.BOOK,
            publisher=(west.group("pub") or "").strip(),
            location=(west.group("loc") or "").strip(),
            doi=doi,
            raw_text=stripped,
        )

    return None


def parse_bibliography_block(lines: Sequence[str]) -> tuple[BibliographyEntry, ...]:
    """Parse a sequence of raw bibliography lines into structured entries."""
    entries: list[BibliographyEntry] = []
    for idx, line in enumerate(lines, start=1):
        parsed = parse_bibliography_line(line, fallback_index=idx)
        if parsed is not None:
            entries.append(parsed)
    return tuple(entries)


def extract_in_text_citations(pages: Mapping[int, str]) -> tuple[InTextCitation, ...]:
    """Extract numeric, Western author-year, and CJK author-year citations."""
    citations: list[InTextCitation] = []
    for page_num in sorted(pages):
        text = pages[page_num]
        for m in _NUMERIC_CITE_RE.finditer(text):
            citations.append(
                InTextCitation(
                    page_number=page_num,
                    raw_match=m.group(0),
                    style="numeric",
                    ref_number=int(m.group(1)),
                    locator=(m.group(2) or "").strip(),
                )
            )
        for m in _WESTERN_CITE_RE.finditer(text):
            citations.append(
                InTextCitation(
                    page_number=page_num,
                    raw_match=m.group(0),
                    style="western_author_year",
                    author=m.group(1).strip(),
                    year=int(m.group(2)),
                    locator=(m.group(3) or "").strip(),
                )
            )
        for m in _CJK_CITE_RE.finditer(text):
            citations.append(
                InTextCitation(
                    page_number=page_num,
                    raw_match=m.group(0),
                    style="cjk_author_year",
                    author=m.group(1).strip(),
                    year=int(m.group(2)),
                    locator=(m.group(3) or "").strip(),
                )
            )
    return tuple(citations)


def _author_matches(cite_author: str, entry: BibliographyEntry) -> bool:
    norm_cite = re.sub(r"\s+et\s+al\.$", "", cite_author, flags=re.IGNORECASE).strip().lower()
    if not norm_cite:
        return False
    for author in entry.authors:
        a_low = author.lower()
        surname = a_low.split(",")[0].split()[-1] if a_low else ""
        if norm_cite == a_low or norm_cite == surname or norm_cite in a_low:
            return True
    return False


def cross_check_citations(
    pages: Mapping[int, str],
    bibliography_lines: Sequence[str],
) -> CitationCrossCheckReport:
    """Cross-link in-text citations against parsed bibliography entries."""
    entries = parse_bibliography_block(bibliography_lines)
    citations = extract_in_text_citations(pages)

    by_num: dict[int, BibliographyEntry] = {
        e.index_number: e for e in entries if e.index_number is not None
    }
    matched_pairs: list[tuple[InTextCitation, str]] = []
    orphans: list[InTextCitation] = []
    cited_ids: set[str] = set()

    for cit in citations:
        matched_entry: BibliographyEntry | None = None
        if cit.style == "numeric" and cit.ref_number is not None:
            matched_entry = by_num.get(cit.ref_number)
        else:
            for entry in entries:
                if entry.year == cit.year and _author_matches(cit.author, entry):
                    matched_entry = entry
                    break
        if matched_entry is not None:
            matched_pairs.append((cit, matched_entry.entry_id))
            cited_ids.add(matched_entry.entry_id)
        else:
            orphans.append(cit)

    uncited = tuple(e.entry_id for e in entries if e.entry_id not in cited_ids)
    return CitationCrossCheckReport(
        entries=entries,
        citations=citations,
        matched_pairs=tuple(matched_pairs),
        orphan_citations=tuple(orphans),
        uncited_entry_ids=uncited,
    )


def format_bibliography_entry(entry: BibliographyEntry, style: CitationStyle) -> str:
    """Format a structured bibliography entry into the requested citation style."""
    authors_str = ", ".join(entry.authors) if entry.authors else "Anonymous"
    year_str = str(entry.year) if entry.year else "n.d."

    if style == CitationStyle.GBT_7714:
        code_map = {
            EntryKind.BOOK: "M",
            EntryKind.ARTICLE: "J",
            EntryKind.THESIS: "D",
            EntryKind.CHAPTER: "C",
            EntryKind.ARCHIVE: "R",
            EntryKind.UNKNOWN: "Z",
        }
        code = code_map[entry.kind]
        prefix = f"[{entry.index_number}] " if entry.index_number is not None else ""
        loc = f"{entry.location}: " if entry.location else ""
        pub = entry.container if entry.kind == EntryKind.ARTICLE else entry.publisher
        pages = f": {entry.pages}" if entry.pages else ""
        return f"{prefix}{authors_str}. {entry.title}[{code}]. {loc}{pub}, {year_str}{pages}."

    if style == CitationStyle.CHICAGO:
        loc_pub = (
            f"{entry.location}: {entry.publisher}"
            if entry.location and entry.publisher
            else (entry.publisher or entry.container)
        )
        return f"{authors_str}. *{entry.title}*. {loc_pub}, {year_str}."

    if style == CitationStyle.MLA:
        pub = entry.publisher or entry.container
        return f"{authors_str}. *{entry.title}*. {pub}, {year_str}."

    # BibTeX
    bib_type = "article" if entry.kind == EntryKind.ARTICLE else "book"
    fields = [
        f"  author = {{{' and '.join(entry.authors)}}}",
        f"  title = {{{entry.title}}}",
        f"  year = {{{year_str}}}",
    ]
    if entry.publisher:
        fields.append(f"  publisher = {{{entry.publisher}}}")
    if entry.container:
        fields.append(f"  journal = {{{entry.container}}}")
    if entry.location:
        fields.append(f"  address = {{{entry.location}}}")
    if entry.doi:
        fields.append(f"  doi = {{{entry.doi}}}")
    return f"@{bib_type}{{{entry.bibtex_key},\n" + ",\n".join(fields) + "\n}"


def export_bibliography(entries: Sequence[BibliographyEntry], style: CitationStyle) -> str:
    """Format an entire bibliography list into a single string."""
    sep = "\n\n" if style == CitationStyle.BIBTEX else "\n"
    return sep.join(format_bibliography_entry(e, style) for e in entries)
