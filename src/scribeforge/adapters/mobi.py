"""Trusted MOBI (Kindle / PalmDOC + MOBI6 + EXTH) export: accepted decisions only.

Produces a self-contained, zero-dependency binary ``.mobi`` file directly from
:class:`~scribeforge.domain.content.VerifiedBook` and :func:`build_flow`.
Uses standard PalmDOC LZ77 compression, UTF-8 encoding (65001), EXTH metadata,
Kindle ``recindex`` image records, and ``<mbp:pagebreak/>`` chapter breaks so
the output opens cleanly in Kindle, Calibre, KOReader, and Apple Books without
requiring external conversion binaries.
"""

from __future__ import annotations

import hashlib
import struct
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from scribeforge.adapters.epub_footnotes import (
    build_document_footnote_plan,
    inject_noteref_links,
)
from scribeforge.adapters.export_common import (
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
    BookFlow,
    FlowParagraph,
    build_flow,
)
from scribeforge.domain.paragraphs import LineRole, is_scene_break

_PALM_EPOCH_OFFSET = 2_082_844_800  # seconds between 1904-01-01 and 1970-01-01
_RECORD_CHUNK_SIZE = 4096
_PALMDOC_COMPRESSION_LZ77 = 2
_MOBI_HEADER_LENGTH = 232
_MOBI_TYPE_BOOK = 2
_UTF8_ENCODING = 65001
_MOBI_VERSION = 6
_EXTH_FLAG = 0x40
_NO_INDEX = 0xFFFFFFFF

_LOCALE_BY_LANG = {
    "zh": 0x0804,
    "en": 0x0409,
    "ja": 0x0411,
    "ko": 0x0412,
    "fr": 0x040C,
    "de": 0x0407,
    "es": 0x0C0A,
    "it": 0x0410,
    "ru": 0x0419,
    "pt": 0x0416,
}


def palmdoc_compress(data: bytes) -> bytes:
    """Compress bytes using the standard PalmDOC LZ77 byte-oriented algorithm."""

    out = bytearray()
    n = len(data)
    i = 0
    while i < n:
        # Look for a back-reference in the trailing 2047-byte window.
        best_len = 0
        best_dist = 0
        max_len = min(10, n - i)
        if max_len >= 3 and i > 0:
            window_start = max(0, i - 2047)
            probe = data[i : i + 3]
            pos = data.rfind(probe, window_start, i)
            while pos != -1:
                length = 3
                while length < max_len and data[pos + length] == data[i + length]:
                    length += 1
                if length > best_len:
                    best_len = length
                    best_dist = i - pos
                    if best_len == max_len:
                        break
                if pos == window_start:
                    break
                pos = data.rfind(probe, window_start, pos)
        if best_len >= 3:
            code = 0x8000 | (best_dist << 3) | (best_len - 3)
            out.append((code >> 8) & 0xFF)
            out.append(code & 0xFF)
            i += best_len
            continue

        b = data[i]
        # Space + printable ASCII pair encoding (0xC0..0xFF).
        if b == 0x20 and i + 1 < n and 0x40 <= data[i + 1] <= 0x7F:
            out.append(data[i + 1] ^ 0x80)
            i += 2
            continue

        # Literal bytes in 0x09..0x7F (excluding 0x00 and 0x01..0x08) emit directly.
        if b == 0x00 or 0x09 <= b <= 0x7F:
            out.append(b)
            i += 1
            continue

        # Run of 1..8 raw binary/UTF-8 bytes prefixed by count (0x01..0x08).
        lit_start = i
        lit_end = min(n, i + 8)
        i += 1
        while i < lit_end:
            nxt = data[i]
            if nxt == 0x00 or 0x09 <= nxt <= 0x7F:
                break
            i += 1
        chunk = data[lit_start:i]
        out.append(len(chunk))
        out.extend(chunk)
    return bytes(out)


