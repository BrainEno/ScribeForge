"""Verified HTML5 Reader Edition and Markdown export: accepted decisions only.

Both exporters consume the same verified ``VerifiedBook`` and ``build_flow``
chapter/page tree as the EPUB 3 adapter, ensuring identical semantic ordering,
inline markup, and cryptographic receipt support across all six export formats.
"""

from __future__ import annotations

import base64
import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from scribeforge.adapters.epub import DEFAULT_THEME, resolve_epub_theme
from scribeforge.adapters.epub_footnotes import (
    InlineNoterefTarget,
    build_document_footnote_plan,
    inject_markdown_noterefs,
    inject_noteref_links,
    render_html5_footnotes_section,
    render_table_html,
    render_table_markdown,
)
from scribeforge.adapters.export_common import (
    IMAGES_DIR,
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

_HTML5_READER_SHELL_CSS = """\
:root {
  --sf-shell-bg: #f6f4ef;
  --sf-surface: #ffffff;
  --sf-border: #e2ddd3;
  --sf-muted: #6c665c;
}
html {
  box-sizing: border-box;
  scroll-behavior: smooth;
}
*, *::before, *::after {
  box-sizing: inherit;
}
body.sf-reader {
  margin: 0;
  padding: 0;
  background: var(--sf-shell-bg);
}
.sf-layout {
  display: grid;
  grid-template-columns: minmax(220px, 280px) minmax(0, 1fr);
  min-height: 100vh;
}
.sf-toc {
  position: sticky;
  top: 0;
  height: 100vh;
  overflow-y: auto;
  padding: 1.5rem 1.25rem;
  border-right: 1px solid var(--sf-border);
  background: var(--sf-surface);
  font-family: system-ui, -apple-system, "Segoe UI", sans-serif;
  font-size: 0.9rem;
  line-height: 1.5;
  writing-mode: horizontal-tb;
}
.sf-toc-title {
  margin: 0 0 0.25rem 0;
  font-size: 1.05rem;
  font-weight: 700;
  text-indent: 0;
}
.sf-toc-author {
  margin: 0 0 1rem 0;
  color: var(--sf-muted);
  font-size: 0.85rem;
  text-indent: 0;
}
.sf-toc ol {
  list-style: none;
  margin: 0;
  padding: 0;
}
.sf-toc li {
  margin: 0.3rem 0;
}
.sf-toc li.sf-toc-level-2 {
  padding-left: 0.9rem;
}
.sf-toc li.sf-toc-level-3 {
  padding-left: 1.8rem;
}
.sf-toc a {
  color: inherit;
  text-decoration: none;
}
.sf-toc a:hover {
  text-decoration: underline;
}
.sf-main {
  padding: 2.5rem clamp(1.25rem, 4vw, 3.5rem);
  max-width: 52rem;
  width: 100%;
  margin: 0 auto;
}
.sf-cover {
  margin: 0 auto 2rem auto;
  text-align: center;
}
.sf-cover img {
  max-width: 100%;
  max-height: 65vh;
  height: auto;
  border-radius: 4px;
}
.sf-doc {
  margin-bottom: 3rem;
}
.sf-pagebreak {
  display: inline-block;
  font-family: system-ui, -apple-system, sans-serif;
  font-size: 0.72rem;
  color: var(--sf-muted);
  border: 1px solid var(--sf-border);
  border-radius: 3px;
  padding: 0.05rem 0.35rem;
  margin: 0.75rem 0 0.25rem 0;
  writing-mode: horizontal-tb;
}
@media (max-width: 860px) {
  .sf-layout {
    grid-template-columns: 1fr;
  }
  .sf-toc {
    position: static;
    height: auto;
    border-right: none;
    border-bottom: 1px solid var(--sf-border);
  }
}
@media print {
  .sf-toc {
    display: none;
  }
  .sf-layout {
    display: block;
  }
  body.sf-reader {
    background: #ffffff;
  }
}
"""


def _normalize_theme_label(theme: str | None) -> str:
    if theme is None or not theme.strip():
        return DEFAULT_THEME
    return theme.strip().lower()


def _data_uri(media_type: str, data: bytes) -> str:
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{media_type};base64,{encoded}"


def _inline_slots_for_document(
    document: FlowDocument,
) -> dict[int, list[tuple[int, VerifiedInlineFigure]]]:
    page_indexes = [page_index for page_index, _ in document.page_labels]
    paragraph_page = [paragraph.start_page for paragraph in document.paragraphs]
    inline_slots: dict[int, list[tuple[int, VerifiedInlineFigure]]] = {
        page_index: [] for page_index in page_indexes
    }
    for anchor, figure in document.inline_figures:
        if figure.page_index not in inline_slots:
            raise ValueError(f"inline figure for page {figure.page_index} is outside this document")
        paragraph_count = sum(1 for page in paragraph_page if page == figure.page_index)
        before = sum(
            1
            for index, page in enumerate(paragraph_page)
            if index < anchor and page == figure.page_index
        )
        slot = min(before, paragraph_count)
        inline_slots[figure.page_index].append((slot, figure))
    for slots in inline_slots.values():
        slots.sort(
            key=lambda item: (
                item[0],
                item[1].reading_position,
                item[1].confirmation_id,
            )
        )
    return inline_slots


def _html5_figure(image: VerifiedImage | VerifiedInlineFigure, css_class: str) -> str:
    src = _data_uri(image.media_type, image.data)
    img = f'<img src="{src}" alt={quoteattr(image.alt)} loading="lazy">'
    if image.caption:
        return (
            f'<figure class="{css_class}">{img}'
            f"<figcaption>{escape(image.caption)}</figcaption>"
            f"</figure>"
        )
    return f'<figure class="{css_class}">{img}</figure>'


def _html5_block(
    block: FlowParagraph,
    *,
    noteref_targets: Sequence[InlineNoterefTarget] = (),
) -> str:
    if block.role is LineRole.TABLE:
        return render_table_html(block.text, xhtml=False)
    if block.role is LineRole.VERSE:
        lines_html = "<br>".join(render_inline_markup(line) for line in block.text.split("\n"))
        if noteref_targets:
            lines_html = inject_noteref_links(lines_html, noteref_targets, epub_mode=False)
        return f'<div class="verse"><p>{lines_html}</p></div>'
    inline = render_inline_markup(block.text)
    if noteref_targets:
        inline = inject_noteref_links(inline, noteref_targets, epub_mode=False)
    if block.role is LineRole.HEADING:
        return f"<h2>{inline}</h2>"
    if block.role is LineRole.FOOTNOTE:
        return f'<aside class="footnote"><p>{inline}</p></aside>'
    if block.role is LineRole.MARGINALIA:
        return f'<aside class="marginalia"><p>{inline}</p></aside>'
    if block.role is LineRole.BLOCKQUOTE:
        return f"<blockquote><p>{inline}</p></blockquote>"
    return f"<p>{inline}</p>"


def _html5_document_section(document: FlowDocument) -> str:
    images_by_page: dict[int, list[VerifiedImage]] = {}
    for image in document.images:
        images_by_page.setdefault(image.page_index, []).append(image)

    inline_slots = _inline_slots_for_document(document)
    footnote_plan = build_document_footnote_plan(document)
    parts: list[str] = []
    paragraph_cursor = 0
    for page_index, printed_label in document.page_labels:
        label = printed_label or str(page_index + 1)
        parts.append(
            f'<span class="sf-pagebreak" id="page-{page_index}" '
            f"data-folio={quoteattr(label)}>p. {escape(label)}</span>"
        )
        parts.extend(
            _html5_figure(image, "page-image") for image in images_by_page.get(page_index, ())
        )
        page_paragraphs = [
            (para_idx, paragraph)
            for para_idx, paragraph in enumerate(document.paragraphs)
            if paragraph.start_page == page_index
        ]
        slots = inline_slots[page_index]
        slot_index = 0
        while slot_index < len(slots) and slots[slot_index][0] == 0:
            parts.append(_html5_figure(slots[slot_index][1], "inline-figure"))
            slot_index += 1
        for offset, (para_idx, paragraph) in enumerate(page_paragraphs, start=1):
            if para_idx not in footnote_plan.moved_paragraph_indices:
                targets = footnote_plan.inline_targets_by_paragraph.get(para_idx, ())
                parts.append(_html5_block(paragraph, noteref_targets=targets))
            while slot_index < len(slots) and slots[slot_index][0] == offset:
                parts.append(_html5_figure(slots[slot_index][1], "inline-figure"))
                slot_index += 1
        while slot_index < len(slots):
            parts.append(_html5_figure(slots[slot_index][1], "inline-figure"))
            slot_index += 1
        paragraph_cursor += len(page_paragraphs)

    if paragraph_cursor != len(document.paragraphs):
        raise ValueError("flow document has paragraphs that start outside its pages")

    if footnote_plan.linked_footnotes:
        parts.append(render_html5_footnotes_section(footnote_plan.linked_footnotes))

    return (
        f'<article class="sf-doc" id={quoteattr(document.item_id)}>'
        f"<section>{''.join(parts)}</section>"
        f"</article>"
    )


def build_html5(
    book: VerifiedBook,
    *,
    identifier: str,
    language: str,
    modified: datetime,
    author: str | None = None,
    layout: str = AUTO_LAYOUT,
    normalization: str = "preserve",
    theme: str | None = None,
) -> bytes:
    """Render a verified book as a self-contained single-file HTML5 Reader Edition."""

    if not book.pages:
        raise ValueError("cannot export a book with no pages")
    validate_identifier(identifier)
    validate_language(language)
    normalization = validate_normalization_policy(normalization)
    validate_book_text(book, author=author)

    stylesheet, page_progression_direction = resolve_epub_theme(theme)
    selected_theme = _normalize_theme_label(theme)
    flow = build_flow(book, layout=layout)
    modified_iso = format_modified(modified)

    toc_items = [
        f'<li class="sf-toc-level-{min(3, max(1, doc.level))}">'
        f'<a href="#{escape(doc.item_id)}">{escape(doc.title)}</a></li>'
        for doc in flow.documents
    ]
    author_meta = (
        f'<meta name="author" content={quoteattr(author)}>' if author and author.strip() else ""
    )
    author_toc = (
        f'<p class="sf-toc-author">{escape(author)}</p>' if author and author.strip() else ""
    )
    cover_html = ""
    if book.cover_image is not None:
        cover_src = _data_uri(book.cover_image.media_type, book.cover_image.data)
        cover_html = (
            f'<figure class="sf-cover">'
            f'<img src="{cover_src}" alt={quoteattr(book.cover_image.alt)}>'
            f"</figure>"
        )

    main_dir = ' dir="rtl"' if page_progression_direction == "rtl" else ""
    sections_html = "\n".join(_html5_document_section(doc) for doc in flow.documents)

    html = (
        "<!DOCTYPE html>\n"
        f"<html lang={quoteattr(language)}>\n"
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{escape(book.title)}</title>\n"
        f"{author_meta}\n"
        f'<meta name="dc.identifier" content={quoteattr(identifier)}>\n'
        f'<meta name="dc.modified" content={quoteattr(modified_iso)}>\n'
        f'<meta name="scribeforge:theme" content={quoteattr(selected_theme)}>\n'
        f'<meta name="scribeforge:normalization" content={quoteattr(normalization)}>\n'
        "<style>\n"
        f"{stylesheet}\n"
        f"{_HTML5_READER_SHELL_CSS}"
        "</style>\n"
        "</head>\n"
        '<body class="sf-reader">\n'
        '<div class="sf-layout">\n'
        '<nav class="sf-toc" aria-label="Table of Contents">\n'
        f'<h1 class="sf-toc-title">{escape(book.title)}</h1>\n'
        f"{author_toc}\n"
        f"<ol>{''.join(toc_items)}</ol>\n"
        "</nav>\n"
        f'<main class="sf-main"{main_dir}>\n'
        f"{cover_html}\n"
        f"{sections_html}\n"
        "</main>\n"
        "</div>\n"
        "</body>\n"
        "</html>\n"
    )
    return html.encode("utf-8")


def write_html5(
    book: VerifiedBook,
    path: Path,
    *,
    identifier: str,
    language: str,
    modified: datetime,
    author: str | None = None,
    layout: str = AUTO_LAYOUT,
    normalization: str = "preserve",
    theme: str | None = None,
) -> Path:
    """Write a self-contained HTML5 Reader Edition atomically."""

    return write_atomic(
        path,
        build_html5(
            book,
            identifier=identifier,
            language=language,
            modified=modified,
            author=author,
            layout=layout,
            normalization=normalization,
            theme=theme,
        ),
    )


def _markdown_figure(image: VerifiedImage | VerifiedInlineFigure) -> str:
    alt = image.alt.replace("]", r"\]")
    line = f"![{alt}]({IMAGES_DIR}/{image.file_name})"
    if image.caption:
        return f"{line}\n\n*{image.caption}*"
    return line


def _markdown_block(
    block: FlowParagraph,
    *,
    noteref_targets: Sequence[InlineNoterefTarget] = (),
) -> str:
    if block.role is LineRole.TABLE:
        return render_table_markdown(block.text)
    text = inject_markdown_noterefs(block.text, noteref_targets) if noteref_targets else block.text
    if block.role is LineRole.VERSE:
        lines = text.split("\n")
        return "\n".join(
            f"> {line}  " if idx < len(lines) - 1 else f"> {line}" for idx, line in enumerate(lines)
        )
    if block.role is LineRole.HEADING:
        return f"## {text}"
    if block.role is LineRole.BLOCKQUOTE:
        return "\n".join(f"> {line}" for line in text.split("\n"))
    if block.role is LineRole.FOOTNOTE:
        return f"> *[Footnote]* {text}"
    if block.role is LineRole.MARGINALIA:
        return f"> *[Marginalia]* {text}"
    return text


def build_markdown(
    book: VerifiedBook,
    *,
    identifier: str,
    language: str,
    modified: datetime,
    author: str | None = None,
    layout: str = AUTO_LAYOUT,
    normalization: str = "preserve",
) -> bytes:
    """Render a verified book as deterministic UTF-8 Markdown with YAML frontmatter."""

    if not book.pages:
        raise ValueError("cannot export a book with no pages")
    validate_identifier(identifier)
    validate_language(language)
    normalization = validate_normalization_policy(normalization)
    validate_book_text(book, author=author)

    flow = build_flow(book, layout=layout)
    modified_iso = format_modified(modified)

    frontmatter_lines = [
        "---",
        f"title: {json.dumps(book.title, ensure_ascii=False)}",
    ]
    if author and author.strip():
        frontmatter_lines.append(f"author: {json.dumps(author.strip(), ensure_ascii=False)}")
    frontmatter_lines.extend(
        [
            f"language: {json.dumps(language, ensure_ascii=False)}",
            f"identifier: {json.dumps(identifier, ensure_ascii=False)}",
            f"modified: {json.dumps(modified_iso, ensure_ascii=False)}",
            f"normalization: {json.dumps(normalization, ensure_ascii=False)}",
            f"layout: {json.dumps(flow.layout, ensure_ascii=False)}",
            "---",
        ]
    )

    chunks: list[str] = ["\n".join(frontmatter_lines), f"# {book.title}"]

    for doc in flow.documents:
        images_by_page: dict[int, list[VerifiedImage]] = {}
        for image in doc.images:
            images_by_page.setdefault(image.page_index, []).append(image)

        inline_slots = _inline_slots_for_document(doc)
        footnote_plan = build_document_footnote_plan(doc)
        if flow.layout == "chapter" and doc.title:
            first_is_same_heading = (
                bool(doc.paragraphs)
                and doc.paragraphs[0].role is LineRole.HEADING
                and doc.paragraphs[0].text.strip() == doc.title.strip()
            )
            if not first_is_same_heading:
                chunks.append(f"## {doc.title}")

        paragraph_cursor = 0
        for page_index, printed_label in doc.page_labels:
            label = printed_label or str(page_index + 1)
            chunks.append(f"<!-- page: {page_index} (folio: {label}) -->")
            for image in images_by_page.get(page_index, ()):
                chunks.append(_markdown_figure(image))
            page_paragraphs = [
                (para_idx, paragraph)
                for para_idx, paragraph in enumerate(doc.paragraphs)
                if paragraph.start_page == page_index
            ]
            slots = inline_slots[page_index]
            slot_index = 0
            while slot_index < len(slots) and slots[slot_index][0] == 0:
                chunks.append(_markdown_figure(slots[slot_index][1]))
                slot_index += 1
            for offset, (para_idx, paragraph) in enumerate(page_paragraphs, start=1):
                if para_idx not in footnote_plan.moved_paragraph_indices:
                    targets = footnote_plan.inline_targets_by_paragraph.get(para_idx, ())
                    chunks.append(_markdown_block(paragraph, noteref_targets=targets))
                while slot_index < len(slots) and slots[slot_index][0] == offset:
                    chunks.append(_markdown_figure(slots[slot_index][1]))
                    slot_index += 1
            while slot_index < len(slots):
                chunks.append(_markdown_figure(slots[slot_index][1]))
                slot_index += 1
            paragraph_cursor += len(page_paragraphs)

        if paragraph_cursor != len(doc.paragraphs):
            raise ValueError("flow document has paragraphs that start outside its pages")

        if footnote_plan.linked_footnotes:
            for note in footnote_plan.linked_footnotes:
                chunks.append(f"[^{note.note_id}]: {note.paragraph.text}")

    return ("\n\n".join(chunks) + "\n").encode("utf-8")


def write_markdown(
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
    """Write a verified Markdown edition atomically."""

    return write_atomic(
        path,
        build_markdown(
            book,
            identifier=identifier,
            language=language,
            modified=modified,
            author=author,
            layout=layout,
            normalization=normalization,
        ),
    )
