"""Commercial digital edition colophon, rights notice & social-DRM watermark builder.

Supports commercial self-publishers, academic presses, and archival libraries:
1. Generates standards-compliant CJK & English copyright / colophon XHTML pages
   with CIP cataloging metadata, edition statement, and rights notices.
2. Embeds deterministic, non-intrusive social-DRM provenance comments (SHA-256
   token derived from order/licensee ID without storing raw PII in XHTML).
3. Validates that required legal/rights metadata fields are complete before
   commercial distribution.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from enum import Enum
from html import escape as html_escape


class LicenseModel(str, Enum):
    """Commercial or archival licensing tier."""

    ALL_RIGHTS_RESERVED = "all_rights_reserved"
    PUBLIC_DOMAIN_EDITION = "public_domain_edition"
    CC_BY_NC_SA_4 = "cc_by_nc_sa_4"
    INSTITUTIONAL_ARCHIVE = "institutional_archive"


@dataclass(frozen=True, slots=True)
class ColophonSpec:
    """Metadata required to render a commercial colophon & copyright page."""

    title: str
    authors: tuple[str, ...]
    publisher: str
    publication_year: int
    isbn13: str
    license_model: LicenseModel = LicenseModel.ALL_RIGHTS_RESERVED
    language: str = "zh"  # "zh" or "en"
    edition_label: str = "第1版"
    digitized_by: str = "ScribeForge Commercial Studio"
    source_edition_note: str = ""
    cip_catalog_number: str = ""


@dataclass(frozen=True, slots=True)
class SocialDrmStamp:
    """Privacy-preserving social-DRM watermark stamp."""

    order_reference: str
    buyer_hash_prefix: str
    issued_iso_date: str
    html_comment: str
    ex_libris_xhtml: str


@dataclass(frozen=True, slots=True)
class RightsAuditResult:
    """Completeness audit for commercial copyright & colophon metadata."""

    is_ready: bool
    missing_fields: tuple[str, ...]
    warnings: tuple[str, ...]


_LICENSE_TEXT_ZH: dict[LicenseModel, str] = {
    LicenseModel.ALL_RIGHTS_RESERVED: "版权所有，翻印必究。未经出版方书面许可，不得以任何形式复制、传播或用于商业用途。",
    LicenseModel.PUBLIC_DOMAIN_EDITION: "原著已进入公有领域；本数字化校注版式与导读内容受出版方编排版权保护。",
    LicenseModel.CC_BY_NC_SA_4: "本电子书采用知识共享 署名-非商业性使用-相同方式共享 4.0 国际许可协议发布。",
    LicenseModel.INSTITUTIONAL_ARCHIVE: "本数字化副本仅供授权机构及馆藏学术研究使用，禁止未经许可的公开再分发。",
}

_LICENSE_TEXT_EN: dict[LicenseModel, str] = {
    LicenseModel.ALL_RIGHTS_RESERVED: "All rights reserved. No part of this digital edition may be reproduced or transmitted without prior written permission.",
    LicenseModel.PUBLIC_DOMAIN_EDITION: "The underlying work is in the public domain; this digitized typography and editorial apparatus remain protected.",
    LicenseModel.CC_BY_NC_SA_4: "Licensed under Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International (CC BY-NC-SA 4.0).",
    LicenseModel.INSTITUTIONAL_ARCHIVE: "Authorized for institutional library and scholarly archive use only.",
}


def audit_colophon_spec(spec: ColophonSpec) -> RightsAuditResult:
    """Check whether required commercial rights metadata is complete."""
    missing: list[str] = []
    warnings: list[str] = []

    if not spec.title.strip():
        missing.append("title")
    if not spec.publisher.strip():
        missing.append("publisher")
    if spec.publication_year < 1800 or spec.publication_year > 2100:
        missing.append("publication_year")
    if spec.license_model == LicenseModel.ALL_RIGHTS_RESERVED and not spec.isbn13.strip():
        warnings.append("商业全版权发行建议配置有效 ISBN-13")
    if not spec.authors:
        warnings.append("未填写作者/编者署名，将默认显示为佚名")
    if not spec.source_edition_note.strip():
        warnings.append("建议注明底本版本信息以增强古籍/旧书数字化公信力")

    return RightsAuditResult(
        is_ready=len(missing) == 0,
        missing_fields=tuple(missing),
        warnings=tuple(warnings),
    )


def build_social_drm_stamp(
    *,
    order_reference: str,
    licensee_identifier: str,
    issued_iso_date: str,
    display_ex_libris: str = "",
) -> SocialDrmStamp:
    """Create a non-intrusive, PII-free social-DRM provenance stamp."""
    digest = hashlib.sha256(f"{order_reference}:{licensee_identifier}".encode()).hexdigest()
    prefix = digest[:16]
    comment = f"<!-- scribeforge-provenance order={html_escape(order_reference)} token={prefix} issued={html_escape(issued_iso_date)} -->"
    ex_libris_label = html_escape(display_ex_libris or f"Licensed Copy #{order_reference}")
    ex_libris = (
        '<aside class="ex-libris" epub:type="notice">'
        f"<p><strong>Ex Libris</strong> · {ex_libris_label}</p>"
        f'<p class="provenance-id">Edition Token: {prefix} ({html_escape(issued_iso_date)})</p>'
        "</aside>"
    )
    return SocialDrmStamp(
        order_reference=order_reference,
        buyer_hash_prefix=prefix,
        issued_iso_date=issued_iso_date,
        html_comment=comment,
        ex_libris_xhtml=ex_libris,
    )


def render_colophon_xhtml(
    spec: ColophonSpec,
    *,
    social_drm: SocialDrmStamp | None = None,
) -> str:
    """Render a clean EPUB 3 XHTML copyright & colophon page."""
    is_zh = spec.language.lower().startswith("zh")
    authors = "、".join(spec.authors) if is_zh else ", ".join(spec.authors)
    if not authors:
        authors = "佚名" if is_zh else "Anonymous"
    license_notice = (
        _LICENSE_TEXT_ZH[spec.license_model] if is_zh else _LICENSE_TEXT_EN[spec.license_model]
    )

    rows: list[str] = [
        f"<h1>{html_escape(spec.title)}</h1>",
        f'<p class="meta">{"著者" if is_zh else "Author"}: {html_escape(authors)}</p>',
        f'<p class="meta">{"出版" if is_zh else "Publisher"}: {html_escape(spec.publisher)} ({spec.publication_year})</p>',
        f'<p class="meta">{"版次" if is_zh else "Edition"}: {html_escape(spec.edition_label)}</p>',
    ]
    if spec.isbn13.strip():
        rows.append(f'<p class="meta">ISBN: {html_escape(spec.isbn13)}</p>')
    if spec.cip_catalog_number.strip():
        rows.append(f'<p class="meta">CIP: {html_escape(spec.cip_catalog_number)}</p>')
    if spec.source_edition_note.strip():
        rows.append(
            f'<p class="meta">{"底本说明" if is_zh else "Source Edition"}: '
            f"{html_escape(spec.source_edition_note)}</p>"
        )
    rows.append(
        f'<p class="meta">{"数字化制作" if is_zh else "Digitized by"}: {html_escape(spec.digitized_by)}</p>'
    )
    rows.append(f'<p class="rights">{html_escape(license_notice)}</p>')

    drm_comment = f"\n  {social_drm.html_comment}" if social_drm else ""
    drm_block = f"\n    {social_drm.ex_libris_xhtml}" if social_drm else ""
    body_html = "\n    ".join(rows)

    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{html_escape(spec.language)}">\n'
        "<head>\n"
        f"  <title>{html_escape(spec.title)} — {'版权页' if is_zh else 'Colophon'}</title>\n"
        "</head>\n"
        f"<body>{drm_comment}\n"
        '  <section epub:type="copyright-page" class="colophon">\n'
        f"    {body_html}{drm_block}\n"
        "  </section>\n"
        "</body>\n"
        "</html>\n"
    )
