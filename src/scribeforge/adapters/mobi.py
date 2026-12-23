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
from scribeforge.domain.paragraphs import LineRole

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


def _block_html(block: FlowParagraph) -> str:
    if block.role is LineRole.VERSE:
        lines_html = "<br/>".join(render_inline_markup(line) for line in block.text.split("\n"))
        return f'<div class="verse"><p>{lines_html}</p></div>'
    inline = render_inline_markup(block.text)
    if block.role is LineRole.HEADING:
        return f"<h2>{inline}</h2>"
    if block.role is LineRole.FOOTNOTE:
        return f'<p class="footnote"><small>{inline}</small></p>'
    if block.role is LineRole.MARGINALIA:
        return f'<p class="marginalia"><small>{inline}</small></p>'
    if block.role is LineRole.BLOCKQUOTE:
        return f"<blockquote><p>{inline}</p></blockquote>"
    return f"<p>{inline}</p>"


def _render_mobi_html(
    book: VerifiedBook,
    flow: BookFlow,
    image_recindex: dict[str, int],
) -> bytes:
    parts: list[str] = [
        "<html><head>",
        f"<title>{escape(book.title)}</title>",
        "</head><body>",
    ]
    if len(flow.documents) > 1:
        parts.append('<div class="toc"><h1>Contents</h1><ul>')
        for document in flow.documents:
            parts.append(
                f'<li><a href="#{escape(document.item_id)}">{escape(document.title)}</a></li>'
            )
        parts.append("</ul></div><mbp:pagebreak/>")

    for doc_idx, document in enumerate(flow.documents):
        if doc_idx > 0:
            parts.append("<mbp:pagebreak/>")
        parts.append(f'<div id="{escape(document.item_id)}">')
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
            page_paragraphs = [
                paragraph for paragraph in document.paragraphs if paragraph.start_page == page_index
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
            for offset, paragraph in enumerate(page_paragraphs, start=1):
                parts.append(_block_html(paragraph))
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

    # Order embedded images with cover first (so EXTH cover offset 0 points to it).
    ordered_images: list[VerifiedImage | VerifiedInlineFigure] = []
    if book.cover_image is not None:
        ordered_images.append(book.cover_image)
    for image in book.images:
        if image is not book.cover_image:
            ordered_images.append(image)
    ordered_images.extend(book.inline_figures)

    image_recindex = {img.file_name: idx + 1 for idx, img in enumerate(ordered_images)}
    html_bytes = _render_mobi_html(book, flow, image_recindex)

    text_records: list[bytes] = []
    for offset in range(0, len(html_bytes), _RECORD_CHUNK_SIZE):
        chunk = html_bytes[offset : offset + _RECORD_CHUNK_SIZE]
        text_records.append(palmdoc_compress(chunk))
    if not text_records:
        text_records.append(b"")

    num_text_records = len(text_records)
    first_non_book_index = 1 + num_text_records
    first_image_index = first_non_book_index if ordered_images else _NO_INDEX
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

    mobi_header = bytearray(
        struct.pack(
            ">4sIIIIIIIIIIIIIIIIIIIIIIIII",
            b"MOBI",
            _MOBI_HEADER_LENGTH,
            _MOBI_TYPE_BOOK,
            _UTF8_ENCODING,
            unique_id,
            _MOBI_VERSION,
            _NO_INDEX,  # orthographic index
            _NO_INDEX,  # inflection index
            _NO_INDEX,  # index names
            _NO_INDEX,  # index keys
            _NO_INDEX,  # extra index 0
            _NO_INDEX,  # extra index 1
            _NO_INDEX,  # extra index 2
            _NO_INDEX,  # extra index 3
            _NO_INDEX,  # extra index 4
            _NO_INDEX,  # extra index 5
            first_non_book_index,
            full_name_offset,
            len(title_bytes),
            _locale_code(language),
            0,  # input language
            0,  # output language
            _MOBI_VERSION,
            first_image_index,
            0,  # huffman record offset
            0,  # huffman record count
        )
    )
    # Pad MOBI header up to 232 bytes with EXTH flags, DRM=none, content range, FLIS/FCIS.
    mobi_header.extend(
        struct.pack(
            ">IIIIIIII",
            0,  # huffman table offset
            0,  # huffman table length
            _EXTH_FLAG,
            0,
            0,
            0,
            0,
            0,
        )
    )
    # 32 bytes unknown/reserved + DRM fields + content records + FCIS/FLIS
    mobi_header.extend(b"\x00" * 16)
    mobi_header.extend(
        struct.pack(
            ">IIIIHHIIIIIIII",
            _NO_INDEX,  # DRM offset
            0,  # DRM count
            0,  # DRM size
            0,  # DRM flags
            1,  # first content record
            num_text_records,  # last content record
            1,  # unknown
            fcis_index,
            1,  # FCIS count
            flis_index,
            1,  # FLIS count
            0,  # unknown
            0,  # unknown
            _NO_INDEX,  # INDX record offset
        )
    )
    if len(mobi_header) < _MOBI_HEADER_LENGTH:
        mobi_header.extend(b"\x00" * (_MOBI_HEADER_LENGTH - len(mobi_header)))
    else:
        mobi_header = mobi_header[:_MOBI_HEADER_LENGTH]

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
