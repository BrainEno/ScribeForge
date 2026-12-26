"""Book-agnostic reading-experience preflight audit for EPUB, MOBI, and DOCX exports.

Zero-loss integrity checks prove that no character was dropped, but a book can
be character-complete and still unpleasant to read (for example, degraded to
one XHTML file per scanned PDF page, leaving oversized chapter files, or
leaving footnotes unlinked). This module computes deterministic, actionable
reading-experience metrics directly from :class:`VerifiedBook` and
:class:`BookFlow` so CLI, desktop UI, and CI tests can catch regressions on
any book.
"""

from __future__ import annotations

from dataclasses import dataclass

from scribeforge.adapters.epub_footnotes import build_document_footnote_plan
from scribeforge.domain.content import VerifiedBook
from scribeforge.domain.flow import AUTO_LAYOUT, CHAPTER_LAYOUT, BookFlow, build_flow
from scribeforge.domain.paragraphs import LineRole, ends_sentence, is_scene_break

_OVERSIZED_DOCUMENT_CHARS = 120_000


@dataclass(frozen=True, slots=True)
class ReadingExperienceReport:
    """Deterministic reading-experience quality snapshot for an exported book."""

    layout: str
    is_reflowable: bool
    page_count: int
    chapter_count: int
    document_count: int
    cross_page_merged_paragraphs: int
    unmerged_open_page_boundaries: int
    verse_blocks: int
    blockquote_blocks: int
    scene_break_blocks: int
    table_blocks: int
    footnote_blocks: int
    footnote_linked_refs: int
    footnote_unlinked: int
    max_document_chars: int
    warnings: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        return {
            "layout": self.layout,
            "is_reflowable": self.is_reflowable,
            "page_count": self.page_count,
            "chapter_count": self.chapter_count,
            "document_count": self.document_count,
            "cross_page_merged_paragraphs": self.cross_page_merged_paragraphs,
            "unmerged_open_page_boundaries": self.unmerged_open_page_boundaries,
            "verse_blocks": self.verse_blocks,
            "blockquote_blocks": self.blockquote_blocks,
            "scene_break_blocks": self.scene_break_blocks,
            "table_blocks": self.table_blocks,
            "footnote_blocks": self.footnote_blocks,
            "footnote_linked_refs": self.footnote_linked_refs,
            "footnote_unlinked": self.footnote_unlinked,
            "max_document_chars": self.max_document_chars,
            "warnings": list(self.warnings),
        }


def audit_reading_experience(
    book: VerifiedBook,
    *,
    flow: BookFlow | None = None,
    layout: str = AUTO_LAYOUT,
) -> ReadingExperienceReport:
    """Audit a verified book's reflowable reading quality across any genre."""

    resolved_flow = flow if flow is not None else build_flow(book, layout=layout)
    is_reflowable = resolved_flow.layout == CHAPTER_LAYOUT

    cross_page_merged = 0
    unmerged_open = 0
    verse_blocks = 0
    blockquote_blocks = 0
    scene_break_blocks = 0
    table_blocks = 0
    footnote_blocks = 0
    footnote_linked_refs = 0
    footnote_unlinked = 0
    max_document_chars = 0

    for doc in resolved_flow.documents:
        doc_chars = sum(len(p.text) for p in doc.paragraphs)
        max_document_chars = max(max_document_chars, doc_chars)

        plan = build_document_footnote_plan(doc)
        footnote_linked_refs += sum(len(fn.ref_ids) for fn in plan.linked_footnotes)
        doc_footnotes = sum(1 for p in doc.paragraphs if p.role is LineRole.FOOTNOTE)
        footnote_blocks += doc_footnotes
        footnote_unlinked += max(0, doc_footnotes - len(plan.linked_footnotes))

        prev_body_end_page: int | None = None
        prev_body_open = False
        for p in doc.paragraphs:
            if p.end_page > p.start_page:
                cross_page_merged += 1
            if p.role is LineRole.VERSE:
                verse_blocks += 1
            elif p.role is LineRole.BLOCKQUOTE:
                blockquote_blocks += 1
            elif p.role is LineRole.TABLE:
                table_blocks += 1
            elif p.role is LineRole.BODY and is_scene_break(p.text):
                scene_break_blocks += 1

            if p.role is LineRole.BODY:
                if (
                    prev_body_end_page is not None
                    and p.start_page == prev_body_end_page + 1
                    and prev_body_open
                    and not is_scene_break(p.text)
                ):
                    unmerged_open += 1
                prev_body_end_page = p.end_page
                prev_body_open = (
                    bool(p.text.strip())
                    and not ends_sentence(p.text)
                    and not is_scene_break(p.text)
                )

    warnings: list[str] = []
    if not is_reflowable and len(book.pages) > 1:
        warnings.append(
            "Book exported in per-page facsimile layout; pass layout='chapter' or run structure detection for continuous reflowable pagination."
        )
    if max_document_chars > _OVERSIZED_DOCUMENT_CHARS:
        warnings.append(
            f"Largest chapter/section has {max_document_chars} characters; consider adding chapter breaks for snappier mobile e-reader performance."
        )
    if footnote_unlinked > 0:
        warnings.append(
            f"{footnote_unlinked} footnote(s) had no unambiguous inline marker and remained inline to preserve zero text loss."
        )

    return ReadingExperienceReport(
        layout=resolved_flow.layout,
        is_reflowable=is_reflowable,
        page_count=len(book.pages),
        chapter_count=len(book.chapters),
        document_count=len(resolved_flow.documents),
        cross_page_merged_paragraphs=cross_page_merged,
        unmerged_open_page_boundaries=unmerged_open,
        verse_blocks=verse_blocks,
        blockquote_blocks=blockquote_blocks,
        scene_break_blocks=scene_break_blocks,
        table_blocks=table_blocks,
        footnote_blocks=footnote_blocks,
        footnote_linked_refs=footnote_linked_refs,
        footnote_unlinked=footnote_unlinked,
        max_document_chars=max_document_chars,
        warnings=tuple(warnings),
    )
