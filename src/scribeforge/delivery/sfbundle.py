"""Portable single-file ScribeForge book archive (.sfbundle) and self-healing restore (issue #322).

Inspired by PDF-Craft ``.pcex`` archives and Koodo Reader library snapshots, a
``.sfbundle`` is a standard ZIP archive containing:
- ``manifest.json``: schema version ``sfbundle.v1``, book metadata, counts, and
  per-entry SHA-256 checksums.
- ``book/pages.json``: verified accepted pages (text, printed labels, reading
  direction, line roles, and optional normalized line bounding boxes).
- ``book/chapters.json``: verified chapter headings & page anchors.
- ``book/images.json``: verified cover and plate image metadata.
- ``book/colophon.json``: optional personal colophon / Ex-Libris configuration.
- ``assets/<file_name>``: verified cover and plate images with SHA-256 hashes.

Security guarantees:
- Strictly rejects Zip-Slip traversal (``..``, backslashes, or absolute paths).
- Strictly rejects duplicate ZIP member names (prevents entry smuggling).
- Enforces per-entry and total uncompressed size ceilings BOTH before opening
  and during streaming chunked reads (defeats forged-header Zip Bombs).
- Detects missing files, unexpected tampered entries, malformed JSON schemas,
  and SHA-256 mismatches before restoring or re-exporting.
- Uses unique temporary files with ``fsync`` and atomic ``os.replace`` so a
  failed write never corrupts an existing archive.
"""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
import tempfile
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from scribeforge.domain.content import (
    PageImageRole,
    VerifiedBook,
    VerifiedChapter,
    VerifiedImage,
    VerifiedPage,
)
from scribeforge.domain.ocr import BoundingBox, PageDirection
from scribeforge.domain.paragraphs import LineRole

SFBUNDLE_SCHEMA_VERSION = "sfbundle.v1"
_MAX_MANIFEST_BYTES = 2 * 1024 * 1024  # 2 MiB
_MAX_JSON_ENTRY_BYTES = 64 * 1024 * 1024  # 64 MiB
_MAX_ASSET_ENTRY_BYTES = 32 * 1024 * 1024  # 32 MiB
_MAX_TOTAL_UNCOMPRESSED_BYTES = 256 * 1024 * 1024  # 256 MiB
_STREAM_CHUNK_BYTES = 64 * 1024  # 64 KiB streaming read chunk


class BundleIntegrityError(ValueError):
    """Raised when a ``.sfbundle`` archive fails structural or checksum verification."""


@dataclass(frozen=True, slots=True)
class BundleMetadata:
    """Portable bibliographic & archive metadata persisted in ``manifest.json``."""

    title: str
    author: str = ""
    language: str = "zh-CN"
    subtitle: str = ""
    publisher: str = ""
    isbn: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, str]:
        return {
            "title": self.title,
            "author": self.author,
            "language": self.language,
            "subtitle": self.subtitle,
            "publisher": self.publisher,
            "isbn": self.isbn,
            "notes": self.notes,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> BundleMetadata:
        return cls(
            title=str(raw.get("title") or "").strip() or "Untitled",
            author=str(raw.get("author") or "").strip(),
            language=str(raw.get("language") or "zh-CN").strip() or "zh-CN",
            subtitle=str(raw.get("subtitle") or "").strip(),
            publisher=str(raw.get("publisher") or "").strip(),
            isbn=str(raw.get("isbn") or "").strip(),
            notes=str(raw.get("notes") or "").strip(),
        )


@dataclass(frozen=True, slots=True)
class BundleExportReport:
    """Summary returned after exporting a ``.sfbundle`` archive."""

    output_path: Path
    schema_version: str
    book_title: str
    page_count: int
    chapter_count: int
    image_count: int
    archive_bytes: int
    archive_sha256: str
    entry_checksums: dict[str, str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_path": str(self.output_path),
            "schema_version": self.schema_version,
            "book_title": self.book_title,
            "page_count": self.page_count,
            "chapter_count": self.chapter_count,
            "image_count": self.image_count,
            "archive_bytes": self.archive_bytes,
            "archive_sha256": self.archive_sha256,
            "entry_count": len(self.entry_checksums),
        }


@dataclass(frozen=True, slots=True)
class BundleVerificationReport:
    """Detailed verification result for a ``.sfbundle`` archive."""

    bundle_path: Path
    valid: bool
    schema_version: str
    metadata: BundleMetadata | None
    page_count: int
    chapter_count: int
    image_count: int
    verified_entries: int
    errors: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "bundle_path": str(self.bundle_path),
            "valid": self.valid,
            "schema_version": self.schema_version,
            "metadata": self.metadata.to_dict() if self.metadata is not None else None,
            "page_count": self.page_count,
            "chapter_count": self.chapter_count,
            "image_count": self.image_count,
            "verified_entries": self.verified_entries,
            "errors": list(self.errors),
        }


