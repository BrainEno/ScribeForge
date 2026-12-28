"""Trusted EPUB export: accepted decisions only.

This module renders a verified book into content documents and delegates the
actual package assembly to the single shared builder in
:mod:`scribeforge.adapters.epub_builder` (the ``unverified=False`` mode), then
runs the book-level integrity check. The candidate exporter is the same
builder in its ``unverified=True`` downgrade mode, so the two layers cannot
drift apart (#72).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from scribeforge.adapters import epub_builder
from scribeforge.adapters.epub_builder import STYLESHEET_HREF, EpubDocument, EpubImage
from scribeforge.adapters.epub_footnotes import (
    InlineNoterefTarget,
    build_document_footnote_plan,
    inject_noteref_links,
    render_epub_footnotes_section,
    render_table_html,
)
from scribeforge.adapters.export_check import check_epub
from scribeforge.adapters.export_common import (
    IMAGES_DIR,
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
from scribeforge.domain.personal_colophon import (
    PERSONAL_COLOPHON_CSS,
    PersonalColophonSpec,
    colophon_nav_label,
    render_personal_colophon_xhtml,
)
from scribeforge.domain.publishing_themes import (
    ThemeWritingMode,
    build_theme_stylesheet,
    get_publishing_theme,
    list_publishing_themes,
)

DEFAULT_THEME = "default"
AVAILABLE_EXPORT_THEMES: tuple[str, ...] = (
    DEFAULT_THEME,
    *(theme.theme_id for theme in list_publishing_themes()),
)

_SEMANTIC_BLOCKS_CSS = """\
div.verse {
  margin: 1.0em 1.8em;
  font-family: "Kaiti SC", "STKaiti", "Noto Serif CJK SC", "Songti SC", "Georgia", serif;
  font-style: italic;
}
div.verse p {
  text-indent: 0;
  text-align: left;
  line-height: 1.85;
  margin: 0.3em 0;
}
aside.footnote {
  margin: 0.8em 0 0.8em 1em;
  padding-top: 0.35em;
  border-top: 1px solid #d2cec6;
  font-size: 0.88em;
  line-height: 1.55;
}
aside.footnote p, aside.marginalia p {
  text-indent: 0;
  margin: 0.2em 0;
}
aside.marginalia {
  margin: 0.7em 0;
  padding: 0.35em 0.75em;
  font-size: 0.88em;
  line-height: 1.55;
}
figure.page-image, figure.inline-figure {
  margin: 1.1em auto;
  text-align: center;
  page-break-inside: avoid;
}
figure img {
  max-width: 100%;
  height: auto;
}
figcaption {
  font-size: 0.86em;
  margin-top: 0.4em;
}
a.noteref {
  text-decoration: none;
  color: inherit;
}
a.noteref sup {
  font-size: 0.72em;
  line-height: 0;
  vertical-align: super;
  padding: 0 0.08em;
}
section.footnotes {
  margin-top: 2em;
  padding-top: 0.8em;
  border-top: 1px solid #d2cec6;
}
a.footnote-backlink {
  margin-left: 0.35em;
  text-decoration: none;
  font-size: 0.85em;
}
table.sf-table {
  width: 100%;
  border-collapse: collapse;
  margin: 1.1em 0;
  font-size: 0.92em;
  line-height: 1.5;
  page-break-inside: auto;
}
table.sf-table tr {
  page-break-inside: avoid;
}
table.sf-table th, table.sf-table td {
  border: 1px solid #d2cec6;
  padding: 0.45em 0.65em;
  text-align: left;
  vertical-align: top;
}
table.sf-table thead th {
  font-weight: 600;
  background-color: #f4f2ec;
}
"""


def resolve_epub_theme(theme: str | None) -> tuple[str, str | None]:
    """Resolve an export theme into ``(stylesheet_css, page_progression_direction)``.

    ``None`` or ``"default"`` returns the canonical ``BOOK_STYLESHEET`` with no
    explicit spine progression override (byte-identical to historical exports).
    Any commercial theme ID from :mod:`scribeforge.domain.publishing_themes`
    compiles its stylesheet and sets ``"rtl"`` spine progression for vertical
    CJK themes.
    """

    if theme is None or not theme.strip() or theme.strip().lower() == DEFAULT_THEME:
        return BOOK_STYLESHEET, None
    try:
        spec = get_publishing_theme(theme)
    except KeyError as exc:
        raise ValueError(str(exc)) from exc
    stylesheet = f"{build_theme_stylesheet(spec.theme_id)}\n{_SEMANTIC_BLOCKS_CSS}"
    direction = "rtl" if spec.writing_mode is ThemeWritingMode.VERTICAL_RL else None
    return stylesheet, direction


_EPUB_NS = "http://www.idpf.org/2007/ops"
_XHTML_NS = "http://www.w3.org/1999/xhtml"

BOOK_STYLESHEET = """\
body {
  font-family: "Noto Serif CJK SC", "Songti SC", "Georgia", serif;
  line-height: 1.75;
  margin: 1.2em 1.4em;
  text-align: justify;
}
h1, h2 {
  font-weight: 600;
  line-height: 1.35;
  margin: 1.6em 0 0.8em 0;
  text-align: left;
  page-break-after: avoid;
}
p {
  margin: 0.45em 0;
  text-indent: 2em;
}
em {
  font-style: italic;
}
div.verse {
  margin: 1.0em 1.8em;
  font-family: "Kaiti SC", "STKaiti", "Noto Serif CJK SC", "Songti SC", "Georgia", serif;
  font-style: italic;
}
div.verse p {
  text-indent: 0;
  text-align: left;
  line-height: 1.85;
  margin: 0.3em 0;
}
blockquote {
  margin: 1em 1.6em;
  padding: 0.2em 0 0.2em 1em;
  border-left: 3px solid #9e9a92;
  color: #333333;
}
blockquote p {
  text-indent: 0;
  margin: 0.35em 0;
}
aside.footnote {
  margin: 0.8em 0 0.8em 1em;
  padding-top: 0.35em;
  border-top: 1px solid #d2cec6;
  font-size: 0.88em;
  line-height: 1.55;
  color: #444444;
}
aside.footnote p {
  text-indent: 0;
  margin: 0.2em 0;
}
aside.marginalia {
  margin: 0.7em 0;
  padding: 0.35em 0.75em;
  background-color: #f6f4ef;
  font-size: 0.88em;
  line-height: 1.55;
  color: #4a4640;
}
aside.marginalia p {
  text-indent: 0;
  margin: 0.2em 0;
}
figure.page-image, figure.inline-figure {
  margin: 1.1em auto;
  text-align: center;
  page-break-inside: avoid;
}
figure img {
  max-width: 100%;
  height: auto;
}
figcaption {
  font-size: 0.86em;
  color: #555555;
  margin-top: 0.4em;
}
a.noteref {
  text-decoration: none;
  color: inherit;
}
a.noteref sup {
  font-size: 0.72em;
  line-height: 0;
  vertical-align: super;
  padding: 0 0.08em;
}
section.footnotes {
  margin-top: 2em;
  padding-top: 0.8em;
  border-top: 1px solid #d2cec6;
}
a.footnote-backlink {
  margin-left: 0.35em;
  text-decoration: none;
  font-size: 0.85em;
}
table.sf-table {
  width: 100%;
  border-collapse: collapse;
  margin: 1.1em 0;
  font-size: 0.92em;
  line-height: 1.5;
  page-break-inside: auto;
}
table.sf-table tr {
  page-break-inside: avoid;
}
table.sf-table th, table.sf-table td {
  border: 1px solid #d2cec6;
  padding: 0.45em 0.65em;
  text-align: left;
  vertical-align: top;
}
table.sf-table thead th {
  font-weight: 600;
  background-color: #f4f2ec;
}
"""


def _image_item_id(image: VerifiedImage) -> str:
    return f"image-page-{image.page_index}"


def _inline_item_id(figure: VerifiedInlineFigure) -> str:
    return f"inline-figure-{figure.confirmation_id}"


def _image_href(image: VerifiedImage | VerifiedInlineFigure) -> str:
    """Where the image sits inside the package, as a manifest href."""

    return f"{IMAGES_DIR}/{image.file_name}"


def _figure_xhtml(image: VerifiedImage) -> str:
    """Render a scanned page that is a picture.

    ``alt`` is generated from recorded evidence only — the page's own printed
    number — rather than inventing a caption the book does not have. A plate with
    a printed caption under it is not read here; that is the OCR path's job, and
    this page has no OCR text by definition.
    """

    img = f'<img src="{_image_href(image)}" alt={quoteattr(image.alt)}/>'
    if image.caption:
        return (
            f'<figure class="page-image">{img}'
            f"<figcaption>{escape(image.caption)}</figcaption>"
            f"</figure>"
        )
    return f'<figure class="page-image">{img}</figure>'


def _inline_figure_xhtml(figure: VerifiedInlineFigure) -> str:
    """Render one confirmed inline crop without inventing a caption."""
    img = f'<img src="{_image_href(figure)}" alt={quoteattr(figure.alt)}/>'
    if figure.caption:
        return (
            f'<figure class="inline-figure">{img}'
            f"<figcaption>{escape(figure.caption)}</figcaption></figure>"
        )
    return f'<figure class="inline-figure">{img}</figure>'


def _block_xhtml(
    block: FlowParagraph,
    *,
    noteref_targets: Sequence[InlineNoterefTarget] = (),
) -> str:
    """Render one paragraph according to its semantic role and inline markup."""

    if block.role is LineRole.TABLE:
        return render_table_html(block.text, xhtml=True)
    if block.role is LineRole.VERSE:
        lines_html = "<br/>".join(render_inline_markup(line) for line in block.text.split("\n"))
        if noteref_targets:
            lines_html = inject_noteref_links(lines_html, noteref_targets, epub_mode=True)
        return f'<div class="verse"><p>{lines_html}</p></div>'
    inline = render_inline_markup(block.text)
    if noteref_targets:
        inline = inject_noteref_links(inline, noteref_targets, epub_mode=True)
    if block.role is LineRole.HEADING:
        return f"<h2>{inline}</h2>"
    if block.role is LineRole.FOOTNOTE:
        return f'<aside epub:type="footnote" class="footnote"><p>{inline}</p></aside>'
    if block.role is LineRole.MARGINALIA:
        return f'<aside class="marginalia"><p>{inline}</p></aside>'
    if block.role is LineRole.BLOCKQUOTE:
        return f"<blockquote><p>{inline}</p></blockquote>"
    return f"<p>{inline}</p>"


def _pagebreak_xhtml(page_index: int, printed_label: str) -> str:
    """Mark where a scanned page ends, so the book's own pagination survives.

    A reading edition must not lose the page numbers: a citation says "p. 137", and
    the printed folio is the only handle a reader has. The marker is invisible when
    the book is read straight through and is what a citation-aware reader jumps to.
    """

    label = printed_label or str(page_index + 1)
    return (
        f'<span epub:type="pagebreak" role="doc-pagebreak" '
        f'id="page-{page_index}" title="{escape(label)}"/>'
    )


def _document_xhtml(document: FlowDocument, language: str) -> str:
    lang = quoteattr(language)
    images_by_page: dict[int, list[VerifiedImage]] = {}
    for image in document.images:
        images_by_page.setdefault(image.page_index, []).append(image)

    page_indexes = [page_index for page_index, _ in document.page_labels]
    paragraph_page = [paragraph.start_page for paragraph in document.paragraphs]
    # Assign each confirmed inline figure to a slot inside its own page's
    # content: before the anchored paragraph when that paragraph starts on the
    # figure's page, otherwise after every paragraph of the figure's page.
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

    footnote_plan = build_document_footnote_plan(document)
    parts: list[str] = []
    paragraph_cursor = 0
    for page_index, printed_label in document.page_labels:
        parts.append(_pagebreak_xhtml(page_index, printed_label))
        parts.extend(_figure_xhtml(image) for image in images_by_page.get(page_index, ()))
        page_paragraphs = [
            (para_idx, paragraph)
            for para_idx, paragraph in enumerate(document.paragraphs)
            if paragraph.start_page == page_index
        ]
        slots = inline_slots[page_index]
        slot_index = 0
        while slot_index < len(slots) and slots[slot_index][0] == 0:
            parts.append(_inline_figure_xhtml(slots[slot_index][1]))
            slot_index += 1
        for offset, (para_idx, paragraph) in enumerate(page_paragraphs, start=1):
            if para_idx not in footnote_plan.moved_paragraph_indices:
                targets = footnote_plan.inline_targets_by_paragraph.get(para_idx, ())
                parts.append(_block_xhtml(paragraph, noteref_targets=targets))
            while slot_index < len(slots) and slots[slot_index][0] == offset:
                parts.append(_inline_figure_xhtml(slots[slot_index][1]))
                slot_index += 1
        while slot_index < len(slots):
            parts.append(_inline_figure_xhtml(slots[slot_index][1]))
            slot_index += 1
        paragraph_cursor += len(page_paragraphs)
    if paragraph_cursor != len(document.paragraphs):
        raise ValueError("flow document has paragraphs that start outside its pages")
    if footnote_plan.linked_footnotes:
        parts.append(render_epub_footnotes_section(footnote_plan.linked_footnotes))
    return (
        XML_DECL
        + "\n<!DOCTYPE html>\n"
        + f'<html xmlns="{_XHTML_NS}" xmlns:epub="{_EPUB_NS}" lang={lang} xml:lang={lang}>'
        + f"<head><title>{escape(document.title)}</title>"
        + f'<link rel="stylesheet" type="text/css" href="{STYLESHEET_HREF}"/></head>'
        + f"<body><section>{''.join(parts)}</section></body>"
        + "</html>\n"
    )


def build_epub(
    book: VerifiedBook,
    *,
    identifier: str,
    language: str,
    modified: datetime,
    author: str | None = None,
    layout: str = AUTO_LAYOUT,
    normalization: str = "preserve",
    theme: str | None = None,
    colophon: PersonalColophonSpec | None = None,
) -> bytes:
    """Render a verified book as a deterministic EPUB 3 archive.

    ``layout`` decides whether chapters become documents (the default, which keeps a
    paragraph that spans a page turn in one piece) or every scanned page becomes its
    own document (a facsimile layout for checking against the scans).
    ``theme`` selects either ``"default"`` or one of the commercial publishing
    themes from :mod:`scribeforge.domain.publishing_themes`.
    ``colophon`` optionally embeds a personal restoration colophon & Ex-Libris
    bookplate document (``colophon.xhtml``) at the end of the spine.
    """

    if not book.pages:
        raise ValueError("cannot export a book with no pages")
    validate_identifier(identifier)
    validate_language(language)
    normalization = validate_normalization_policy(normalization)
    validate_book_text(book, author=author)
    stylesheet, page_progression_direction = resolve_epub_theme(theme)

    flow = build_flow(book, layout=layout)
    documents = [
        EpubDocument(
            item_id=document.item_id,
            file_name=document.file_name,
            xhtml=_document_xhtml(document, language),
            nav_label=document.title,
            nav_level=max(1, document.level),
        )
        for document in flow.documents
    ]
    extra_spine_ids: tuple[str, ...] = ()
    if colophon is not None:
        stylesheet = f"{stylesheet.rstrip()}\n\n{PERSONAL_COLOPHON_CSS}"
        documents.append(
            EpubDocument(
                item_id="colophon",
                file_name="colophon.xhtml",
                xhtml=render_personal_colophon_xhtml(
                    colophon,
                    stylesheet_href=STYLESHEET_HREF,
                ),
                nav_label=colophon_nav_label(colophon.language),
                nav_level=1,
                properties="svg",
            )
        )
        extra_spine_ids = ("colophon",)
    images = [
        EpubImage(
            item_id=_image_item_id(image),
            href=_image_href(image),
            media_type=image.media_type,
            data=image.data,
            cover=image is book.cover_image,
        )
        for image in book.images
    ]
    images.extend(
        EpubImage(
            item_id=_inline_item_id(figure),
            href=_image_href(figure),
            media_type=figure.media_type,
            data=figure.data,
            cover=False,
        )
        for figure in book.inline_figures
    )
    data = epub_builder.build_epub_package(
        title=book.title,
        identifier=identifier,
        language=language,
        modified=format_modified(modified),
        author=author,
        normalization=normalization,
        documents=documents,
        images=images,
        stylesheet=stylesheet,
        page_progression_direction=page_progression_direction,
        unverified=False,
    )
    check_epub(data, book, layout=layout, extra_spine_ids=extra_spine_ids)
    return data


def write_epub(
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
    colophon: PersonalColophonSpec | None = None,
) -> Path:
    """Write an EPUB atomically so an interrupted export never leaves a torn file."""

    return write_atomic(
        path,
        build_epub(
            book,
            identifier=identifier,
            language=language,
            modified=modified,
            author=author,
            layout=layout,
            normalization=normalization,
            theme=theme,
            colophon=colophon,
        ),
    )
