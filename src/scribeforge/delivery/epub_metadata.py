"""Safe, bounded EPUB 2/3 OPF metadata and cover extractor (issue #333).

Reads ``META-INF/container.xml`` -> package OPF inside an EPUB ZIP archive to
extract ``dc:title``, ``dc:creator``, ``dc:language``, ``dc:identifier``,
``dc:publisher``, and cover image metadata/bytes for LAN bookshelf scanning and
OPDS 1.2 feeds.

Security & resilience guarantees:
- Rejects XML documents containing ``<!DOCTYPE`` or ``<!ENTITY`` declarations
  before parsing (prevents XXE / Billion Laughs entity expansion).
- Enforces strict uncompressed size limits on ``container.xml`` (64 KiB),
  OPF package documents (512 KiB), and cover images (4 MiB) BOTH before opening
  and during streaming chunked reads (defeats forged-header Zip Bombs).
- Rejects Zip-Slip traversal paths (``..``, encoded ``%2e%2e``, or leading ``/``).
- Gracefully returns ``None`` on malformed, encrypted, or non-EPUB files so
  callers fall back cleanly to the filename.
"""

from __future__ import annotations

import posixpath
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote
from xml.etree import ElementTree

_MAX_CONTAINER_XML_BYTES = 64 * 1024  # 64 KiB
_MAX_OPF_XML_BYTES = 512 * 1024  # 512 KiB
_MAX_COVER_BYTES = 4 * 1024 * 1024  # 4 MiB
_STREAM_CHUNK_BYTES = 64 * 1024  # 64 KiB


@dataclass(frozen=True, slots=True)
class EpubOpfMetadata:
    """Extracted bibliographic & cover metadata from an EPUB OPF package."""

    title: str | None = None
    authors: tuple[str, ...] = ()
    language: str | None = None
    identifier: str | None = None
    publisher: str | None = None
    description: str | None = None
    cover_path: str | None = None
    cover_media_type: str | None = None
    has_cover: bool = False
    opf_path: str = ""

    @property
    def author_display(self) -> str:
        return ", ".join(self.authors)


def _safe_parse_xml(raw_bytes: bytes) -> ElementTree.Element | None:
    """Parse XML bytes only after rejecting DTD / entity declarations."""
    upper_bytes = raw_bytes.upper()
    if b"<!DOCTYPE" in upper_bytes or b"<!ENTITY" in upper_bytes:
        return None
    try:
        return ElementTree.fromstring(raw_bytes)
    except ElementTree.ParseError:
        return None


def _read_bounded_entry(zf: zipfile.ZipFile, member: str, max_bytes: int) -> bytes | None:
    try:
        info = zf.getinfo(member)
    except KeyError:
        return None
    if info.file_size <= 0 or info.file_size > max_bytes:
        return None
    chunks: list[bytes] = []
    total_read = 0
    with zf.open(info, "r") as stream:
        while True:
            remaining = max_bytes - total_read
            chunk = stream.read(min(_STREAM_CHUNK_BYTES, remaining + 1))
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > max_bytes:
                return None
            chunks.append(chunk)
    if total_read <= 0:
        return None
    return b"".join(chunks)


def _resolve_opf_path(zf: zipfile.ZipFile) -> str | None:
    container_bytes = _read_bounded_entry(zf, "META-INF/container.xml", _MAX_CONTAINER_XML_BYTES)
    if container_bytes is None:
        return None
    c_root = _safe_parse_xml(container_bytes)
    if c_root is None:
        return None
    rootfile = c_root.find(".//{*}rootfile")
    if rootfile is None:
        return None
    raw_path = unquote((rootfile.attrib.get("full-path") or "").strip()).replace("\\", "/")
    if not raw_path or raw_path.startswith("/") or ".." in raw_path.split("/"):
        return None
    normalized = posixpath.normpath(raw_path)
    if normalized in (".", "..") or normalized.startswith(("../", "/")):
        return None
    return normalized


