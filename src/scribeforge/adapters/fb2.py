"""Trusted FictionBook 2.0 (.fb2) export: accepted decisions only.

FictionBook 2.0 is a widely supported open XML e-book format (KOReader,
Calibre, PocketBook, Moon+ Reader) with native semantic tags for poetry
(``<poem><stanza><v>``), blockquotes (``<cite>``), emphasis (``<emphasis>``),
section headings, footnotes, and base64-embedded images (``<binary>``).
"""

from __future__ import annotations

import base64
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from scribeforge.adapters.export_common import (
    XML_DECL,
    format_modified,
    render_inline_markup,
    validate_book_text,
    validate_identifier,
    validate_language,
    validate_normalization_policy,
    write_atomic,
)
from scribeforge.domain.content import (
    VerifiedBook,
    VerifiedImage,
    VerifiedInlineFigure,
)
from scribeforge.domain.flow import (
    AUTO_LAYOUT,
    FlowDocument,
    FlowParagraph,
    build_flow,
)
from scribeforge.domain.paragraphs import LineRole

FB2_NS = "http://www.gribuser.ru/xml/fictionbook/2.0"
XLINK_NS = "http://www.w3.org/1999/xlink"


def _author_xml(author: str | None) -> str:
    if not author:
        return "<author><nickname>Unknown</nickname></author>"
    parts = author.strip().split()
    if len(parts) >= 2:
        return (
            f"<author><first-name>{escape(parts[0])}</first-name>"
            f"<last-name>{escape(' '.join(parts[1:]))}</last-name></author>"
        )
    return f"<author><nickname>{escape(author.strip())}</nickname></author>"


def _block_fb2(
    block: FlowParagraph, note_index: list[int], notes_out: list[tuple[str, str]]
) -> str:
    if block.role is LineRole.VERSE:
        verses = "".join(
            f"<v>{render_inline_markup(line, em_tag='emphasis')}</v>"
            for line in block.text.split("\n")
        )
        return f"<poem><stanza>{verses}</stanza></poem>"
    inline = render_inline_markup(block.text, em_tag="emphasis")
    if block.role is LineRole.HEADING:
        return f"<subtitle>{inline}</subtitle>"
    if block.role is LineRole.BLOCKQUOTE:
        return f"<cite><p>{inline}</p></cite>"
    if block.role is LineRole.FOOTNOTE:
        note_index[0] += 1
        note_id = f"note-{note_index[0]}"
        notes_out.append((note_id, inline))
        return f'<p><a l:href="#{note_id}" type="note">[{note_index[0]}]</a></p>'
    if block.role is LineRole.MARGINALIA:
        return f"<cite><p>{inline}</p></cite>"
    return f"<p>{inline}</p>"


def _section_fb2(
    document: FlowDocument,
    note_index: list[int],
    notes_out: list[tuple[str, str]],
) -> str:
    images_by_page: dict[int, list[VerifiedImage]] = {}
    for image in document.images:
        images_by_page.setdefault(image.page_index, []).append(image)

    page_indexes = [page_index for page_index, _ in document.page_labels]
    paragraph_page = [paragraph.start_page for paragraph in document.paragraphs]
    inline_slots: dict[int, list[tuple[int, VerifiedInlineFigure]]] = {
        page_index: [] for page_index in page_indexes
    }
    for anchor, figure in document.inline_figures:
        paragraph_count = sum(1 for page in paragraph_page if page == figure.page_index)
        before = sum(
            1
            for index, page in enumerate(paragraph_page)
            if index < anchor and page == figure.page_index
        )
        inline_slots[figure.page_index].append((min(before, paragraph_count), figure))
    for slots in inline_slots.values():
        slots.sort(key=lambda item: (item[0], item[1].reading_position, item[1].confirmation_id))

    parts: list[str] = [f"<title><p>{escape(document.title)}</p></title>"]
    for page_index, _label in document.page_labels:
        for image in images_by_page.get(page_index, ()):
            parts.append(f'<image l:href="#{escape(image.file_name)}" alt={quoteattr(image.alt)}/>')
            if image.caption:
                parts.append(f"<p>{escape(image.caption)}</p>")
        page_paragraphs = [
            paragraph for paragraph in document.paragraphs if paragraph.start_page == page_index
        ]
        slots = inline_slots[page_index]
        slot_index = 0
        while slot_index < len(slots) and slots[slot_index][0] == 0:
            fig = slots[slot_index][1]
            parts.append(f'<image l:href="#{escape(fig.file_name)}" alt={quoteattr(fig.alt)}/>')
            if fig.caption:
                parts.append(f"<p>{escape(fig.caption)}</p>")
            slot_index += 1
        for offset, paragraph in enumerate(page_paragraphs, start=1):
            parts.append(_block_fb2(paragraph, note_index, notes_out))
            while slot_index < len(slots) and slots[slot_index][0] == offset:
                fig = slots[slot_index][1]
                parts.append(f'<image l:href="#{escape(fig.file_name)}" alt={quoteattr(fig.alt)}/>')
                if fig.caption:
                    parts.append(f"<p>{escape(fig.caption)}</p>")
                slot_index += 1
        while slot_index < len(slots):
            fig = slots[slot_index][1]
            parts.append(f'<image l:href="#{escape(fig.file_name)}" alt={quoteattr(fig.alt)}/>')
            if fig.caption:
                parts.append(f"<p>{escape(fig.caption)}</p>")
            slot_index += 1
    return f'<section id="{escape(document.item_id)}">{"".join(parts)}</section>'