def palmdoc_decompress(data: bytes) -> bytes:
    """Decompress a PalmDOC LZ77 record back to its exact original bytes."""

    out = bytearray()
    n = len(data)
    i = 0
    while i < n:
        b = data[i]
        i += 1
        if b == 0x00 or 0x09 <= b <= 0x7F:
            out.append(b)
        elif 0x01 <= b <= 0x08:
            out.extend(data[i : i + b])
            i += b
        elif 0x80 <= b <= 0xBF:
            if i >= n:
                raise ValueError("truncated PalmDOC LZ77 back-reference")
            nxt = data[i]
            i += 1
            code = (b << 8) | nxt
            dist = (code & 0x3FFF) >> 3
            length = (code & 0x07) + 3
            if dist <= 0 or dist > len(out):
                raise ValueError(f"invalid PalmDOC back-reference distance: {dist}")
            for _ in range(length):
                out.append(out[-dist])
        else:
            out.append(0x20)
            out.append(b ^ 0x80)
    return bytes(out)


def _locale_code(language: str) -> int:
    primary = language.split("-", 1)[0].lower()
    return _LOCALE_BY_LANG.get(primary, 0x0409)


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + b"\x00" * (4 - rem)


def _build_exth(
    *,
    title: str,
    identifier: str,
    language: str,
    author: str | None,
    normalization: str,
    has_cover: bool,
) -> bytes:
    records: list[tuple[int, bytes]] = [
        (503, title.encode("utf-8")),
        (101, b"ScribeForge"),
        (113, identifier.encode("utf-8")),
        (524, language.encode("utf-8")),
        (105, f"scribeforge:normalization={normalization}".encode()),
    ]
    if author:
        records.append((100, author.encode("utf-8")))
    if has_cover:
        records.append((201, struct.pack(">I", 0)))
        records.append((202, struct.pack(">I", 0)))

    body = bytearray()
    for rec_type, payload in records:
        body.extend(struct.pack(">II", rec_type, len(payload) + 8))
        body.extend(payload)
    total_len = 12 + len(body)
    header = b"EXTH" + struct.pack(">II", total_len, len(records))
    return _pad4(header + bytes(body))


_MOBI_STYLESHEET = (
    "body { line-height: 1.65; } "
    "p { text-indent: 2em; margin: 0.25em 0; } "
    "h1, h2, p.scene-break, div.verse p, blockquote p, p.footnote, p.marginalia { text-indent: 0; } "
    "p.scene-break { text-align: center; margin: 1.2em 0; letter-spacing: 0.3em; } "
    "div.verse { margin: 1.0em 1.6em; font-style: italic; } "
    "blockquote { margin: 0.8em 1.6em; } "
    "section.footnotes { margin-top: 2em; padding-top: 0.6em; font-size: 0.9em; }"
)


def _block_html(block: FlowParagraph, *, inline_override: str | None = None) -> str:
    if block.role is LineRole.VERSE:
        lines_html = "<br/>".join(render_inline_markup(line) for line in block.text.split("\n"))
        return f'<div class="verse"><p>{lines_html}</p></div>'
    inline = inline_override if inline_override is not None else render_inline_markup(block.text)
    if block.role is LineRole.HEADING:
        return f"<h2>{inline}</h2>"
    if block.role is LineRole.FOOTNOTE:
        return f'<p class="footnote"><small>{inline}</small></p>'
    if block.role is LineRole.MARGINALIA:
        return f'<p class="marginalia"><small>{inline}</small></p>'
    if block.role is LineRole.BLOCKQUOTE:
        return f"<blockquote><p>{inline}</p></blockquote>"
    if is_scene_break(block.text):
        return f'<p class="scene-break">{inline}</p>'
    return f"<p>{inline}</p>"