@dataclass(frozen=True, slots=True)
class RestoredBundle:
    """In-memory lossless reconstruction of a verified book from ``.sfbundle``."""

    metadata: BundleMetadata
    book: VerifiedBook
    colophon: dict[str, Any] | None
    created_at: str
    schema_version: str


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _validate_archive_member_path(name: str) -> str:
    if not name or "\\" in name or name.startswith("/") or "\x00" in name:
        raise BundleIntegrityError(f"unsafe archive member path: {name!r}")
    normalized = posixpath.normpath(name)
    if normalized in (".", "..") or normalized.startswith(("../", "/")):
        raise BundleIntegrityError(f"archive path traversal rejected: {name!r}")
    if normalized != name:
        raise BundleIntegrityError(f"non-canonical archive member path: {name!r}")
    return normalized


def _validate_zip_structure(
    zf: zipfile.ZipFile,
    *,
    max_total_bytes: int = _MAX_TOTAL_UNCOMPRESSED_BYTES,
) -> list[str]:
    """Validate all member paths, reject duplicate entries, and enforce header size ceiling."""
    seen: set[str] = set()
    names: list[str] = []
    total_uncompressed = 0
    for info in zf.infolist():
        member = _validate_archive_member_path(info.filename)
        if member in seen:
            raise BundleIntegrityError(f"duplicate archive entry detected: {member!r}")
        seen.add(member)
        names.append(member)
        if info.file_size < 0:
            raise BundleIntegrityError(f"invalid negative size for entry {member!r}")
        total_uncompressed += info.file_size
        if total_uncompressed > max_total_bytes:
            raise BundleIntegrityError(
                f"total uncompressed archive size exceeds {max_total_bytes} bytes"
            )
    return names


def _read_bounded_zip_entry(
    zf: zipfile.ZipFile,
    name: str,
    max_bytes: int,
    *,
    budget_remaining: list[int] | None = None,
) -> bytes:
    """Stream-read a ZIP entry with strict pre-read AND live decompression size enforcement.

    Checks ``info.file_size`` before opening, then reads in 64 KiB chunks so a
    malicious archive with a forged small central-directory header cannot force
    unbounded memory allocation.
    """
    info = zf.getinfo(name)
    effective_limit = max_bytes
    if budget_remaining is not None:
        effective_limit = min(effective_limit, budget_remaining[0])
    if info.file_size > effective_limit:
        raise BundleIntegrityError(
            f"archive member {name!r} exceeds size limit ({info.file_size} > {effective_limit} bytes)"
        )

    chunks: list[bytes] = []
    total_read = 0
    with zf.open(info, "r") as stream:
        while True:
            remaining = effective_limit - total_read
            chunk = stream.read(min(_STREAM_CHUNK_BYTES, remaining + 1))
            if not chunk:
                break
            total_read += len(chunk)
            if total_read > effective_limit:
                raise BundleIntegrityError(
                    f"decompressed member {name!r} exceeds size limit (> {effective_limit} bytes)"
                )
            chunks.append(chunk)

    if budget_remaining is not None:
        budget_remaining[0] -= total_read
    return b"".join(chunks)


def _serialize_page(page: VerifiedPage) -> dict[str, Any]:
    boxes: list[dict[str, float] | None] = []
    if page.line_boxes:
        for box in page.line_boxes:
            if box is None:
                boxes.append(None)
            else:
                boxes.append(
                    {
                        "x": box.x,
                        "y": box.y,
                        "width": box.width,
                        "height": box.height,
                    }
                )
    return {
        "page_index": page.page_index,
        "printed_label": page.printed_label,
        "direction": page.direction.value,
        "lines": list(page.lines),
        "line_roles": [r.value for r in page.line_roles] if page.line_roles else [],
        "line_boxes": boxes,
    }