def _resolve_cover_entry(
    zf: zipfile.ZipFile,
    opf_root: ElementTree.Element,
    opf_path: str,
) -> tuple[str | None, str | None, bool]:
    cover_id: str | None = None
    for meta in opf_root.findall(".//{*}meta"):
        if (meta.attrib.get("name") or "").strip().lower() == "cover" and meta.attrib.get(
            "content"
        ):
            cover_id = meta.attrib["content"].strip()
            break

    cover_href: str | None = None
    cover_media: str | None = None
    for item in opf_root.findall(".//{*}manifest/{*}item"):
        props = (item.attrib.get("properties") or "").split()
        item_id = (item.attrib.get("id") or "").strip()
        if "cover-image" in props or (cover_id and item_id == cover_id):
            href = unquote((item.attrib.get("href") or "").strip()).replace("\\", "/")
            media = (item.attrib.get("media-type") or "image/jpeg").strip()
            if href and media.startswith("image/"):
                cover_href = href
                cover_media = media
                break

    if not cover_href or cover_href.startswith("/") or ".." in cover_href.split("/"):
        return None, None, False

    opf_dir = posixpath.dirname(opf_path)
    target = posixpath.normpath(posixpath.join(opf_dir, cover_href))
    if target in (".", "..") or target.startswith(("../", "/")):
        return None, None, False
    try:
        info = zf.getinfo(target)
    except KeyError:
        return None, None, False
    if info.file_size <= 0 or info.file_size > _MAX_COVER_BYTES:
        return None, None, False
    return target, cover_media, True


def _clean_text(elem: ElementTree.Element | None) -> str | None:
    if elem is None or not elem.text:
        return None
    cleaned = " ".join(elem.text.split()).strip()
    return cleaned or None


def extract_epub_metadata(epub_path: Path) -> EpubOpfMetadata | None:
    """Extract OPF bibliographic metadata and cover availability from an EPUB file."""
    if epub_path.suffix.lower() != ".epub" or not epub_path.is_file():
        return None
    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            opf_path = _resolve_opf_path(zf)
            if not opf_path:
                return None
            opf_bytes = _read_bounded_entry(zf, opf_path, _MAX_OPF_XML_BYTES)
            if opf_bytes is None:
                return None
            opf_root = _safe_parse_xml(opf_bytes)
            if opf_root is None:
                return None

            title = _clean_text(opf_root.find(".//{*}metadata/{*}title"))
            authors: list[str] = []
            for creator in opf_root.findall(".//{*}metadata/{*}creator"):
                val = _clean_text(creator)
                if val and val not in authors:
                    authors.append(val)
            language = _clean_text(opf_root.find(".//{*}metadata/{*}language"))
            identifier = _clean_text(opf_root.find(".//{*}metadata/{*}identifier"))
            publisher = _clean_text(opf_root.find(".//{*}metadata/{*}publisher"))
            description = _clean_text(opf_root.find(".//{*}metadata/{*}description"))
            cover_path, cover_media, has_cover = _resolve_cover_entry(zf, opf_root, opf_path)

            return EpubOpfMetadata(
                title=title,
                authors=tuple(authors),
                language=language,
                identifier=identifier,
                publisher=publisher,
                description=description,
                cover_path=cover_path,
                cover_media_type=cover_media,
                has_cover=has_cover,
                opf_path=opf_path,
            )
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None


def extract_epub_cover_bytes_safe(epub_path: Path) -> tuple[bytes, str] | None:
    """Safely extract cover image bytes and media-type from an EPUB 2/3 archive."""
    meta = extract_epub_metadata(epub_path)
    if meta is None or not meta.has_cover or not meta.cover_path:
        return None
    try:
        with zipfile.ZipFile(epub_path, "r") as zf:
            data = _read_bounded_entry(zf, meta.cover_path, _MAX_COVER_BYTES)
            if data is None:
                return None
            return data, meta.cover_media_type or "image/jpeg"
    except (OSError, zipfile.BadZipFile, RuntimeError):
        return None
