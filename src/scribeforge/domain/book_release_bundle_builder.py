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