def _render_mobi_html(
    book: VerifiedBook,
    flow: BookFlow,
    image_recindex: dict[str, int],
    *,
    language: str = "und",
) -> bytes:
    toc_heading = "目录" if language.lower().startswith("zh") else "Contents"
    parts: list[str] = [
        "<html><head>",
        f"<title>{escape(book.title)}</title>",
        f"<style>{_MOBI_STYLESHEET}</style>",
        "</head><body>",
    ]
    if len(flow.documents) > 1:
        parts.append(f'<div class="toc"><h1>{toc_heading}</h1><ul>')
        for document in flow.documents:
            parts.append(
                f'<li><a href="#{escape(document.item_id)}">{escape(document.title)}</a></li>'
            )
        parts.append("</ul></div><mbp:pagebreak/>")

    for doc_idx, document in enumerate(flow.documents):
        if doc_idx > 0:
            parts.append("<mbp:pagebreak/>")
        parts.append(f'<div id="{escape(document.item_id)}">')
        footnote_plan = build_document_footnote_plan(document)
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
            slots.sort(
                key=lambda item: (item[0], item[1].reading_position, item[1].confirmation_id)
            )

        for page_index, _label in document.page_labels:
            for image in images_by_page.get(page_index, ()):
                rec = image_recindex[image.file_name]
                parts.append(f'<p><img recindex="{rec:05d}" alt={quoteattr(image.alt)}/></p>')
                if image.caption:
                    parts.append(f"<p><small>{escape(image.caption)}</small></p>")
            page_indexed_paragraphs = [
                (para_idx, paragraph)
                for para_idx, paragraph in enumerate(document.paragraphs)
                if paragraph.start_page == page_index
            ]
            slots = inline_slots[page_index]
            slot_index = 0
            while slot_index < len(slots) and slots[slot_index][0] == 0:
                fig = slots[slot_index][1]
                rec = image_recindex[fig.file_name]
                parts.append(f'<p><img recindex="{rec:05d}" alt={quoteattr(fig.alt)}/></p>')
                if fig.caption:
                    parts.append(f"<p><small>{escape(fig.caption)}</small></p>")
                slot_index += 1
            for offset, (para_idx, paragraph) in enumerate(page_indexed_paragraphs, start=1):
                if para_idx not in footnote_plan.moved_paragraph_indices:
                    targets = footnote_plan.inline_targets_by_paragraph.get(para_idx, ())
                    override = (
                        inject_noteref_links(
                            render_inline_markup(paragraph.text),
                            targets,
                            epub_mode=False,
                        )
                        if targets
                        else None
                    )
                    parts.append(_block_html(paragraph, inline_override=override))
                while slot_index < len(slots) and slots[slot_index][0] == offset:
                    fig = slots[slot_index][1]
                    rec = image_recindex[fig.file_name]
                    parts.append(f'<p><img recindex="{rec:05d}" alt={quoteattr(fig.alt)}/></p>')
                    if fig.caption:
                        parts.append(f"<p><small>{escape(fig.caption)}</small></p>")
                    slot_index += 1
            while slot_index < len(slots):
                fig = slots[slot_index][1]
                rec = image_recindex[fig.file_name]
                parts.append(f'<p><img recindex="{rec:05d}" alt={quoteattr(fig.alt)}/></p>')
                if fig.caption:
                    parts.append(f"<p><small>{escape(fig.caption)}</small></p>")
                slot_index += 1
        if footnote_plan.linked_footnotes:
            parts.append('<section class="footnotes">')
            for fn in footnote_plan.linked_footnotes:
                backlinks = "".join(
                    f' <a class="footnote-backlink" href="#{escape(ref_id)}">&#8617;</a>'
                    for ref_id in fn.ref_ids
                )
                body_html = render_inline_markup(fn.paragraph.text)
                parts.append(
                    f'<p id="{escape(fn.note_id)}" class="footnote">'
                    f"<small>{body_html}{backlinks}</small></p>"
                )
            parts.append("</section>")
        parts.append("</div>")

    parts.append("</body></html>")
    return "".join(parts).encode("utf-8")


def _build_palmdb(
    name: str,
    records: Sequence[bytes],
    *,
    timestamp: int,
) -> bytes:
    safe_name = "".join(ch if 32 <= ord(ch) < 127 else "_" for ch in name)[:31].encode("ascii")
    if not safe_name:
        safe_name = b"ScribeForge"
    padded_name = safe_name.ljust(32, b"\x00")
    palm_time = max(0, timestamp + _PALM_EPOCH_OFFSET) & 0xFFFFFFFF

    num_records = len(records)
    header = struct.pack(
        ">32sHHIIIIII4s4sIIH",
        padded_name,
        0,  # attributes
        0,  # version
        palm_time,
        palm_time,
        0,  # backup date
        0,  # modification number
        0,  # app info offset
        0,  # sort info offset
        b"BOOK",
        b"MOBI",
        (2 * num_records + 1) & 0xFFFFFFFF,
        0,  # next record list ID
        num_records,
    )

    # Record info entries (8 bytes each) + 2-byte zero pad before record 0 data.
    data_offset = len(header) + num_records * 8 + 2
    entries = bytearray()
    current_offset = data_offset
    for idx, record in enumerate(records):
        uid = idx & 0xFFFFFF
        entries.extend(
            struct.pack(
                ">IBBBB",
                current_offset,
                0,
                (uid >> 16) & 0xFF,
                (uid >> 8) & 0xFF,
                uid & 0xFF,
            )
        )
        current_offset += len(record)

    out = bytearray(header)
    out.extend(entries)
    out.extend(b"\x00\x00")
    for record in records:
        out.extend(record)
    return bytes(out)


