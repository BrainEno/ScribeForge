"""Commercial publishing release bundle manifest, checksums & ONIX 3.0 generator.

Produces distribution-ready metadata and verifiable artifact manifests:
1. Computes SHA-256 checksums and byte sizes for each exported artifact
   (EPUB 3, MOBI/AZW3, Print PDF, HTML5, Markdown, DOCX).
2. Generates a standards-compliant ONIX 3.0 XML product record snippet for
   bookstores and aggregators (Apple Books, Kobo, IngramSpark, OverDrive).
3. Generates a human-readable release manifest Markdown & JSON package.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any
from xml.sax.saxutils import escape as xml_escape


class ArtifactFormat(str, Enum):
    """Supported commercial book output formats."""

    EPUB3 = "epub3"
    MOBI = "mobi"
    PDF_PRINT = "pdf_print"
    HTML5 = "html5"
    MARKDOWN = "markdown"
    DOCX = "docx"


@dataclass(frozen=True, slots=True)
class ReleaseArtifact:
    """Single exported deliverable included in a commercial release bundle."""

    format_kind: ArtifactFormat
    filename: str
    byte_size: int
    sha256: str
    target_stores: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class BookReleaseMetadata:
    """Bibliographic & commercial distribution metadata for a book release."""

    title: str
    subtitle: str
    authors: tuple[str, ...]
    publisher: str
    language_iso639: str  # e.g. "zh", "en"
    isbn13: str
    edition_statement: str = "1st Digital Edition"
    publication_date_yyyymmdd: str = "20261223"
    bisac_subject_code: str = "LIT000000"
    description: str = ""


@dataclass(frozen=True, slots=True)
class ReleaseBundleManifest:
    """Complete verifiable commercial release package."""

    metadata: BookReleaseMetadata
    artifacts: tuple[ReleaseArtifact, ...]
    bundle_sha256: str
    preflight_score: float
    qa_certificate_sha256: str

    def to_json(self) -> str:
        return json.dumps(
            {
                "title": self.metadata.title,
                "subtitle": self.metadata.subtitle,
                "authors": list(self.metadata.authors),
                "publisher": self.metadata.publisher,
                "language": self.metadata.language_iso639,
                "isbn13": self.metadata.isbn13,
                "edition": self.metadata.edition_statement,
                "publication_date": self.metadata.publication_date_yyyymmdd,
                "preflight_score": self.preflight_score,
                "qa_certificate_sha256": self.qa_certificate_sha256,
                "bundle_sha256": self.bundle_sha256,
                "artifacts": [
                    {
                        "format": a.format_kind.value,
                        "filename": a.filename,
                        "byte_size": a.byte_size,
                        "sha256": a.sha256,
                        "target_stores": list(a.target_stores),
                    }
                    for a in self.artifacts
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

    def to_markdown(self) -> str:
        lines = [
            f"# 商业发行包清单 — {self.metadata.title}",
            "",
            f"- 作者: {', '.join(self.metadata.authors) or '佚名'}",
            f"- 出版方: {self.metadata.publisher}",
            f"- ISBN-13: `{self.metadata.isbn13}`",
            f"- 预检得分: {self.preflight_score:.1f}/100",
            f"- 发行包总校验和: `{self.bundle_sha256[:16]}...`",
            "",
            "## 交付文件明细",
            "",
            "| 格式 | 文件名 | 大小 (Bytes) | SHA-256 (前12位) | 适用渠道 |",
            "| --- | --- | ---: | --- | --- |",
        ]
        for art in self.artifacts:
            stores = ", ".join(art.target_stores) or "通用"
            lines.append(
                f"| {art.format_kind.value} | `{art.filename}` | {art.byte_size} | "
                f"`{art.sha256[:12]}` | {stores} |"
            )
        return "\n".join(lines)


def hash_bytes_artifact(
    *,
    format_kind: ArtifactFormat,
    filename: str,
    payload: bytes,
    target_stores: Sequence[str] = (),
) -> ReleaseArtifact:
    """Create a ``ReleaseArtifact`` with exact byte size and SHA-256 digest."""
    return ReleaseArtifact(
        format_kind=format_kind,
        filename=filename,
        byte_size=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        target_stores=tuple(target_stores),
    )


def build_release_bundle_manifest(
    *,
    metadata: BookReleaseMetadata,
    artifacts: Sequence[ReleaseArtifact],
    preflight_score: float,
    qa_certificate_sha256: str,
) -> ReleaseBundleManifest:
    """Assemble a verifiable ``ReleaseBundleManifest`` with deterministic bundle digest."""
    ordered = tuple(sorted(artifacts, key=lambda a: (a.format_kind.value, a.filename)))
    hasher = hashlib.sha256()
    hasher.update(metadata.isbn13.encode("utf-8"))
    hasher.update(qa_certificate_sha256.encode("utf-8"))
    for art in ordered:
        hasher.update(f"{art.format_kind.value}:{art.filename}:{art.sha256}\n".encode())
    return ReleaseBundleManifest(
        metadata=metadata,
        artifacts=ordered,
        bundle_sha256=hasher.hexdigest(),
        preflight_score=preflight_score,
        qa_certificate_sha256=qa_certificate_sha256,
    )


def generate_onix3_xml(metadata: BookReleaseMetadata) -> str:
    """Generate a clean ONIX 3.0 XML product metadata record for book distribution."""
    title_xml = xml_escape(metadata.title)
    subtitle_xml = xml_escape(metadata.subtitle)
    publisher_xml = xml_escape(metadata.publisher)
    isbn_xml = xml_escape(metadata.isbn13.replace("-", ""))
    lang_xml = xml_escape(metadata.language_iso639)
    desc_xml = xml_escape(metadata.description or metadata.title)

    contributors: list[str] = []
    for idx, author in enumerate(metadata.authors or ("Anonymous",), start=1):
        contributors.append(
            "      <Contributor>\n"
            f"        <SequenceNumber>{idx}</SequenceNumber>\n"
            "        <ContributorRole>A01</ContributorRole>\n"
            f"        <PersonName>{xml_escape(author)}</PersonName>\n"
            "      </Contributor>"
        )
    contributors_block = "\n".join(contributors)
    subtitle_tag = f"\n          <Subtitle>{subtitle_xml}</Subtitle>" if subtitle_xml else ""

    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<ONIXMessage release="3.0">\n'
        "  <Header><Sender><SenderName>ScribeForge Publishing</SenderName></Sender><SentDateTime>20260101T0000Z</SentDateTime></Header>\n"
        "  <Product>\n"
        f"    <RecordReference>scribeforge.{isbn_xml}</RecordReference>\n"
        "    <NotificationType>03</NotificationType>\n"
        "    <ProductIdentifier>\n"
        "      <ProductIDType>15</ProductIDType>\n"
        f"      <IDValue>{isbn_xml}</IDValue>\n"
        "    </ProductIdentifier>\n"
        "    <DescriptiveDetail>\n"
        "      <ProductComposition>00</ProductComposition>\n"
        "      <ProductForm>ED</ProductForm>\n"
        "      <TitleDetail>\n"
        "        <TitleType>01</TitleType>\n"
        "        <TitleElement>\n"
        "          <TitleElementLevel>01</TitleElementLevel>\n"
        f"          <TitleText>{title_xml}</TitleText>{subtitle_tag}\n"
        "        </TitleElement>\n"
        "      </TitleDetail>\n"
        f"{contributors_block}\n"
        "      <Language>\n"
        "        <LanguageRole>01</LanguageRole>\n"
        f"        <LanguageCode>{lang_xml}</LanguageCode>\n"
        "      </Language>\n"
        "      <Subject>\n"
        "        <SubjectSchemeIdentifier>10</SubjectSchemeIdentifier>\n"
        f"        <SubjectCode>{xml_escape(metadata.bisac_subject_code)}</SubjectCode>\n"
        "      </Subject>\n"
        "    </DescriptiveDetail>\n"
        "    <CollateralDetail>\n"
        "      <TextContent>\n"
        "        <TextType>03</TextType>\n"
        "        <ContentAudience>00</ContentAudience>\n"
        f"        <Text>{desc_xml}</Text>\n"
        "      </TextContent>\n"
        "    </CollateralDetail>\n"
        "    <PublishingDetail>\n"
        "      <Publisher>\n"
        "        <PublishingRole>01</PublishingRole>\n"
        f"        <PublisherName>{publisher_xml}</PublisherName>\n"
        "      </Publisher>\n"
        "      <PublishingDate>\n"
        "        <PublishingDateRole>01</PublishingDateRole>\n"
        f"        <Date>{xml_escape(metadata.publication_date_yyyymmdd)}</Date>\n"
        "      </PublishingDate>\n"
        "    </PublishingDetail>\n"
        "  </Product>\n"
        "</ONIXMessage>\n"
    )


# ---------------------------------------------------------------------------
# Stage 5: Commercial Publishing Strict Validation & On-Disk Release Integrity
# ---------------------------------------------------------------------------

import json as _json
import xml.etree.ElementTree as _ET
from datetime import date as _date
from pathlib import Path as _Path

IMPLEMENTED_RELEASE_FORMATS: frozenset[ArtifactFormat] = frozenset(
    {
        ArtifactFormat.EPUB3,
        ArtifactFormat.MOBI,
        ArtifactFormat.PDF_PRINT,
        ArtifactFormat.HTML5,
        ArtifactFormat.MARKDOWN,
        ArtifactFormat.DOCX,
    }
)

_VALID_ISO639_CODES: frozenset[str] = frozenset(
    {
        "zh",
        "en",
        "ja",
        "ko",
        "fr",
        "de",
        "es",
        "it",
        "pt",
        "ru",
        "ar",
        "hi",
        "la",
        "el",
        "nl",
        "sv",
        "pl",
        "tr",
        "vi",
        "th",
        "zho",
        "chi",
        "eng",
        "jpn",
        "kor",
        "fra",
        "deu",
        "spa",
        "ita",
    }
)

_PLACEHOLDER_MARKERS: frozenset[str] = frozenset(
    {"untitled", "unknown", "tbd", "todo", "n/a", "placeholder", "test book"}
)


def validate_isbn13(isbn: str) -> tuple[bool, str]:
    """Validate GS1 ISBN-13 format and check digit."""

    digits = "".join(ch for ch in isbn if ch.isdigit())
    if len(digits) != 13:
        return False, f"ISBN-13 must contain exactly 13 digits (got {len(digits)})"
    if not digits.startswith(("978", "979")):
        return False, "ISBN-13 must start with GS1 prefix 978 or 979"
    total = sum(int(d) * (1 if idx % 2 == 0 else 3) for idx, d in enumerate(digits[:12]))
    expected_check = (10 - (total % 10)) % 10
    if int(digits[12]) != expected_check:
        return (
            False,
            f"ISBN-13 check digit mismatch: expected {expected_check}, got {digits[12]}",
        )
    return True, digits


def validate_publication_date(date_str: str) -> tuple[bool, str]:
    """Validate ISO-8601 calendar publication date (YYYY-MM-DD or YYYYMMDD)."""

    cleaned = date_str.strip()
    if len(cleaned) == 8 and cleaned.isdigit():
        iso_str = f"{cleaned[:4]}-{cleaned[4:6]}-{cleaned[6:8]}"
    elif len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
        iso_str = cleaned
    else:
        return False, f"Publication date must be YYYY-MM-DD or YYYYMMDD (got {date_str!r})"
    try:
        parsed = _date.fromisoformat(iso_str)
    except ValueError as exc:
        return False, f"Invalid calendar publication date {date_str!r}: {exc}"
    if parsed.year < 1450 or parsed.year > 2100:
        return False, f"Publication year out of plausible range: {parsed.year}"
    return True, parsed.strftime("%Y%m%d")


def validate_iso639_language(language: str) -> tuple[bool, str]:
    """Validate ISO-639 / BCP-47 primary language tag."""

    cleaned = language.strip()
    if not cleaned:
        return False, "Language code is required"
    primary = cleaned.split("-")[0].lower()
    if primary not in _VALID_ISO639_CODES:
        return False, f"Unsupported or invalid ISO-639 language code: {language!r}"
    return True, cleaned


def validate_release_metadata(
    metadata: BookReleaseMetadata,
    *,
    require_isbn13: bool = False,
) -> list[str]:
    """Validate commercial release metadata without silently accepting placeholders."""

    errors: list[str] = []
    if not metadata.title.strip() or metadata.title.strip().lower() in _PLACEHOLDER_MARKERS:
        errors.append("Missing or placeholder book title")
    if not metadata.authors or all(
        (not a.strip()) or a.strip().lower() in _PLACEHOLDER_MARKERS for a in metadata.authors
    ):
        errors.append("At least one real author name is required")
    if not metadata.publisher.strip() or metadata.publisher.strip().lower() in _PLACEHOLDER_MARKERS:
        errors.append("Missing or placeholder publisher name")

    ok_lang, msg_lang = validate_iso639_language(metadata.language_iso639)
    if not ok_lang:
        errors.append(msg_lang)

    if metadata.publication_date_yyyymmdd.strip():
        ok_date, msg_date = validate_publication_date(metadata.publication_date_yyyymmdd)
        if not ok_date:
            errors.append(msg_date)
    else:
        errors.append(
            "Publication date (YYYYMMDD or YYYY-MM-DD) is required for commercial release"
        )

    if metadata.isbn13.strip():
        ok_isbn, msg_isbn = validate_isbn13(metadata.isbn13)
        if not ok_isbn:
            errors.append(msg_isbn)
    elif require_isbn13:
        errors.append("ISBN-13 is required for commercial distribution")

    return errors


def validate_onix3_xml(xml_text: str) -> tuple[bool, list[str]]:
    """Validate ONIX 3.0 XML well-formedness, namespace/root, required nodes, and ISBN-13."""

    errors: list[str] = []
    try:
        root = _ET.fromstring(xml_text)
    except _ET.ParseError as exc:
        return False, [f"Malformed ONIX 3.0 XML: {exc}"]

    local_root = root.tag.split("}")[-1]
    if local_root != "ONIXMessage":
        errors.append(f"Unexpected ONIX root element {root.tag!r}; expected ONIXMessage")
    if root.attrib.get("release") != "3.0":
        errors.append(f"ONIX release attribute must be '3.0' (got {root.attrib.get('release')!r})")

    def _find_local(tag_name: str) -> str:
        for el in root.iter():
            if el.tag.split("}")[-1] == tag_name and el.text and el.text.strip():
                return el.text.strip()
        return ""

    if not _find_local("SenderName"):
        errors.append("ONIX Header/Sender/SenderName is missing")
    if not _find_local("RecordReference"):
        errors.append("ONIX Product/RecordReference is missing")
    if not _find_local("TitleText"):
        errors.append("ONIX Product TitleText is missing")

    id_type = _find_local("ProductIDType")
    id_val = _find_local("IDValue")
    if id_type == "15" and id_val:
        ok_isbn, msg_isbn = validate_isbn13(id_val)
        if not ok_isbn:
            errors.append(f"ONIX ProductIdentifier ISBN-13 invalid: {msg_isbn}")

    return len(errors) == 0, errors


@dataclass(frozen=True, slots=True)
class ReleaseQASignoff:
    """Explicit human QA sign-off linked to an actual preflight evaluation."""

    approved: bool
    reviewer: str
    preflight_gate: str
    preflight_score: float
    signed_at: str
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "approved": self.approved,
            "reviewer": self.reviewer,
            "preflight_gate": self.preflight_gate,
            "preflight_score": round(self.preflight_score, 2),
            "signed_at": self.signed_at,
            "notes": self.notes,
        }


@dataclass(frozen=True, slots=True)
class ReleaseVerificationReport:
    """Result of verifying a commercial release bundle directly against disk."""

    valid: bool
    errors: tuple[str, ...]
    verified_files: tuple[str, ...]
    missing_files: tuple[str, ...]
    hash_mismatches: tuple[str, ...]
    onix_valid: bool
    metadata_errors: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "valid": self.valid,
            "errors": list(self.errors),
            "verified_files": list(self.verified_files),
            "missing_files": list(self.missing_files),
            "hash_mismatches": list(self.hash_mismatches),
            "onix_valid": self.onix_valid,
            "metadata_errors": list(self.metadata_errors),
        }


_RESERVED_BUNDLE_FILES: frozenset[str] = frozenset({"release_manifest.json", "onix3.xml"})


def _validate_safe_bundle_relpath(
    bundle_dir: _Path, relpath: str
) -> tuple[bool, _Path | None, str]:
    """Validate that a manifest artifact filename is a safe, non-symlink file inside bundle_dir."""
    if not relpath or not relpath.strip():
        return False, None, "Empty artifact filename in manifest"
    if "\x00" in relpath:
        return False, None, f"Null byte in artifact filename: {relpath!r}"
    if "\\" in relpath or relpath.startswith("/") or ":" in relpath:
        return False, None, f"Unsafe path syntax in manifest filename: {relpath!r}"
    pure_parts = _Path(relpath).parts
    if not pure_parts or any(part in ("", ".", "..") for part in pure_parts):
        return False, None, f"Path traversal or illegal relative path in manifest: {relpath!r}"
    if relpath in _RESERVED_BUNDLE_FILES:
        return False, None, f"Reserved bundle metadata file listed as artifact: {relpath!r}"

    bundle_root = bundle_dir.resolve()
    candidate = bundle_dir / relpath

    # Walk every segment inside bundle_dir to reject symlinks before resolving
    cur = bundle_dir
    for part in pure_parts:
        cur = cur / part
        if cur.is_symlink():
            return False, None, f"Symlink not permitted in release bundle: {relpath!r}"

    try:
        resolved = candidate.resolve()
    except OSError as exc:
        return False, None, f"Failed to resolve artifact path {relpath!r}: {exc}"

    if not resolved.is_relative_to(bundle_root):
        return False, None, f"Artifact path escapes bundle directory: {relpath!r}"
    return True, candidate, ""


def _compute_manifest_integrity_sha256(payload: dict[str, Any]) -> str:
    """Compute canonical SHA-256 over manifest payload excluding manifest_integrity_sha256."""
    canonical = {k: v for k, v in payload.items() if k != "manifest_integrity_sha256"}
    encoded = _json.dumps(
        canonical, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_verified_release_bundle_from_disk(
    metadata: BookReleaseMetadata,
    artifact_paths: list[tuple[ArtifactFormat, _Path]],
    output_dir: _Path,
    *,
    preflight_gate: str,
    preflight_score: float,
    qa_signoff: ReleaseQASignoff,
    require_isbn13: bool = False,
) -> tuple[ReleaseBundleManifest, ReleaseVerificationReport]:
    """Build and verify a release bundle strictly from real on-disk artifacts."""

    gate_norm = preflight_gate.strip().lower()
    if gate_norm == "block":
        raise ValueError("Release blocked: preflight gate status is BLOCK")
    if not qa_signoff.approved or not qa_signoff.reviewer.strip():
        raise ValueError("Release blocked: approved human QA sign-off with reviewer is required")
    if qa_signoff.preflight_gate.strip().lower() == "block":
        raise ValueError("Release blocked: QA sign-off references a BLOCK preflight gate")
    if qa_signoff.preflight_gate.strip().lower() != gate_norm:
        raise ValueError(
            "Release blocked: QA sign-off preflight_gate does not match current preflight_gate"
        )

    meta_errors = validate_release_metadata(metadata, require_isbn13=require_isbn13)
    if meta_errors:
        raise ValueError(f"Release blocked: invalid metadata: {'; '.join(meta_errors)}")

    if not artifact_paths:
        raise ValueError("Release blocked: at least one on-disk deliverable artifact is required")

    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts: list[ReleaseArtifact] = []
    seen_names: dict[str, _Path] = {}
    for fmt, src_path in artifact_paths:
        if fmt not in IMPLEMENTED_RELEASE_FORMATS:
            raise ValueError(f"Release blocked: exporter format {fmt.value!r} is not implemented")
        if src_path.is_symlink():
            raise ValueError(f"Release blocked: symlink artifact is not permitted: {src_path}")
        if not src_path.exists() or not src_path.is_file():
            raise FileNotFoundError(f"Release artifact missing on disk: {src_path}")
        name = src_path.name
        if name in _RESERVED_BUNDLE_FILES:
            raise ValueError(f"Release blocked: artifact uses reserved filename {name!r}")
        if name in seen_names:
            raise ValueError(
                f"Release blocked: duplicate artifact filename {name!r} "
                f"({seen_names[name]} vs {src_path})"
            )
        seen_names[name] = src_path

        raw = src_path.read_bytes()
        if not raw:
            raise ValueError(f"Release artifact is empty on disk: {src_path}")
        target_path = output_dir / name
        if target_path.is_symlink():
            raise ValueError(f"Release blocked: target path is a symlink: {target_path}")
        if src_path.resolve() != target_path.resolve():
            target_path.write_bytes(raw)
        artifacts.append(
            hash_bytes_artifact(
                format_kind=fmt,
                filename=name,
                payload=raw,
                target_stores=("direct",),
            )
        )

    onix_xml = generate_onix3_xml(metadata)
    onix_ok, onix_errors = validate_onix3_xml(onix_xml)
    if not onix_ok:
        raise ValueError(
            f"Release blocked: generated ONIX 3.0 XML invalid: {'; '.join(onix_errors)}"
        )

    onix_path = output_dir / "onix3.xml"
    onix_bytes = onix_xml.encode("utf-8")
    onix_path.write_bytes(onix_bytes)

    qa_cert_sha = hashlib.sha256(
        _json.dumps(qa_signoff.to_dict(), sort_keys=True).encode("utf-8")
    ).hexdigest()
    manifest = build_release_bundle_manifest(
        metadata=metadata,
        artifacts=artifacts,
        preflight_score=preflight_score,
        qa_certificate_sha256=qa_cert_sha,
    )
    manifest_payload: dict[str, Any] = _json.loads(manifest.to_json())
    manifest_payload["preflight_gate"] = gate_norm
    manifest_payload["qa_signoff"] = qa_signoff.to_dict()
    manifest_payload["onix_sha256"] = hashlib.sha256(onix_bytes).hexdigest()
    manifest_payload["manifest_integrity_sha256"] = _compute_manifest_integrity_sha256(
        manifest_payload
    )
    manifest_path = output_dir / "release_manifest.json"
    manifest_path.write_text(
        _json.dumps(manifest_payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    verification = verify_release_bundle_on_disk(output_dir)
    if not verification.valid:
        raise ValueError(
            f"Release verification failed after write: {'; '.join(verification.errors)}"
        )
    return manifest, verification


def verify_release_bundle_on_disk(bundle_dir: _Path) -> ReleaseVerificationReport:
    """Verify manifest self-integrity, safe paths, ONIX XML, and every artifact SHA-256."""

    manifest_path = bundle_dir / "release_manifest.json"
    if manifest_path.is_symlink():
        return ReleaseVerificationReport(
            valid=False,
            errors=("release_manifest.json must not be a symlink",),
            verified_files=(),
            missing_files=(),
            hash_mismatches=(),
            onix_valid=False,
            metadata_errors=(),
        )
    if not manifest_path.exists():
        return ReleaseVerificationReport(
            valid=False,
            errors=("release_manifest.json not found",),
            verified_files=(),
            missing_files=("release_manifest.json",),
            hash_mismatches=(),
            onix_valid=False,
            metadata_errors=(),
        )

    try:
        payload = _json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, _json.JSONDecodeError) as exc:
        return ReleaseVerificationReport(
            valid=False,
            errors=(f"Malformed release_manifest.json: {exc}",),
            verified_files=(),
            missing_files=(),
            hash_mismatches=(),
            onix_valid=False,
            metadata_errors=(),
        )

    if not isinstance(payload, dict):
        return ReleaseVerificationReport(
            valid=False,
            errors=("release_manifest.json root must be a JSON object",),
            verified_files=(),
            missing_files=(),
            hash_mismatches=(),
            onix_valid=False,
            metadata_errors=(),
        )

    errors: list[str] = []
    verified_files: list[str] = []
    missing_files: list[str] = []
    hash_mismatches: list[str] = []
    metadata_errors: list[str] = []

    # 1. Manifest self-integrity digest check
    recorded_integrity = payload.get("manifest_integrity_sha256")
    if isinstance(recorded_integrity, str) and recorded_integrity:
        expected_integrity = _compute_manifest_integrity_sha256(payload)
        if recorded_integrity != expected_integrity:
            errors.append("Manifest integrity SHA-256 mismatch (manifest was tampered with)")
    else:
        errors.append("Missing manifest_integrity_sha256 in release_manifest.json")

    # 2. Preflight gate & QA signoff linkage
    gate_val = str(payload.get("preflight_gate", "")).strip().lower()
    if gate_val == "block" or not gate_val:
        errors.append("Manifest records a missing or BLOCK preflight gate")

    qa = payload.get("qa_signoff")
    if not isinstance(qa, dict):
        errors.append("Missing qa_signoff object in release_manifest.json")
    else:
        if not qa.get("approved") or not str(qa.get("reviewer", "")).strip():
            errors.append("Manifest QA sign-off is not approved or missing reviewer")
        qa_gate = str(qa.get("preflight_gate", "")).strip().lower()
        if qa_gate == "block" or (gate_val and qa_gate != gate_val):
            errors.append(
                "QA sign-off preflight_gate is BLOCK or mismatches manifest preflight_gate"
            )
        expected_qa_sha = hashlib.sha256(
            _json.dumps(qa, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if str(payload.get("qa_certificate_sha256", "")) != expected_qa_sha:
            errors.append("qa_certificate_sha256 does not match qa_signoff payload")

    # 3. Artifacts verification + safe path + bundle_sha256 recomputation
    raw_artifacts = payload.get("artifacts")
    if not isinstance(raw_artifacts, list) or not raw_artifacts:
        errors.append("Manifest contains no deliverable artifacts")
        raw_artifacts = []

    seen_manifest_files: set[str] = set()
    hasher = hashlib.sha256()
    hasher.update(str(payload.get("isbn13", "")).encode("utf-8"))
    hasher.update(str(payload.get("qa_certificate_sha256", "")).encode("utf-8"))
    sortable_entries: list[tuple[str, str, str]] = []

    for entry in raw_artifacts:
        if not isinstance(entry, dict):
            errors.append("Invalid artifact entry in manifest")
            continue
        fname = str(entry.get("filename", ""))
        fmt_str = str(entry.get("format", ""))
        expected_sha = str(entry.get("sha256", ""))
        try:
            expected_size = int(entry.get("byte_size", -1))
        except (TypeError, ValueError):
            expected_size = -1

        if fname in seen_manifest_files:
            errors.append(f"Duplicate artifact entry in manifest: {fname}")
            continue
        seen_manifest_files.add(fname)
        sortable_entries.append((fmt_str, fname, expected_sha))

        safe_ok, fpath, path_err = _validate_safe_bundle_relpath(bundle_dir, fname)
        if not safe_ok or fpath is None:
            errors.append(path_err)
            continue
        if not fpath.exists() or not fpath.is_file():
            missing_files.append(fname)
            errors.append(f"Missing artifact on disk: {fname}")
            continue
        raw = fpath.read_bytes()
        actual_sha = hashlib.sha256(raw).hexdigest()
        if actual_sha != expected_sha or len(raw) != expected_size or expected_size <= 0:
            hash_mismatches.append(fname)
            errors.append(
                f"SHA-256/size mismatch for {fname}: expected {expected_sha[:12]}({expected_size}B), "
                f"got {actual_sha[:12]}({len(raw)}B)"
            )
            continue
        verified_files.append(fname)

    for fmt_str, fname, expected_sha in sorted(sortable_entries, key=lambda x: (x[0], x[1])):
        hasher.update(f"{fmt_str}:{fname}:{expected_sha}\n".encode())
    expected_bundle_sha = hasher.hexdigest()
    if str(payload.get("bundle_sha256", "")) != expected_bundle_sha:
        errors.append("bundle_sha256 mismatch against manifest artifact list")

    # 4. ONIX 3.0 XML existence, symlink check, SHA-256 check, and schema check
    onix_path = bundle_dir / "onix3.xml"
    onix_valid = False
    if onix_path.is_symlink():
        errors.append("onix3.xml must not be a symlink")
    elif onix_path.exists() and onix_path.is_file():
        onix_bytes = onix_path.read_bytes()
        recorded_onix_sha = str(payload.get("onix_sha256", ""))
        actual_onix_sha = hashlib.sha256(onix_bytes).hexdigest()
        if not recorded_onix_sha or actual_onix_sha != recorded_onix_sha:
            hash_mismatches.append("onix3.xml")
            errors.append("onix3.xml SHA-256 mismatch against manifest onix_sha256")
        onix_valid, onix_errs = validate_onix3_xml(onix_bytes.decode("utf-8", errors="strict"))
        if not onix_valid:
            errors.extend(onix_errs)
        elif "onix3.xml" not in hash_mismatches:
            verified_files.append("onix3.xml")
    else:
        missing_files.append("onix3.xml")
        errors.append("Missing onix3.xml in release bundle")

    return ReleaseVerificationReport(
        valid=len(errors) == 0,
        errors=tuple(errors),
        verified_files=tuple(verified_files),
        missing_files=tuple(missing_files),
        hash_mismatches=tuple(hash_mismatches),
        onix_valid=onix_valid,
        metadata_errors=tuple(metadata_errors),
    )