def _deserialize_page(raw: dict[str, Any]) -> VerifiedPage:
    if not isinstance(raw, dict):
        raise BundleIntegrityError("page entry must be a JSON object")
    lines = tuple(str(line) for line in raw.get("lines", ()))
    raw_roles = raw.get("line_roles") or []
    roles = tuple(LineRole(str(r)) for r in raw_roles) if raw_roles else ()
    raw_boxes = raw.get("line_boxes") or []
    boxes: tuple[BoundingBox | None, ...] = ()
    if raw_boxes:
        parsed_boxes: list[BoundingBox | None] = []
        for item in raw_boxes:
            if item is None:
                parsed_boxes.append(None)
            else:
                parsed_boxes.append(
                    BoundingBox(
                        x=float(item["x"]),
                        y=float(item["y"]),
                        width=float(item["width"]),
                        height=float(item["height"]),
                    )
                )
        boxes = tuple(parsed_boxes)
    direction_raw = str(raw.get("direction") or PageDirection.HORIZONTAL_LR.value)
    return VerifiedPage(
        page_index=int(raw["page_index"]),
        lines=lines,
        printed_label=str(raw.get("printed_label") or ""),
        direction=PageDirection(direction_raw),
        line_boxes=boxes,
        line_roles=roles,
    )


def _serialize_chapter(chapter: VerifiedChapter) -> dict[str, Any]:
    return {
        "title": chapter.title,
        "level": chapter.level,
        "page_index": chapter.page_index,
        "printed_page": chapter.printed_page,
    }


def _deserialize_chapter(raw: dict[str, Any]) -> VerifiedChapter:
    if not isinstance(raw, dict):
        raise BundleIntegrityError("chapter entry must be a JSON object")
    return VerifiedChapter(
        title=str(raw["title"]),
        level=int(raw.get("level", 1)),
        page_index=int(raw["page_index"]),
        printed_page=str(raw.get("printed_page") or ""),
    )


