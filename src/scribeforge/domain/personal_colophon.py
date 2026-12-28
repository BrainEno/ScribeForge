"""Personal digital restoration colophon & Ex-Libris SVG generator (#318).

Inspired by fine-press colophons and the personal ownership experience of
Foliate, Readest, and Koodo Reader: every restored edition exported from
ScribeForge can carry a deterministic, EPUB 3 compliant colophon page with an
inline vector Ex-Libris bookplate and a portable ``.colophon.json`` sidecar.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from enum import Enum
from xml.sax.saxutils import escape, quoteattr

_XHTML_NS = "http://www.w3.org/1999/xhtml"
_EPUB_NS = "http://www.idpf.org/2007/ops"
_SVG_NS = "http://www.w3.org/2000/svg"
_XML_DECL = '<?xml version="1.0" encoding="utf-8"?>'


class ExLibrisStyle(str, Enum):
    """Curated vector Ex-Libris bookplate styles for personal editions."""

    CLASSIC_SEAL = "classic_seal"
    MINIMAL_PRESS = "minimal_press"
    EDITORIAL_CREST = "editorial_crest"


AVAILABLE_EX_LIBRIS_STYLES: tuple[str, ...] = tuple(style.value for style in ExLibrisStyle)


@dataclass(frozen=True, slots=True)
class PersonalColophonSpec:
    """Metadata and restoration telemetry rendered on the personal colophon."""

    book_title: str
    owner_name: str = ""
    motto: str = ""
    style: ExLibrisStyle = ExLibrisStyle.CLASSIC_SEAL
    archive_serial: str = ""
    restored_at: str = ""
    page_count: int = 0
    chapter_count: int = 0
    accepted_pairs: int = 0
    theme_id: str = "default"
    normalization_policy: str = "preserve"
    source_sha256: str = ""
    language: str = "zh-CN"

    def resolved_owner(self) -> str:
        cleaned = self.owner_name.strip()
        if cleaned:
            return cleaned
        return "私人藏书" if _is_cjk_language(self.language) else "Private Library"

    def resolved_serial(self) -> str:
        cleaned = self.archive_serial.strip()
        if cleaned:
            return cleaned
        prefix = self.source_sha256[:8].upper() if self.source_sha256 else "00000000"
        if len(self.restored_at) >= 4 and self.restored_at[:4].isdigit():
            return f"SF-{self.restored_at[:4]}-{prefix}"
        return f"SF-{prefix}"

    def resolved_motto(self) -> str:
        cleaned = self.motto.strip()
        if cleaned:
            return cleaned
        return (
            "字句归真，纸墨长存"
            if _is_cjk_language(self.language)
            else "Restored for enduring reading"
        )


def _is_cjk_language(language: str) -> bool:
    lowered = language.strip().lower()
    return lowered.startswith(("zh", "ja", "ko"))


def colophon_nav_label(language: str) -> str:
    """Human-readable TOC/nav label for the embedded personal colophon."""
    return "藏书票与修复牌记" if _is_cjk_language(language) else "Colophon & Ex Libris"


def _seal_glyphs(owner: str) -> tuple[str, str]:
    """Split owner label into two compact balanced lines for the square seal."""
    text = owner.strip()
    if len(text) <= 2:
        return (text or "藏书", "之印")
    if len(text) <= 4:
        return (text[:2], text[2:])
    return (text[:3], text[3:6])


_CJK_SERIF_FONT = (
    "'Songti SC', 'Noto Serif CJK SC', 'Source Han Serif SC', 'STSong', 'SimSun', Georgia, serif"
)


def _clamp_svg_text(text: str, max_chars: int) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 1].rstrip() + "…"


def render_ex_libris_svg(spec: PersonalColophonSpec) -> str:
    """Render an EPUB 3 valid inline SVG Ex-Libris bookplate."""
    raw_owner = spec.resolved_owner()
    raw_motto = spec.resolved_motto()
    owner_text = _clamp_svg_text(raw_owner, 18)
    motto_text = _clamp_svg_text(raw_motto, 26)
    owner = escape(owner_text)
    serial = escape(_clamp_svg_text(spec.resolved_serial(), 24))
    motto = escape(motto_text)
    owner_size = 13 if len(owner_text) > 10 else 16
    motto_size = 9.5 if len(motto_text) > 16 else 11

    if spec.style is ExLibrisStyle.CLASSIC_SEAL:
        line1, line2 = _seal_glyphs(raw_owner)
        return (
            f'<svg xmlns="{_SVG_NS}" viewBox="0 0 280 132" width="280" height="132" '
            'role="img" aria-label="Ex Libris Seal">'
            '<rect x="6" y="6" width="268" height="120" rx="4" fill="#fbf8f1" '
            'stroke="#b43c2f" stroke-width="1.5"/>'
            '<rect x="11" y="11" width="258" height="110" rx="2" fill="none" '
            'stroke="#d9c6b0" stroke-width="0.8"/>'
            '<rect x="24" y="26" width="68" height="68" rx="4" fill="#b43c2f"/>'
            '<rect x="28" y="30" width="60" height="60" rx="2" fill="none" '
            'stroke="#fbf8f1" stroke-width="1.2"/>'
            f'<text x="58" y="55" text-anchor="middle" fill="#fbf8f1" '
            f'font-size="18" font-family="{_CJK_SERIF_FONT}">{escape(line1)}</text>'
            f'<text x="58" y="79" text-anchor="middle" fill="#fbf8f1" '
            f'font-size="18" font-family="{_CJK_SERIF_FONT}">{escape(line2)}</text>'
            f'<text x="110" y="44" fill="#8b2e23" font-size="10" letter-spacing="2" '
            f'font-family="{_CJK_SERIF_FONT}">EX LIBRIS</text>'
            f'<text x="110" y="68" fill="#2c2520" font-size="{owner_size}" font-weight="bold" '
            f'font-family="{_CJK_SERIF_FONT}">{owner}</text>'
            f'<text x="110" y="90" fill="#6b5d52" font-size="{motto_size}" '
            f'font-family="{_CJK_SERIF_FONT}">{motto}</text>'
            f'<text x="110" y="109" fill="#9c8d7e" font-size="9" font-family="monospace">{serial}</text>'
            "</svg>"
        )

    if spec.style is ExLibrisStyle.MINIMAL_PRESS:
        return (
            f'<svg xmlns="{_SVG_NS}" viewBox="0 0 280 124" width="280" height="124" '
            'role="img" aria-label="Ex Libris Minimal Press">'
            '<rect x="4" y="4" width="272" height="116" fill="#ffffff" '
            'stroke="#222222" stroke-width="1.2"/>'
            '<line x1="20" y1="26" x2="260" y2="26" stroke="#222222" stroke-width="0.8"/>'
            '<text x="140" y="20" text-anchor="middle" fill="#555555" font-size="9" '
            'letter-spacing="3" font-family="sans-serif">SCRIBEFORGE EDITION</text>'
            f'<text x="140" y="58" text-anchor="middle" fill="#111111" font-size="{owner_size}" '
            f'font-weight="bold" font-family="{_CJK_SERIF_FONT}">{owner}</text>'
            f'<text x="140" y="80" text-anchor="middle" fill="#555555" font-size="{motto_size}" '
            f'font-family="{_CJK_SERIF_FONT}">{motto}</text>'
            '<line x1="20" y1="96" x2="260" y2="96" stroke="#cccccc" stroke-width="0.8"/>'
            f'<text x="140" y="111" text-anchor="middle" fill="#777777" font-size="9" '
            f'font-family="monospace">{serial}</text>'
            "</svg>"
        )

    # EDITORIAL_CREST
    return (
        f'<svg xmlns="{_SVG_NS}" viewBox="0 0 280 132" width="280" height="132" '
        'role="img" aria-label="Ex Libris Editorial Crest">'
        '<rect x="6" y="6" width="268" height="120" rx="6" fill="#f7f4ec" '
        'stroke="#46584b" stroke-width="1.4"/>'
        '<circle cx="140" cy="30" r="14" fill="none" stroke="#46584b" stroke-width="1.2"/>'
        f'<text x="140" y="34" text-anchor="middle" fill="#46584b" font-size="12" '
        f'font-family="{_CJK_SERIF_FONT}">SF</text>'
        f'<text x="140" y="66" text-anchor="middle" fill="#1f2a22" font-size="{owner_size}" '
        f'font-weight="bold" font-family="{_CJK_SERIF_FONT}">{owner}</text>'
        f'<text x="140" y="88" text-anchor="middle" fill="#4c5c50" font-size="{motto_size}" '
        f'font-style="italic" font-family="{_CJK_SERIF_FONT}">{motto}</text>'
        f'<text x="140" y="111" text-anchor="middle" fill="#7c8a80" font-size="9" '
        f'font-family="monospace">ARCHIVE {serial}</text>'
        "</svg>"
    )


PERSONAL_COLOPHON_CSS = """\
section.personal-colophon {
  margin: 2.2em auto;
  max-width: 34em;
  padding: 1.4em 1.2em;
  border-top: 1px solid #d2cec6;
  border-bottom: 1px solid #d2cec6;
}
div.ex-libris-plate {
  text-align: center;
  margin: 0.6em auto 1.4em auto;
}
div.ex-libris-plate svg {
  max-width: 100%;
  height: auto;
}
section.personal-colophon h1 {
  text-align: center;
  font-size: 1.05em;
  letter-spacing: 0.08em;
  margin: 0 0 1em 0;
}
dl.colophon-meta {
  margin: 0.8em 0 0 0;
  font-size: 0.88em;
  line-height: 1.65;
}
dl.colophon-meta dt {
  font-weight: bold;
  margin-top: 0.45em;
}
dl.colophon-meta dd {
  margin: 0 0 0.2em 1.2em;
}
p.colophon-note {
  margin-top: 1.3em;
  text-indent: 0;
  font-size: 0.82em;
  color: #666666;
  text-align: center;
}
"""


def render_personal_colophon_xhtml(
    spec: PersonalColophonSpec,
    *,
    stylesheet_href: str = "styles/book.css",
) -> str:
    """Render a standards-compliant EPUB 3 XHTML colophon & Ex-Libris page."""
    cjk = _is_cjk_language(spec.language)
    lang_attr = quoteattr(spec.language or "und")
    heading = colophon_nav_label(spec.language)
    svg = render_ex_libris_svg(spec)
    fingerprint = spec.source_sha256[:16] if spec.source_sha256 else ""
    restored_date = spec.restored_at[:10] if spec.restored_at else ""

    rows: list[tuple[str, str]] = []
    if cjk:
        rows.extend(
            [
                ("书名", spec.book_title),
                ("藏书人", spec.resolved_owner()),
                ("档案编号", spec.resolved_serial()),
            ]
        )
        if restored_date:
            rows.append(("修复日期", restored_date))
        rows.extend(
            [
                (
                    "数字化规模",
                    f"{spec.page_count} 页 · {spec.chapter_count} 章 · {spec.accepted_pairs} 条已确认核验",
                ),
                ("排版主题 / 规范化", f"{spec.theme_id} / {spec.normalization_policy}"),
            ]
        )
        if fingerprint:
            rows.append(("底本指纹 (SHA-256)", fingerprint))
        footer = "本书由 ScribeForge 本地优先数字化修复工坊制作，忠实保留底本证据链。"
    else:
        rows.extend(
            [
                ("Title", spec.book_title),
                ("Ex Libris", spec.resolved_owner()),
                ("Archive Serial", spec.resolved_serial()),
            ]
        )
        if restored_date:
            rows.append(("Restored On", restored_date))
        rows.extend(
            [
                (
                    "Restoration Scope",
                    (
                        f"{spec.page_count} pages · {spec.chapter_count} chapters · "
                        f"{spec.accepted_pairs} verified decisions"
                    ),
                ),
                ("Theme / Normalization", f"{spec.theme_id} / {spec.normalization_policy}"),
            ]
        )
        if fingerprint:
            rows.append(("Source Fingerprint", fingerprint))
        footer = (
            "Digitized and restored locally with ScribeForge, preserving full source provenance."
        )

    dl_items = "".join(f"<dt>{escape(label)}</dt><dd>{escape(value)}</dd>" for label, value in rows)
    return (
        _XML_DECL
        + "\n<!DOCTYPE html>\n"
        + f'<html xmlns="{_XHTML_NS}" xmlns:epub="{_EPUB_NS}" lang={lang_attr} xml:lang={lang_attr}>'
        + f"<head><title>{escape(heading)}</title>"
        + f'<link rel="stylesheet" type="text/css" href="{escape(stylesheet_href)}"/></head>'
        + "<body>"
        + '<section epub:type="colophon" class="personal-colophon">'
        + f"<h1>{escape(heading)}</h1>"
        + f'<div class="ex-libris-plate">{svg}</div>'
        + f'<dl class="colophon-meta">{dl_items}</dl>'
        + f'<p class="colophon-note">{escape(footer)}</p>'
        + "</section>"
        + "</body>"
        + "</html>\n"
    )


def colophon_sidecar_json(
    spec: PersonalColophonSpec,
    *,
    output_file: str,
    output_sha256: str,
) -> str:
    """Serialize portable JSON sidecar metadata alongside the exported book."""
    payload = {
        "schema_version": 1,
        "book_title": spec.book_title,
        "owner_name": spec.resolved_owner(),
        "motto": spec.resolved_motto(),
        "ex_libris_style": spec.style.value,
        "archive_serial": spec.resolved_serial(),
        "restored_at": spec.restored_at,
        "page_count": spec.page_count,
        "chapter_count": spec.chapter_count,
        "accepted_pairs": spec.accepted_pairs,
        "theme_id": spec.theme_id,
        "normalization_policy": spec.normalization_policy,
        "source_sha256": spec.source_sha256,
        "language": spec.language,
        "output_file": output_file,
        "output_sha256": output_sha256,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