def build_fb2(
    book: VerifiedBook,
    *,
    identifier: str,
    language: str,
    modified: datetime,
    author: str | None = None,
    layout: str = AUTO_LAYOUT,
    normalization: str = "preserve",
) -> bytes:
    """Render a verified book as a deterministic FictionBook 2.0 XML document."""

    if not book.pages:
        raise ValueError("cannot export a book with no pages")
    validate_identifier(identifier)
    validate_language(language)
    normalization = validate_normalization_policy(normalization)
    validate_book_text(book, author=author)
    modified_str = format_modified(modified)

    flow = build_flow(book, layout=layout)
    note_index = [0]
    notes: list[tuple[str, str]] = []
    sections = [_section_fb2(document, note_index, notes) for document in flow.documents]

    cover_xml = ""
    if book.cover_image is not None:
        cover_xml = (
            f'<coverpage><image l:href="#{escape(book.cover_image.file_name)}"/></coverpage>'
        )

    notes_body = ""
    if notes:
        note_sections = "".join(
            f'<section id="{note_id}"><title><p>{idx}</p></title><p>{note_html}</p></section>'
            for idx, (note_id, note_html) in enumerate(notes, start=1)
        )
        notes_body = f'<body name="notes">{note_sections}</body>'

    binaries: list[str] = []
    seen_files: set[str] = set()
    all_images: list[VerifiedImage | VerifiedInlineFigure] = [
        *book.images,
        *book.inline_figures,
    ]
    for img in all_images:
        if img.file_name in seen_files:
            continue
        seen_files.add(img.file_name)
        encoded = base64.b64encode(img.data).decode("ascii")
        binaries.append(
            f'<binary id="{escape(img.file_name)}" content-type="{escape(img.media_type)}">'
            f"{encoded}</binary>"
        )

    xml = (
        f"{XML_DECL}\n"
        f'<FictionBook xmlns="{FB2_NS}" xmlns:l="{XLINK_NS}">'
        "<description>"
        "<title-info>"
        "<genre>nonfiction</genre>"
        f"{_author_xml(author)}"
        f"<book-title>{escape(book.title)}</book-title>"
        f"{cover_xml}"
        f"<lang>{escape(language.split('-', 1)[0])}</lang>"
        "</title-info>"
        "<document-info>"
        f"{_author_xml(author)}"
        "<program-used>ScribeForge</program-used>"
        f'<date value="{modified_str[:10]}">{modified_str}</date>'
        f"<src-ocr>normalization:{escape(normalization)}</src-ocr>"
        f"<id>{escape(identifier)}</id>"
        "<version>1.0</version>"
        "</document-info>"
        "</description>"
        f"<body>{''.join(sections)}</body>"
        f"{notes_body}"
        f"{''.join(binaries)}"
        "</FictionBook>\n"
    )
    data = xml.encode("utf-8")

    from scribeforge.adapters.export_check import check_fb2

    check_fb2(data, book, layout=layout)
    return data


def write_fb2(
    book: VerifiedBook,
    path: Path,
    *,
    identifier: str,
    language: str,
    modified: datetime,
    author: str | None = None,
    layout: str = AUTO_LAYOUT,
    normalization: str = "preserve",
) -> Path:
    """Write a FictionBook 2.0 file atomically."""

    return write_atomic(
        path,
        build_fb2(
            book,
            identifier=identifier,
            language=language,
            modified=modified,
            author=author,
            layout=layout,
            normalization=normalization,
        ),
    )
