from __future__ import annotations

import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from scribeforge.domain.content import VerifiedBook, VerifiedImage, VerifiedInlineFigure
from scribeforge.domain.export_normalization import NormalizationPolicy

XML_DECL = '<?xml version="1.0" encoding="UTF-8"?>'
#: Directory inside an EPUB package that holds the page rasters. Both the writer
#: and the integrity check read the convention from here, so they cannot drift.
IMAGES_DIR = "images"
#: The single mimetype payload every EPUB starts with; both exporters must use it.
MIMETYPE = "application/epub+zip"
_CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"


def container_xml() -> str:
    """The one `META-INF/container.xml` body shared by every EPUB exporter.

    Trusted and candidate exports must produce byte-identical container
    documents; keeping the string in one place makes drift impossible (#72).
    """

    return (
        XML_DECL
        + "\n"
        + f'<container version="1.0" xmlns="{_CONTAINER_NS}">'
        + "<rootfiles>"
        + '<rootfile full-path="OEBPS/content.opf" '
        + 'media-type="application/oebps-package+xml"/>'
        + "</rootfiles></container>\n"
    )


# Fixed DOS epoch so two exports with the same inputs produce identical bytes.
ZIP_DATE = (1980, 1, 1, 0, 0, 0)
_LANGUAGE_TAG = re.compile(r"^[A-Za-z]{2,8}(-[A-Za-z0-9]{1,8})*$")
# XML 1.0 forbids most C0 controls and lone surrogates. Writing them would emit an
# archive that no reader can parse, so the exporters reject them instead of
# silently dropping characters from the source text.
_XML_INVALID = re.compile(r"[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def epub_image_name(image: VerifiedImage | VerifiedInlineFigure) -> str:
    """Archive path of one embedded raster, relative to the package root."""

    return f"OEBPS/{IMAGES_DIR}/{image.file_name}"


def format_modified(modified: datetime) -> str:
    """Render a timezone-aware timestamp as a W3CDTF timezone.utc string."""

    if modified.tzinfo is None:
        raise ValueError("modified time must be timezone-aware")
    return modified.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_language(language: str) -> str:
    """Reject language tags that could break out of an XML attribute."""

    if not _LANGUAGE_TAG.match(language):
        raise ValueError(f"invalid language tag: {language!r}")
    return language


def require_xml_text(value: str, *, context: str) -> str:
    """Reject characters XML 1.0 cannot represent instead of corrupting the export."""

    match = _XML_INVALID.search(value)
    if match is not None:
        raise ValueError(
            f"{context} contains a character XML cannot represent: U+{ord(match.group()):04X}"
        )
    return value


def validate_identifier(identifier: str) -> str:
    if not identifier.strip():
        raise ValueError("export identifier must not be empty")
    return require_xml_text(identifier, context="identifier")


def validate_normalization_policy(policy: str) -> str:
    """Restrict package metadata to the three auditable export policies."""

    return NormalizationPolicy(policy).value


def validate_book_text(book: VerifiedBook, *, author: str | None) -> None:
    """Check every string the export will encode, naming the offending source line."""

    require_xml_text(book.title, context="book title")
    for image in book.images:
        require_xml_text(image.alt, context=f"page {image.page_index} image caption")
    for figure in book.inline_figures:
        require_xml_text(figure.alt, context=f"page {figure.page_index} inline figure alt")
        require_xml_text(figure.caption, context=f"page {figure.page_index} inline figure caption")
    if author is not None:
        require_xml_text(author, context="author")
    for page in book.pages:
        for line_index, line in enumerate(page.lines):
            require_xml_text(line, context=f"page {page.page_index} line {line_index}")


def write_zip_entry(archive: zipfile.ZipFile, name: str, text: str, compression: int) -> None:
    """Write one UTF-8 entry with a fixed timestamp for reproducible archives."""

    write_zip_bytes(archive, name, text.encode("utf-8"), compression)


def write_zip_bytes(archive: zipfile.ZipFile, name: str, data: bytes, compression: int) -> None:
    """Write one binary entry with the same fixed timestamp as text entries.

    Page rasters go through here: an image must be byte-identical to the evidence
    it came from, so nothing about it may be re-encoded on the way in.
    """

    info = zipfile.ZipInfo(name, date_time=ZIP_DATE)
    info.compress_type = compression
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def write_atomic(path: Path, data: bytes) -> Path:
    """Replace the destination atomically so an interrupted write leaves no torn file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _is_ascii_alnum(ch: str) -> bool:
    return ch.isascii() and ch.isalnum()


def _parse_inline_italic_spans(text: str) -> list[tuple[bool, str]]:
    """Tokenize ``text`` into ``(is_italic, segment)`` spans deterministically.

    Rules designed to preserve math expressions, Markdown code spans, lone
    asterisks, and consecutive asterisks without corrupting source text:
    - Backtick code spans (`` `...` `` or ```` ``...`` ````) are emitted verbatim.
    - Consecutive asterisks (``**``, ``***``, ...) are emitted verbatim.
    - An opening ``*`` must not be followed by whitespace/newline and must not
      immediately follow an ASCII alphanumeric (blocks ``2*3 + 4*5``, ``a*b*c``).
    - A closing ``*`` must be on the same line, must not follow whitespace, must
      not be part of ``**``, and must not immediately precede an ASCII alphanumeric.
    - Unclosed ``*`` is emitted literally.
    """

    spans: list[tuple[bool, str]] = []
    buf: list[str] = []
    n = len(text)
    i = 0

    def flush() -> None:
        if buf:
            spans.append((False, "".join(buf)))
            buf.clear()

    while i < n:
        ch = text[i]
        # 1. Backtick inline code span: pass through verbatim.
        if ch == "`":
            tick_end = i
            while tick_end < n and text[tick_end] == "`":
                tick_end += 1
            ticks = text[i:tick_end]
            close_idx = text.find(ticks, tick_end)
            if close_idx != -1 and "\n" not in text[tick_end:close_idx]:
                buf.append(text[i : close_idx + len(ticks)])
                i = close_idx + len(ticks)
                continue
            buf.append(ticks)
            i = tick_end
            continue

        # 2. Asterisks: handle runs >= 2 literally; single '*' may open italic.
        if ch == "*":
            star_end = i
            while star_end < n and text[star_end] == "*":
                star_end += 1
            if star_end - i > 1:
                buf.append(text[i:star_end])
                i = star_end
                continue

            prev_ch = text[i - 1] if i > 0 else ""
            next_ch = text[i + 1] if i + 1 < n else ""
            if (
                not next_ch
                or next_ch.isspace()
                or next_ch == "*"
                or (prev_ch and _is_ascii_alnum(prev_ch))
            ):
                buf.append("*")
                i += 1
                continue

            # Search forward on the same line for a valid closing single '*'.
            j = i + 1
            close_pos = -1
            while j < n and text[j] != "\n":
                if text[j] == "`":
                    # Do not close an italic span across a backtick code span.
                    t_end = j
                    while t_end < n and text[t_end] == "`":
                        t_end += 1
                    t_close = text.find(text[j:t_end], t_end)
                    if t_close != -1 and "\n" not in text[t_end:t_close]:
                        j = t_close + (t_end - j)
                        continue
                    j = t_end
                    continue
                if text[j] == "*":
                    s_end = j
                    while s_end < n and text[s_end] == "*":
                        s_end += 1
                    if s_end - j > 1:
                        j = s_end
                        continue
                    before_close = text[j - 1]
                    after_close = text[j + 1] if j + 1 < n else ""
                    if not before_close.isspace() and not (
                        after_close and _is_ascii_alnum(after_close)
                    ):
                        close_pos = j
                        break
                j += 1

            if close_pos != -1:
                inner = text[i + 1 : close_pos]
                if inner:
                    flush()
                    spans.append((True, inner))
                    i = close_pos + 1
                    continue
            buf.append("*")
            i += 1
            continue

        buf.append(ch)
        i += 1

    flush()
    return spans


def render_inline_markup(text: str, *, em_tag: str = "em") -> str:
    """Escape XML text and convert unambiguous paired ``*italic*`` spans.

    Leaves lone asterisks (e.g. footnote markers ``*注``), math expressions
    (``2 * 3 = 6 * 4``, ``2*3 + 4*5``), consecutive asterisks (``**``), and
    backtick code spans (`` `*code*` ``) untouched while rendering paired
    emphasis spans as ``<em>...</em>`` (or ``<emphasis>...</emphasis>`` for FB2).
    """

    from xml.sax.saxutils import escape

    parts: list[str] = []
    for is_italic, segment in _parse_inline_italic_spans(text):
        if is_italic:
            parts.append(f"<{em_tag}>{escape(segment)}</{em_tag}>")
        else:
            parts.append(escape(segment))
    return "".join(parts)


def strip_inline_emphasis(text: str) -> str:
    """Strip paired ``*italic*`` markers to match rendered inline plain text."""

    return "".join(segment for _is_italic, segment in _parse_inline_italic_spans(text))