def _split_utf8_chunks(data: bytes, chunk_size: int = _RECORD_CHUNK_SIZE) -> list[bytes]:
    """Split UTF-8 bytes into <= ``chunk_size`` slices without splitting codepoints.

    PalmDOC text records hold at most 4096 uncompressed bytes. Slicing blindly
    at 4096 can bisect a multi-byte UTF-8 CJK character across two records;
    backing up over UTF-8 continuation bytes (0x80..0xBF) keeps every record
    valid UTF-8 on its own with ``extra_record_data_flags == 0``.
    """

    if not data:
        return [b""]
    chunks: list[bytes] = []
    n = len(data)
    offset = 0
    while offset < n:
        end = min(offset + chunk_size, n)
        if end < n:
            # Back up past any UTF-8 continuation bytes so the split lands on a
            # codepoint boundary (at most 3 bytes for 4-byte UTF-8 sequences).
            back = end
            while back > offset and (data[back] & 0xC0) == 0x80:
                back -= 1
            if back > offset:
                end = back
        chunks.append(data[offset:end])
        offset = end
    return chunks


def build_mobi(
    book: VerifiedBook,
    *,
    identifier: str,
    language: str,
    modified: datetime,
    author: str | None = None,
    layout: str = AUTO_LAYOUT,
    normalization: str = "preserve",
) -> bytes:
    """Render a verified book as a deterministic binary MOBI 6 file."""

    if not book.pages:
        raise ValueError("cannot export a book with no pages")
    validate_identifier(identifier)
    validate_language(language)
    normalization = validate_normalization_policy(normalization)
    validate_book_text(book, author=author)
    _ = format_modified(modified)

    flow = build_flow(book, layout=layout)

    # Order embedded images with cover first (so EXTH cover offset 0 points to it),
    # deduplicating by file_name so no image record is emitted twice.
    ordered_images: list[VerifiedImage | VerifiedInlineFigure] = []
    seen_image_names: set[str] = set()
    if book.cover_image is not None:
        ordered_images.append(book.cover_image)
        seen_image_names.add(book.cover_image.file_name)
    for image in book.images:
        if image.file_name not in seen_image_names:
            ordered_images.append(image)
            seen_image_names.add(image.file_name)
    for figure in book.inline_figures:
        if figure.file_name not in seen_image_names:
            ordered_images.append(figure)
            seen_image_names.add(figure.file_name)

    image_recindex = {img.file_name: idx + 1 for idx, img in enumerate(ordered_images)}
    html_bytes = _render_mobi_html(book, flow, image_recindex, language=language)

    text_records = [palmdoc_compress(chunk) for chunk in _split_utf8_chunks(html_bytes)]

    num_text_records = len(text_records)
    first_non_book_index = 1 + num_text_records
    first_image_index = first_non_book_index if ordered_images else _NO_INDEX
    last_content_record = num_text_records + len(ordered_images)
    flis_index = first_non_book_index + len(ordered_images)
    fcis_index = flis_index + 1

    exth = _build_exth(
        title=book.title,
        identifier=identifier,
        language=language,
        author=author,
        normalization=normalization,
        has_cover=book.cover_image is not None,
    )
    title_bytes = book.title.encode("utf-8")
    full_name_offset = 16 + _MOBI_HEADER_LENGTH + len(exth)
    full_name_padded = _pad4(title_bytes + b"\x00\x00")

    unique_id = int.from_bytes(hashlib.sha256(identifier.encode("utf-8")).digest()[:4], "big")

    palmdoc_header = struct.pack(
        ">HHIHHHH",
        _PALMDOC_COMPRESSION_LZ77,
        0,
        len(html_bytes),
        num_text_records,
        _RECORD_CHUNK_SIZE,
        0,
        0,
    )

    # MOBI 6 header (232 bytes, record-0 offsets 0x10..0xF7).
    mobi_header = bytearray(
        struct.pack(
            ">4sIIIIIIIIIIIIIIIIIIIIIIIII",
            b"MOBI",
            _MOBI_HEADER_LENGTH,
            _MOBI_TYPE_BOOK,
            _UTF8_ENCODING,
            unique_id,
            _MOBI_VERSION,
            _NO_INDEX,  # 0x28 orthographic index
            _NO_INDEX,  # 0x2C inflection index
            _NO_INDEX,  # 0x30 index names
            _NO_INDEX,  # 0x34 index keys
            _NO_INDEX,  # 0x38 extra index 0
            _NO_INDEX,  # 0x3C extra index 1
            _NO_INDEX,  # 0x40 extra index 2
            _NO_INDEX,  # 0x44 extra index 3
            _NO_INDEX,  # 0x48 extra index 4
            _NO_INDEX,  # 0x4C extra index 5
            first_non_book_index,  # 0x50
            full_name_offset,  # 0x54
            len(title_bytes),  # 0x58
            _locale_code(language),  # 0x5C
            0,  # 0x60 input language
            0,  # 0x64 output language
            _MOBI_VERSION,  # 0x68 min version
            first_image_index,  # 0x6C
            0,  # 0x70 huffman record offset
            0,  # 0x74 huffman record count
        )
    )
    # 0x78..0x83: huffman table offset/length + EXTH flags (0x80)
    mobi_header.extend(
        struct.pack(
            ">III",
            0,  # 0x78 huffman table offset
            0,  # 0x7C huffman table length
            _EXTH_FLAG,  # 0x80 EXTH flags
        )
    )
    # 0x84..0xA7: 36 bytes reserved/unknown
    mobi_header.extend(b"\x00" * 36)
    # 0xA8..0xB7: DRM offset/count/size/flags (no DRM)
    mobi_header.extend(struct.pack(">IIII", _NO_INDEX, 0, 0, 0))
    # 0xB8..0xBF: 8 bytes reserved
    mobi_header.extend(b"\x00" * 8)
    # 0xC0..0xF7: content range, FCIS/FLIS, compilation placeholders, extra flags, INDX
    mobi_header.extend(
        struct.pack(
            ">HHIIIIIIIIIIII",
            1,  # 0xC0 first content record
            last_content_record,  # 0xC2 last content record
            1,  # 0xC4 unknown
            fcis_index,  # 0xC8 FCIS record number
            1,  # 0xCC FCIS record count
            flis_index,  # 0xD0 FLIS record number
            1,  # 0xD4 FLIS record count
            0,  # 0xD8 unknown
            0,  # 0xDC unknown
            _NO_INDEX,  # 0xE0 unknown
            0,  # 0xE4 first compilation data section count
            _NO_INDEX,  # 0xE8 number of compilation data sections
            _NO_INDEX,  # 0xEC unknown
            0,  # 0xF0 extra record data flags
        )
    )
    mobi_header.extend(struct.pack(">I", _NO_INDEX))  # 0xF4 INDX record offset
    assert len(mobi_header) == _MOBI_HEADER_LENGTH

    record_0 = palmdoc_header + bytes(mobi_header) + exth + full_name_padded

    flis_record = struct.pack(
        ">4sIIHHIIIII",
        b"FLIS",
        8,
        65,
        0,
        0,
        _NO_INDEX,
        1,
        3,
        3,
        1,
    )
    fcis_record = struct.pack(
        ">4sIIIIIIIIII",
        b"FCIS",
        20,
        16,
        1,
        0,
        len(html_bytes),
        0,
        32,
        8,
        1,
        1,
    )
    eof_record = b"\xe9\x8e\x0d\x0a"

    all_records: list[bytes] = [record_0]
    all_records.extend(text_records)
    all_records.extend(img.data for img in ordered_images)
    all_records.extend([flis_record, fcis_record, eof_record])

    data = _build_palmdb(
        book.title,
        all_records,
        timestamp=int(modified.timestamp()),
    )

    from scribeforge.adapters.export_check import check_mobi

    check_mobi(data, book, layout=layout)
    return data


def write_mobi(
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
    """Write a MOBI file atomically so an interrupted export never leaves a torn file."""

    return write_atomic(
        path,
        build_mobi(
            book,
            identifier=identifier,
            language=language,
            modified=modified,
            author=author,
            layout=layout,
            normalization=normalization,
        ),
    )