def _canonical_json_bytes(payload: Any) -> bytes:
    return (json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode(
        "utf-8"
    )


def export_sfbundle(
    book: VerifiedBook,
    output_path: Path,
    *,
    metadata: BundleMetadata | None = None,
    colophon: dict[str, Any] | None = None,
    created_at: datetime | None = None,
) -> BundleExportReport:
    """Export a ``VerifiedBook`` into a checksum-verified portable ``.sfbundle`` ZIP."""
    meta = metadata or BundleMetadata(title=book.title)
    timestamp = (created_at or datetime.now(timezone.utc)).isoformat()

    entries: dict[str, bytes] = {}
    pages_payload = {
        "schema_version": SFBUNDLE_SCHEMA_VERSION,
        "pages": [_serialize_page(p) for p in book.pages],
    }
    entries["book/pages.json"] = _canonical_json_bytes(pages_payload)

    chapters_payload = {
        "schema_version": SFBUNDLE_SCHEMA_VERSION,
        "chapters": [_serialize_chapter(c) for c in book.chapters],
    }
    entries["book/chapters.json"] = _canonical_json_bytes(chapters_payload)

    image_index: list[dict[str, Any]] = []
    for img in book.images:
        asset_member = f"assets/{img.file_name}"
        _validate_archive_member_path(asset_member)
        entries[asset_member] = img.data
        image_index.append(
            {
                "page_index": img.page_index,
                "file_name": img.file_name,
                "member_path": asset_member,
                "media_type": img.media_type,
                "role": img.role.value,
                "sha256": img.sha256,
                "alt": img.alt,
                "caption": img.caption,
            }
        )
    entries["book/images.json"] = _canonical_json_bytes(
        {"schema_version": SFBUNDLE_SCHEMA_VERSION, "images": image_index}
    )

    if colophon is not None:
        entries["book/colophon.json"] = _canonical_json_bytes(colophon)

    checksums = {name: _sha256_bytes(data) for name, data in sorted(entries.items())}
    manifest = {
        "schema_version": SFBUNDLE_SCHEMA_VERSION,
        "created_at": timestamp,
        "metadata": meta.to_dict(),
        "counts": {
            "pages": len(book.pages),
            "chapters": len(book.chapters),
            "images": len(book.images),
        },
        "has_colophon": colophon is not None,
        "checksums": checksums,
    }
    manifest_bytes = _canonical_json_bytes(manifest)

    target = output_path.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_fd, tmp_name = tempfile.mkstemp(
        dir=str(target.parent),
        prefix=f".{target.name}.",
        suffix=".tmp",
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(tmp_fd, "wb") as raw_fh:
            with zipfile.ZipFile(raw_fh, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", manifest_bytes)
                for name, data in sorted(entries.items()):
                    zf.writestr(name, data)
            raw_fh.flush()
            os.fsync(raw_fh.fileno())
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise

    archive_bytes = target.read_bytes()
    return BundleExportReport(
        output_path=target,
        schema_version=SFBUNDLE_SCHEMA_VERSION,
        book_title=meta.title,
        page_count=len(book.pages),
        chapter_count=len(book.chapters),
        image_count=len(book.images),
        archive_bytes=len(archive_bytes),
        archive_sha256=_sha256_bytes(archive_bytes),
        entry_checksums=checksums,
    )


def verify_sfbundle(
    bundle_path: Path,
    *,
    max_total_bytes: int = _MAX_TOTAL_UNCOMPRESSED_BYTES,
    max_entry_bytes: int | None = None,
) -> BundleVerificationReport:
    """Verify structural safety, manifest schema, JSON validity, and SHA-256 checksums."""
    resolved = bundle_path.resolve()
    errors: list[str] = []
    if not resolved.is_file():
        return BundleVerificationReport(
            bundle_path=resolved,
            valid=False,
            schema_version="",
            metadata=None,
            page_count=0,
            chapter_count=0,
            image_count=0,
            verified_entries=0,
            errors=(f"bundle file not found: {resolved}",),
        )

    schema_version = ""
    metadata: BundleMetadata | None = None
    page_count = 0
    chapter_count = 0
    image_count = 0
    verified_entries = 0

    try:
        with zipfile.ZipFile(resolved, "r") as zf:
            names = _validate_zip_structure(zf, max_total_bytes=max_total_bytes)
            budget = [max_total_bytes]

            if "manifest.json" not in names:
                raise BundleIntegrityError("missing required manifest.json")
            manifest_limit = (
                min(_MAX_MANIFEST_BYTES, max_entry_bytes)
                if max_entry_bytes is not None
                else _MAX_MANIFEST_BYTES
            )
            manifest_raw = json.loads(
                _read_bounded_zip_entry(
                    zf, "manifest.json", manifest_limit, budget_remaining=budget
                ).decode("utf-8")
            )
            if not isinstance(manifest_raw, dict):
                raise BundleIntegrityError("manifest.json must be a JSON object")

            schema_version = str(manifest_raw.get("schema_version") or "")
            if schema_version != SFBUNDLE_SCHEMA_VERSION:
                errors.append(f"unsupported schema_version: {schema_version!r}")

            raw_meta = manifest_raw.get("metadata")
            if isinstance(raw_meta, dict):
                metadata = BundleMetadata.from_dict(raw_meta)
            else:
                errors.append("manifest.json missing metadata object")

            counts = manifest_raw.get("counts")
            if not isinstance(counts, dict):
                errors.append("manifest.json missing counts object")
            else:
                try:
                    page_count = int(counts.get("pages", 0))
                    chapter_count = int(counts.get("chapters", 0))
                    image_count = int(counts.get("images", 0))
                    if page_count < 0 or chapter_count < 0 or image_count < 0:
                        errors.append("manifest.json counts must be non-negative")
                except (TypeError, ValueError):
                    errors.append("manifest.json counts must contain valid integers")

            checksums = manifest_raw.get("checksums")
            if not isinstance(checksums, dict) or not checksums:
                errors.append("manifest.json missing checksums map")
            else:
                required_json = ("book/pages.json", "book/chapters.json", "book/images.json")
                for req in required_json:
                    if req not in checksums:
                        errors.append(f"manifest.json checksums missing required entry: {req}")

                expected_members = set(checksums.keys()) | {"manifest.json"}
                actual_members = set(names)
                missing = sorted(expected_members - actual_members)
                extra = sorted(actual_members - expected_members)
                for m in missing:
                    errors.append(f"missing archive entry listed in manifest: {m}")
                for e in extra:
                    errors.append(f"unexpected unlisted archive entry (possible tampering): {e}")

                for member, expected_hash in sorted(checksums.items()):
                    if member not in actual_members:
                        continue
                    base_limit = (
                        _MAX_ASSET_ENTRY_BYTES
                        if member.startswith("assets/")
                        else _MAX_JSON_ENTRY_BYTES
                    )
                    limit = (
                        min(base_limit, max_entry_bytes)
                        if max_entry_bytes is not None
                        else base_limit
                    )
                    data = _read_bounded_zip_entry(zf, member, limit, budget_remaining=budget)
                    actual_hash = _sha256_bytes(data)
                    if actual_hash != str(expected_hash):
                        errors.append(
                            f"SHA-256 mismatch for {member}: expected {str(expected_hash)[:12]}, "
                            f"got {actual_hash[:12]}"
                        )
                        continue
                    # Validate JSON payload syntax for core JSON members
                    if member.endswith(".json"):
                        try:
                            parsed_member = json.loads(data.decode("utf-8"))
                        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                            errors.append(f"corrupted JSON in {member}: {exc}")
                            continue
                        if not isinstance(parsed_member, dict):
                            errors.append(f"{member} must contain a JSON object")
                            continue
                    verified_entries += 1
    except (zipfile.BadZipFile, OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        errors.append(f"archive read error: {exc}")
    except BundleIntegrityError as exc:
        errors.append(str(exc))

    return BundleVerificationReport(
        bundle_path=resolved,
        valid=len(errors) == 0,
        schema_version=schema_version,
        metadata=metadata,
        page_count=page_count,
        chapter_count=chapter_count,
        image_count=image_count,
        verified_entries=verified_entries,
        errors=tuple(errors),
    )


def restore_sfbundle(bundle_path: Path, *, verify_checksums: bool = True) -> RestoredBundle:
    """Restore a ``VerifiedBook``, metadata, and optional colophon from a ``.sfbundle``."""
    resolved = bundle_path.resolve()
    if verify_checksums:
        report = verify_sfbundle(resolved)
        if not report.valid:
            raise BundleIntegrityError(
                f"sfbundle integrity check failed ({len(report.errors)} error(s)): "
                + "; ".join(report.errors[:5])
            )

    try:
        with zipfile.ZipFile(resolved, "r") as zf:
            names = _validate_zip_structure(zf)
            budget = [_MAX_TOTAL_UNCOMPRESSED_BYTES]

            manifest = json.loads(
                _read_bounded_zip_entry(
                    zf, "manifest.json", _MAX_MANIFEST_BYTES, budget_remaining=budget
                ).decode("utf-8")
            )
            if not isinstance(manifest, dict) or not isinstance(manifest.get("metadata"), dict):
                raise BundleIntegrityError("manifest.json missing valid metadata object")
            metadata = BundleMetadata.from_dict(manifest["metadata"])

            pages_doc = json.loads(
                _read_bounded_zip_entry(
                    zf, "book/pages.json", _MAX_JSON_ENTRY_BYTES, budget_remaining=budget
                ).decode("utf-8")
            )
            chapters_doc = json.loads(
                _read_bounded_zip_entry(
                    zf, "book/chapters.json", _MAX_JSON_ENTRY_BYTES, budget_remaining=budget
                ).decode("utf-8")
            )
            images_doc = json.loads(
                _read_bounded_zip_entry(
                    zf, "book/images.json", _MAX_JSON_ENTRY_BYTES, budget_remaining=budget
                ).decode("utf-8")
            )

            pages = tuple(_deserialize_page(p) for p in pages_doc.get("pages", ()))
            chapters = tuple(_deserialize_chapter(c) for c in chapters_doc.get("chapters", ()))

            restored_images: list[VerifiedImage] = []
            for item in images_doc.get("images", ()):
                member_path = _validate_archive_member_path(str(item["member_path"]))
                data = _read_bounded_zip_entry(
                    zf, member_path, _MAX_ASSET_ENTRY_BYTES, budget_remaining=budget
                )
                expected_img_sha = str(item["sha256"])
                if verify_checksums and _sha256_bytes(data) != expected_img_sha:
                    raise BundleIntegrityError(
                        f"image SHA-256 mismatch for {member_path!r}: expected {expected_img_sha[:12]}"
                    )
                restored_images.append(
                    VerifiedImage(
                        page_index=int(item["page_index"]),
                        file_name=str(item["file_name"]),
                        media_type=str(item["media_type"]),
                        role=PageImageRole(str(item["role"])),
                        sha256=expected_img_sha,
                        data=data,
                        alt=str(item.get("alt") or ""),
                        caption=str(item.get("caption") or ""),
                    )
                )

            colophon: dict[str, Any] | None = None
            if "book/colophon.json" in names:
                colophon_raw = json.loads(
                    _read_bounded_zip_entry(
                        zf, "book/colophon.json", _MAX_MANIFEST_BYTES, budget_remaining=budget
                    ).decode("utf-8")
                )
                if not isinstance(colophon_raw, dict):
                    raise BundleIntegrityError("book/colophon.json must be a JSON object")
                colophon = colophon_raw

        book = VerifiedBook(
            title=metadata.title,
            pages=pages,
            chapters=chapters,
            images=tuple(restored_images),
        )
    except BundleIntegrityError:
        raise
    except (
        zipfile.BadZipFile,
        KeyError,
        ValueError,
        TypeError,
        json.JSONDecodeError,
        UnicodeDecodeError,
    ) as exc:
        raise BundleIntegrityError(f"failed to restore sfbundle: {exc}") from exc

    return RestoredBundle(
        metadata=metadata,
        book=book,
        colophon=colophon,
        created_at=str(manifest.get("created_at") or ""),
        schema_version=str(manifest.get("schema_version") or SFBUNDLE_SCHEMA_VERSION),
    )
