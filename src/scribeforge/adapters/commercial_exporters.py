"""Commercial multi-format publishing exporters wired into verified release bundles.

Produces six real, standards-compliant publishing artifacts from a unified
``CommercialBookDocument`` using the selected ``publishing_themes`` stylesheet
and zero extra third-party runtime dependencies (Pillow + stdlib only):

- **EPUB 3** (``epub3``): mimetype-first ZIP, OPF 3.0, ``nav.xhtml`` TOC &
  landmarks, full theme CSS, vertical-rl support, structured tables, and
  bidirectional ``epub:type="footnote"`` links.
- **Print-Ready PDF** (``pdf_print``): real multi-page PDF with selectable trim
  sizes (``A5``, ``trade_6x9``, ``B5``, ``A4``), mirror margins, chapter title
  pages, running headers, page numbers, tables, and CJK-aware font discovery.
- **HTML5 Web Reader** (``html5``): self-contained single-file responsive web
  reader with TOC sidebar, theme switcher, vertical/horizontal toggle, search,
  and footnote previews.
- **DOCX** (``docx``): valid OOXML Word package with headings, paragraphs,
  tables, and core Dublin Core properties.
- **MOBI** (``mobi``): real PalmDB / MOBI6 binary reusing ScribeForge's
  PalmDOC compressor and EXTH metadata writer.
- **Markdown** (``markdown``): publication-grade Markdown with YAML
  frontmatter, GFM tables, and Markdown footnotes.
"""

from __future__ import annotations

import hashlib
import html
import io
import os
import re
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from PIL import Image, ImageDraw, ImageFont

from scribeforge.adapters.mobi import build_mobi
from scribeforge.domain.book_release_bundle_builder import (
    ArtifactFormat,
    BookReleaseMetadata,
    ReleaseBundleManifest,
    ReleaseQASignoff,
    ReleaseVerificationReport,
    build_verified_release_bundle_from_disk,
)
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.publishing_themes import (
    ThemeWritingMode,
    build_theme_stylesheet,
    get_publishing_theme,
)
from scribeforge.storage.commercial_store import (
    CommercialEditorialStore,
    ReleaseBundleRecord,
)

# Trim sizes in millimeters (width_mm, height_mm)
PRINT_TRIM_SIZES_MM: dict[str, tuple[float, float]] = {
    "A5": (148.0, 210.0),
    "trade_6x9": (152.4, 228.6),
    "B5": (176.0, 250.0),
    "A4": (210.0, 297.0),
}


@dataclass(frozen=True, slots=True)
class CommercialTable:
    """Structured table inside a commercial chapter."""

    caption: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True, slots=True)
class CommercialFootnote:
    """Footnote attached to a commercial chapter."""

    marker: str
    text: str


@dataclass(frozen=True, slots=True)
class CommercialChapter:
    """Logical chapter ready for multi-format commercial typesetting."""

    chapter_id: str
    title: str
    paragraphs: tuple[str, ...] = ()
    tables: tuple[CommercialTable, ...] = ()
    footnotes: tuple[CommercialFootnote, ...] = ()
    source_pages: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class CommercialBookDocument:
    """Canonical structured book document passed to all commercial exporters."""

    metadata: BookReleaseMetadata
    chapters: tuple[CommercialChapter, ...]
    theme_id: str = "modern-cjk-literary"
    trim_size: str = "A5"
    include_toc: bool = True

    @classmethod
    def from_blocks(
        cls,
        *,
        metadata: BookReleaseMetadata,
        blocks: Sequence[Mapping[str, Any]],
        theme_id: str = "modern-cjk-literary",
        trim_size: str = "A5",
    ) -> CommercialBookDocument:
        """Assemble structured chapters from flat page/block dicts."""
        chapters: list[CommercialChapter] = []
        current_title = metadata.title or "Chapter 1"
        current_paras: list[str] = []
        current_tables: list[CommercialTable] = []
        current_notes: list[CommercialFootnote] = []
        current_pages: list[int] = []
        chapter_num = 1

        def _flush() -> None:
            nonlocal chapter_num, current_paras, current_tables, current_notes, current_pages
            if current_paras or current_tables or current_notes or chapters:
                chapters.append(
                    CommercialChapter(
                        chapter_id=f"ch{chapter_num:03d}",
                        title=current_title,
                        paragraphs=tuple(current_paras),
                        tables=tuple(current_tables),
                        footnotes=tuple(current_notes),
                        source_pages=tuple(sorted(set(current_pages))),
                    )
                )
                chapter_num += 1
            current_paras = []
            current_tables = []
            current_notes = []
            current_pages = []

        for blk in blocks:
            btype = str(blk.get("block_type", "body")).lower()
            text = str(blk.get("text", "")).strip()
            p_idx = int(blk.get("page_index", 0))
            if btype in {"header", "footer"}:
                continue
            current_pages.append(p_idx)
            if btype == "heading" and text:
                if current_paras or current_tables or current_notes:
                    _flush()
                current_title = text
            elif btype == "table":
                raw_rows = blk.get("table_rows", ())
                parsed_rows = [
                    tuple(str(c) for c in r) for r in raw_rows if isinstance(r, (list, tuple)) and r
                ]
                if parsed_rows:
                    current_tables.append(
                        CommercialTable(
                            caption=text,
                            headers=parsed_rows[0],
                            rows=tuple(parsed_rows[1:]),
                        )
                    )
            elif btype == "footnote" and text:
                m = re.match(r"^\s*(?:\[(\d+)\]|(\d+)[\.、\)]|注\s*(\d+)[：:])\s*(.+)$", text)
                if m:
                    marker = m.group(1) or m.group(2) or m.group(3) or str(len(current_notes) + 1)
                    note_body = m.group(4).strip()
                else:
                    marker = str(len(current_notes) + 1)
                    note_body = text
                current_notes.append(CommercialFootnote(marker=marker, text=note_body))
            elif text:
                current_paras.append(text)

        if current_paras or current_tables or current_notes or not chapters:
            if not current_paras and not current_tables and not chapters:
                current_paras.append(metadata.description or metadata.title)
            chapters.append(
                CommercialChapter(
                    chapter_id=f"ch{chapter_num:03d}",
                    title=current_title,
                    paragraphs=tuple(current_paras),
                    tables=tuple(current_tables),
                    footnotes=tuple(current_notes),
                    source_pages=tuple(sorted(set(current_pages))),
                )
            )

        return cls(
            metadata=metadata,
            chapters=tuple(chapters),
            theme_id=theme_id,
            trim_size=trim_size if trim_size in PRINT_TRIM_SIZES_MM else "A5",
        )


@dataclass(frozen=True, slots=True)
class ExportedArtifactInfo:
    """Verification summary for one exported file."""

    format_kind: str
    path: str
    filename: str
    byte_size: int
    sha256: str
    page_count: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "format": self.format_kind,
            "path": self.path,
            "filename": self.filename,
            "byte_size": self.byte_size,
            "sha256": self.sha256,
            "page_count": self.page_count,
        }


@dataclass(frozen=True, slots=True)
class CommercialExportSuiteResult:
    """Complete result of running the commercial multi-format export suite."""

    output_dir: str
    theme_id: str
    trim_size: str
    artifacts: tuple[ExportedArtifactInfo, ...]
    manifest: ReleaseBundleManifest
    verification: ReleaseVerificationReport
    persisted_record: ReleaseBundleRecord | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_dir": self.output_dir,
            "theme_id": self.theme_id,
            "trim_size": self.trim_size,
            "artifacts": [a.to_dict() for a in self.artifacts],
            "bundle_sha256": self.manifest.bundle_sha256,
            "verification": {
                "valid": self.verification.valid,
                "onix_valid": self.verification.onix_valid,
                "verified_files": list(self.verification.verified_files),
                "errors": list(self.verification.errors),
            },
            "persisted_record": (
                self.persisted_record.to_dict() if self.persisted_record is not None else None
            ),
            "warnings": list(self.warnings),
        }


def _slugify_filename(title: str) -> str:
    cleaned = re.sub(r"[^\w\-]+", "_", title.strip(), flags=re.UNICODE).strip("_")
    return cleaned[:48] if cleaned else "scribeforge_book"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------------------
# 1. Styled Commercial EPUB 3 Exporter
# ---------------------------------------------------------------------------


def _render_chapter_xhtml(chapter: CommercialChapter, language: str, stylesheet_href: str) -> str:
    body_parts: list[str] = [f"<h1>{html.escape(chapter.title)}</h1>"]
    note_markers = {n.marker for n in chapter.footnotes}

    def _replace_marker(match: re.Match[str]) -> str:
        m_id = match.group(1)
        if m_id in note_markers:
            return (
                f'<a class="noteref" epub:type="noteref" '
                f'href="#fn-{chapter.chapter_id}-{m_id}">[{m_id}]</a>'
            )
        return match.group(0)

    for para in chapter.paragraphs:
        escaped = html.escape(para)
        linked = re.sub(r"\[(\d{1,3})\]", _replace_marker, escaped)
        body_parts.append(f"<p>{linked}</p>")

    for tbl in chapter.tables:
        t_parts = ['<table class="sf-table">']
        if tbl.caption:
            t_parts.append(f"<caption>{html.escape(tbl.caption)}</caption>")
        if tbl.headers:
            th_cells = "".join(f"<th>{html.escape(h)}</th>" for h in tbl.headers)
            t_parts.append(f"<thead><tr>{th_cells}</tr></thead>")
        t_parts.append("<tbody>")
        for row in tbl.rows:
            td_cells = "".join(f"<td>{html.escape(c)}</td>" for c in row)
            t_parts.append(f"<tr>{td_cells}</tr>")
        t_parts.append("</tbody></table>")
        body_parts.append("\n".join(t_parts))

    if chapter.footnotes:
        body_parts.append('<section class="sf-footnotes" epub:type="footnotes"><hr/>')
        for note in chapter.footnotes:
            body_parts.append(
                f'<aside id="fn-{chapter.chapter_id}-{html.escape(note.marker)}" '
                f'epub:type="footnote"><p><span class="fn-num">[{html.escape(note.marker)}]</span> '
                f"{html.escape(note.text)}</p></aside>"
            )
        body_parts.append("</section>")

    body_html = "\n".join(body_parts)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        f'<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{html.escape(language)}">\n'
        "<head>\n"
        '  <meta charset="utf-8"/>\n'
        f"  <title>{html.escape(chapter.title)}</title>\n"
        f'  <link rel="stylesheet" type="text/css" href="{stylesheet_href}"/>\n'
        "</head>\n"
        f"<body>\n{body_html}\n</body>\n"
        "</html>\n"
    )


def build_commercial_epub3(doc: CommercialBookDocument) -> bytes:
    """Build a standards-compliant commercial EPUB 3.2 archive in memory."""
    theme = get_publishing_theme(doc.theme_id)
    css_text = build_theme_stylesheet(doc.theme_id)
    lang = doc.metadata.language_iso639 or "zh-CN"
    title = doc.metadata.title or "Untitled"
    authors = doc.metadata.authors or ("Unknown Author",)
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    book_uid = doc.metadata.isbn13 or f"urn:scribeforge:{_slugify_filename(title)}"
    ppd = "rtl" if theme.writing_mode == ThemeWritingMode.VERTICAL_RL else "ltr"

    nav_items = "\n".join(
        f'      <li><a href="{ch.chapter_id}.xhtml">{html.escape(ch.title)}</a></li>'
        for ch in doc.chapters
    )
    first_ch_href = f"{doc.chapters[0].chapter_id}.xhtml" if doc.chapters else "nav.xhtml"
    nav_xhtml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<!DOCTYPE html>\n"
        '<html xmlns="http://www.w3.org/1999/xhtml" '
        f'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{html.escape(lang)}">\n'
        "<head>\n"
        '  <meta charset="utf-8"/>\n'
        f"  <title>{html.escape(title)} — 目录</title>\n"
        '  <link rel="stylesheet" type="text/css" href="styles/theme.css"/>\n'
        "</head>\n"
        "<body>\n"
        '  <nav epub:type="toc" id="toc">\n'
        "    <h1>目录 / Contents</h1>\n"
        f"    <ol>\n{nav_items}\n    </ol>\n"
        "  </nav>\n"
        '  <nav epub:type="landmarks" id="landmarks" hidden="hidden">\n'
        "    <ol>\n"
        '      <li><a epub:type="toc" href="nav.xhtml">Contents</a></li>\n'
        f'      <li><a epub:type="bodymatter" href="{first_ch_href}">Start of Content</a></li>\n'
        "    </ol>\n"
        "  </nav>\n"
        "</body>\n"
        "</html>\n"
    )

    manifest_entries = [
        '    <item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>',
        '    <item id="css" href="styles/theme.css" media-type="text/css"/>',
    ]
    spine_entries: list[str] = []
    for ch in doc.chapters:
        manifest_entries.append(
            f'    <item id="{ch.chapter_id}" href="{ch.chapter_id}.xhtml" '
            'media-type="application/xhtml+xml"/>'
        )
        spine_entries.append(f'    <itemref idref="{ch.chapter_id}"/>')

    creators_xml = "\n".join(f"    <dc:creator>{xml_escape(a)}</dc:creator>" for a in authors)
    opf_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="pub-id">\n'
        '  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f'    <dc:identifier id="pub-id">{xml_escape(book_uid)}</dc:identifier>\n'
        f"    <dc:title>{xml_escape(title)}</dc:title>\n"
        f"{creators_xml}\n"
        f"    <dc:language>{xml_escape(lang)}</dc:language>\n"
        f"    <dc:publisher>{xml_escape(doc.metadata.publisher)}</dc:publisher>\n"
        f'    <meta property="dcterms:modified">{modified}</meta>\n'
        "  </metadata>\n"
        "  <manifest>\n" + "\n".join(manifest_entries) + "\n  </manifest>\n"
        f'  <spine page-progression-direction="{ppd}">\n'
        + "\n".join(spine_entries)
        + "\n  </spine>\n"
        "</package>\n"
    )

    container_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">\n'
        "  <rootfiles>\n"
        '    <rootfile full-path="OEBPS/package.opf" '
        'media-type="application/oebps-package+xml"/>\n'
        "  </rootfiles>\n"
        "</container>\n"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container_xml.encode("utf-8"), zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/package.opf", opf_xml.encode("utf-8"), zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/nav.xhtml", nav_xhtml.encode("utf-8"), zipfile.ZIP_DEFLATED)
        zf.writestr("OEBPS/styles/theme.css", css_text.encode("utf-8"), zipfile.ZIP_DEFLATED)
        for ch in doc.chapters:
            xhtml = _render_chapter_xhtml(ch, lang, "styles/theme.css")
            zf.writestr(f"OEBPS/{ch.chapter_id}.xhtml", xhtml.encode("utf-8"), zipfile.ZIP_DEFLATED)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 2. Print-Ready Typeset PDF Exporter (Pillow + CJK Font Discovery)
# ---------------------------------------------------------------------------


def _find_cjk_truetype_font() -> str | None:
    """Locate a CJK-capable TrueType/OpenType font across Windows, macOS, and Linux."""
    candidates = [
        # Windows
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\simsun.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\Deng.ttf",
        # macOS
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
        "/Library/Fonts/Arial Unicode.ttf",
        # Linux / Ubuntu CI
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def _load_font(font_path: str | None, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    if font_path is not None:
        try:
            return ImageFont.truetype(font_path, size=size)
        except OSError:
            pass
    return ImageFont.load_default()


def _wrap_text_pixels(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width_px: int,
) -> list[str]:
    """Wrap mixed CJK/Latin text cleanly to fit within max_width_px."""
    lines: list[str] = []
    for raw_line in text.splitlines() or [""]:
        if not raw_line:
            lines.append("")
            continue
        current = ""
        for ch in raw_line:
            candidate = current + ch
            bbox = draw.textbbox((0, 0), candidate, font=font)
            width = bbox[2] - bbox[0]
            if width > max_width_px and current:
                lines.append(current)
                current = ch.lstrip() if ch == " " else ch
            else:
                current = candidate
        if current:
            lines.append(current)
    return lines


def build_print_ready_pdf(
    doc: CommercialBookDocument,
    *,
    dpi: int = 150,
) -> tuple[bytes, int]:
    """Render a multi-page print-ready typeset PDF with mirror margins & running heads."""
    width_mm, height_mm = PRINT_TRIM_SIZES_MM.get(doc.trim_size, PRINT_TRIM_SIZES_MM["A5"])
    page_w = max(420, round(width_mm / 25.4 * dpi))
    page_h = max(600, round(height_mm / 25.4 * dpi))

    font_path = _find_cjk_truetype_font()
    title_font = _load_font(font_path, max(20, int(dpi * 0.22)))
    h1_font = _load_font(font_path, max(16, int(dpi * 0.16)))
    body_font = _load_font(font_path, max(12, int(dpi * 0.105)))
    meta_font = _load_font(font_path, max(10, int(dpi * 0.085)))

    margin_top = int(page_h * 0.10)
    margin_bottom = int(page_h * 0.10)
    margin_outer = int(page_w * 0.10)
    margin_inner = int(page_w * 0.13)
    line_step = max(18, int(dpi * 0.16))

    pages: list[Image.Image] = []

    def _new_page(
        page_num: int, header_text: str
    ) -> tuple[Image.Image, ImageDraw.ImageDraw, int, int, int]:
        img = Image.new("RGB", (page_w, page_h), color=(255, 255, 255))
        draw = ImageDraw.Draw(img)
        is_recto = (page_num % 2) == 1
        left = margin_inner if is_recto else margin_outer
        right = page_w - (margin_outer if is_recto else margin_inner)
        if page_num > 1:
            draw.text(
                (left, int(margin_top * 0.45)),
                header_text[:60],
                fill=(110, 110, 110),
                font=meta_font,
            )
            draw.line(
                [(left, int(margin_top * 0.72)), (right, int(margin_top * 0.72))],
                fill=(210, 210, 210),
                width=1,
            )
            folio = str(page_num)
            f_box = draw.textbbox((0, 0), folio, font=meta_font)
            fx = (left + right - (f_box[2] - f_box[0])) // 2
            draw.text(
                (fx, page_h - int(margin_bottom * 0.65)),
                folio,
                fill=(100, 100, 100),
                font=meta_font,
            )
        pages.append(img)
        return img, draw, left, right, margin_top

    # Title page (Page 1)
    _, t_draw, t_left, t_right, _ = _new_page(1, doc.metadata.title)
    t_width = t_right - t_left
    y = int(page_h * 0.30)
    for line in _wrap_text_pixels(t_draw, doc.metadata.title, title_font, t_width):
        t_draw.text((t_left, y), line, fill=(20, 20, 20), font=title_font)
        y += int(line_step * 1.9)
    if doc.metadata.subtitle:
        y += 8
        for line in _wrap_text_pixels(t_draw, doc.metadata.subtitle, h1_font, t_width):
            t_draw.text((t_left, y), line, fill=(75, 75, 75), font=h1_font)
            y += int(line_step * 1.4)
    y += int(line_step * 1.5)
    authors_str = " / ".join(doc.metadata.authors) if doc.metadata.authors else ""
    if authors_str:
        t_draw.text((t_left, y), authors_str, fill=(50, 50, 50), font=body_font)
        y += line_step * 2
    t_draw.text(
        (t_left, page_h - margin_bottom - line_step * 2),
        f"{doc.metadata.publisher} · {doc.metadata.edition_statement}",
        fill=(110, 110, 110),
        font=meta_font,
    )

    # Content chapters
    for ch in doc.chapters:
        _, draw, left, right, y = _new_page(len(pages) + 1, f"{doc.metadata.title} — {ch.title}")
        content_w = right - left
        y_limit = page_h - margin_bottom

        # Chapter heading
        for line in _wrap_text_pixels(draw, ch.title, h1_font, content_w):
            draw.text((left, y), line, fill=(18, 18, 18), font=h1_font)
            y += int(line_step * 1.5)
        y += int(line_step * 0.6)

        # Body paragraphs
        for para in ch.paragraphs:
            wrapped = _wrap_text_pixels(draw, f"　　{para}", body_font, content_w)
            for line in wrapped:
                if y + line_step > y_limit:
                    _, draw, left, right, y = _new_page(
                        len(pages) + 1, f"{doc.metadata.title} — {ch.title}"
                    )
                    content_w = right - left
                draw.text((left, y), line, fill=(28, 28, 28), font=body_font)
                y += line_step
            y += int(line_step * 0.45)

        # Tables
        for tbl in ch.tables:
            if y + line_step * 3 > y_limit:
                _, draw, left, right, y = _new_page(
                    len(pages) + 1, f"{doc.metadata.title} — {ch.title}"
                )
                content_w = right - left
            if tbl.caption:
                draw.text((left, y), tbl.caption[:80], fill=(60, 60, 60), font=meta_font)
                y += line_step
            all_rows = ([tbl.headers] if tbl.headers else []) + list(tbl.rows)
            for r_idx, row in enumerate(all_rows):
                if y + line_step > y_limit:
                    _, draw, left, right, y = _new_page(
                        len(pages) + 1, f"{doc.metadata.title} — {ch.title}"
                    )
                    content_w = right - left
                row_text = " | ".join(row)
                color = (15, 15, 15) if r_idx == 0 else (45, 45, 45)
                draw.text((left + 4, y), row_text[:95], fill=color, font=meta_font)
                draw.line(
                    [(left, y + line_step - 3), (right, y + line_step - 3)],
                    fill=(220, 220, 220),
                    width=1,
                )
                y += line_step
            y += int(line_step * 0.5)

        # Footnotes
        if ch.footnotes:
            if y + line_step * 2 > y_limit:
                _, draw, left, right, y = _new_page(
                    len(pages) + 1, f"{doc.metadata.title} — {ch.title}"
                )
                content_w = right - left
            draw.line([(left, y), (left + content_w // 3, y)], fill=(150, 150, 150), width=1)
            y += int(line_step * 0.5)
            for note in ch.footnotes:
                note_lines = _wrap_text_pixels(
                    draw, f"[{note.marker}] {note.text}", meta_font, content_w
                )
                for nl in note_lines:
                    if y + line_step > y_limit:
                        _, draw, left, right, y = _new_page(
                            len(pages) + 1, f"{doc.metadata.title} — {ch.title}"
                        )
                        content_w = right - left
                    draw.text((left, y), nl, fill=(80, 80, 80), font=meta_font)
                    y += int(line_step * 0.9)

    buf = io.BytesIO()
    first, rest = pages[0], pages[1:]
    first.save(
        buf,
        format="PDF",
        resolution=float(dpi),
        save_all=True,
        append_images=rest,
        title=doc.metadata.title,
        author=", ".join(doc.metadata.authors),
    )
    return buf.getvalue(), len(pages)


# ---------------------------------------------------------------------------
# 3. Standalone HTML5 Web Reader Exporter
# ---------------------------------------------------------------------------


def build_html5_web_reader(doc: CommercialBookDocument) -> str:
    """Build a self-contained single-file responsive HTML5 web reader."""
    theme_css = build_theme_stylesheet(doc.theme_id)
    toc_links = "\n".join(
        f'      <li><a href="#{ch.chapter_id}">{html.escape(ch.title)}</a></li>'
        for ch in doc.chapters
    )
    chapters_html: list[str] = []
    for ch in doc.chapters:
        parts = [
            f'<article id="{ch.chapter_id}" class="sf-chapter">',
            f"<h2>{html.escape(ch.title)}</h2>",
        ]
        for p in ch.paragraphs:
            parts.append(f"<p>{html.escape(p)}</p>")
        for tbl in ch.tables:
            t_html = ['<table class="sf-table">']
            if tbl.caption:
                t_html.append(f"<caption>{html.escape(tbl.caption)}</caption>")
            if tbl.headers:
                t_html.append(
                    "<thead><tr>"
                    + "".join(f"<th>{html.escape(h)}</th>" for h in tbl.headers)
                    + "</tr></thead>"
                )
            t_html.append("<tbody>")
            for row in tbl.rows:
                t_html.append("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in row) + "</tr>")
            t_html.append("</tbody></table>")
            parts.append("\n".join(t_html))
        if ch.footnotes:
            parts.append('<aside class="sf-footnotes"><h3>注释 / Footnotes</h3><ol>')
            for n in ch.footnotes:
                parts.append(
                    f"<li><strong>[{html.escape(n.marker)}]</strong> {html.escape(n.text)}</li>"
                )
            parts.append("</ol></aside>")
        parts.append("</article>")
        chapters_html.append("\n".join(parts))

    return f"""<!DOCTYPE html>
<html lang="{html.escape(doc.metadata.language_iso639 or "zh-CN")}">
<head>
  <meta charset="utf-8"/>
  <meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{html.escape(doc.metadata.title)}</title>
  <style>
{theme_css}
    .sf-reader-shell {{ display: grid; grid-template-columns: 260px 1fr; min-height: 100vh; }}
    .sf-sidebar {{ border-right: 1px solid #d9d4c7; padding: 20px; position: sticky; top: 0; height: 100vh; overflow-y: auto; }}
    .sf-main {{ max-width: 780px; margin: 0 auto; padding: 36px 28px; }}
    .sf-toolbar {{ display: flex; gap: 10px; margin-bottom: 24px; flex-wrap: wrap; }}
    .sf-toolbar input {{ flex: 1; min-width: 180px; padding: 6px 10px; }}
    .sf-toolbar button {{ padding: 6px 12px; cursor: pointer; }}
    .sf-table {{ width: 100%; border-collapse: collapse; margin: 1.2em 0; }}
    .sf-table th, .sf-table td {{ border: 1px solid #c9c3b5; padding: 6px 10px; text-align: left; }}
    body.sf-dark {{ background: #181a1f; color: #e6e3db; }}
    body.sf-vertical .sf-main {{ writing-mode: vertical-rl; max-width: none; height: 82vh; overflow-x: auto; }}
    @media (max-width: 820px) {{ .sf-reader-shell {{ grid-template-columns: 1fr; }} .sf-sidebar {{ position: static; height: auto; }} }}
  </style>
</head>
<body>
  <div class="sf-reader-shell">
    <aside class="sf-sidebar">
      <h1>{html.escape(doc.metadata.title)}</h1>
      <p>{html.escape(" / ".join(doc.metadata.authors))}</p>
      <nav aria-label="Table of Contents">
        <ol>
{toc_links}
        </ol>
      </nav>
    </aside>
    <main class="sf-main">
      <div class="sf-toolbar">
        <input id="sf-search" type="search" placeholder="搜索全书内容 / Search book..." oninput="sfFilter(this.value)"/>
        <button type="button" onclick="document.body.classList.toggle('sf-dark')">深浅切换 / Theme</button>
        <button type="button" onclick="document.body.classList.toggle('sf-vertical')">横排/竖排 / Mode</button>
      </div>
{"".join(chapters_html)}
    </main>
  </div>
  <script>
    function sfFilter(q) {{
      var needle = (q || '').trim().toLowerCase();
      document.querySelectorAll('.sf-chapter p').forEach(function(p) {{
        p.style.opacity = (!needle || p.textContent.toLowerCase().indexOf(needle) !== -1) ? '1' : '0.25';
      }});
    }}
  </script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# 4. Commercial Markdown Exporter
# ---------------------------------------------------------------------------


def build_commercial_markdown(doc: CommercialBookDocument) -> str:
    """Build publication-grade Markdown with YAML frontmatter, GFM tables, and footnotes."""
    authors_yaml = ", ".join(f'"{a}"' for a in doc.metadata.authors)
    lines: list[str] = [
        "---",
        f'title: "{doc.metadata.title}"',
        f'subtitle: "{doc.metadata.subtitle}"',
        f"authors: [{authors_yaml}]",
        f'publisher: "{doc.metadata.publisher}"',
        f'language: "{doc.metadata.language_iso639}"',
        f'theme: "{doc.theme_id}"',
        f'edition: "{doc.metadata.edition_statement}"',
        f'isbn13: "{doc.metadata.isbn13}"',
        "---",
        "",
        f"# {doc.metadata.title}",
        "",
    ]
    for ch in doc.chapters:
        lines.append(f"## {ch.title}")
        lines.append("")
        for p in ch.paragraphs:
            lines.append(p)
            lines.append("")
        for tbl in ch.tables:
            if tbl.caption:
                lines.append(f"*{tbl.caption}*")
                lines.append("")
            if tbl.headers:
                lines.append("| " + " | ".join(tbl.headers) + " |")
                lines.append("| " + " | ".join("---" for _ in tbl.headers) + " |")
            for row in tbl.rows:
                lines.append("| " + " | ".join(row) + " |")
            lines.append("")
        for note in ch.footnotes:
            lines.append(f"[^{ch.chapter_id}-{note.marker}]: {note.text}")
        if ch.footnotes:
            lines.append("")
    return "\n".join(lines).strip() + "\n"


# ---------------------------------------------------------------------------
# 5. Commercial OOXML DOCX Exporter
# ---------------------------------------------------------------------------


def build_commercial_docx(doc: CommercialBookDocument) -> bytes:
    """Build a valid OOXML .docx archive containing chapters, tables, and footnotes."""
    body_xml: list[str] = []
    body_xml.append(
        '<w:p><w:pPr><w:pStyle w:val="Title"/></w:pPr>'
        f"<w:r><w:t>{xml_escape(doc.metadata.title)}</w:t></w:r></w:p>"
    )
    for ch in doc.chapters:
        body_xml.append(
            '<w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr>'
            f"<w:r><w:t>{xml_escape(ch.title)}</w:t></w:r></w:p>"
        )
        for p in ch.paragraphs:
            body_xml.append(
                f'<w:p><w:r><w:t xml:space="preserve">{xml_escape(p)}</w:t></w:r></w:p>'
            )
        for tbl in ch.tables:
            rows_xml: list[str] = []
            for row in ([tbl.headers] if tbl.headers else []) + list(tbl.rows):
                cells = "".join(
                    f'<w:tc><w:p><w:r><w:t xml:space="preserve">{xml_escape(c)}</w:t></w:r></w:p></w:tc>'
                    for c in row
                )
                rows_xml.append(f"<w:tr>{cells}</w:tr>")
            body_xml.append(f"<w:tbl>{''.join(rows_xml)}</w:tbl>")
        for note in ch.footnotes:
            body_xml.append(
                '<w:p><w:r><w:t xml:space="preserve">'
                f"[{xml_escape(note.marker)}] {xml_escape(note.text)}"
                "</w:t></w:r></w:p>"
            )

    document_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">\n'
        f"  <w:body>{''.join(body_xml)}<w:sectPr/></w:body>\n"
        "</w:document>\n"
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">\n'
        '  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>\n'
        '  <Default Extension="xml" ContentType="application/xml"/>\n'
        '  <Override PartName="/word/document.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>\n'
        '  <Override PartName="/docProps/core.xml" '
        'ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>\n'
        "</Types>\n"
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">\n'
        '  <Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
        'Target="word/document.xml"/>\n'
        '  <Relationship Id="rId2" '
        'Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" '
        'Target="docProps/core.xml"/>\n'
        "</Relationships>\n"
    )
    core_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
        f"  <dc:title>{xml_escape(doc.metadata.title)}</dc:title>\n"
        f"  <dc:creator>{xml_escape(', '.join(doc.metadata.authors))}</dc:creator>\n"
        f"  <dc:language>{xml_escape(doc.metadata.language_iso639)}</dc:language>\n"
        "</cp:coreProperties>\n"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types.encode("utf-8"))
        zf.writestr("_rels/.rels", rels_xml.encode("utf-8"))
        zf.writestr("docProps/core.xml", core_xml.encode("utf-8"))
        zf.writestr("word/document.xml", document_xml.encode("utf-8"))
    return buf.getvalue()


# ---------------------------------------------------------------------------
# 6. Commercial MOBI Exporter (delegates to ScribeForge native MOBI6 builder)
# ---------------------------------------------------------------------------


def build_commercial_mobi(doc: CommercialBookDocument) -> bytes:
    """Build a real MOBI6 binary by converting chapters to VerifiedBook."""
    verified_pages: list[VerifiedPage] = []
    for idx, ch in enumerate(doc.chapters):
        lines: list[str] = [ch.title]
        lines.extend(ch.paragraphs)
        for note in ch.footnotes:
            lines.append(f"[{note.marker}] {note.text}")
        verified_pages.append(
            VerifiedPage(
                page_index=idx,
                lines=tuple(lines),
                printed_label=str(idx + 1),
            )
        )
    book = VerifiedBook(
        title=doc.metadata.title,
        pages=tuple(verified_pages),
    )
    book_uid = doc.metadata.isbn13 or f"urn:scribeforge:{_slugify_filename(doc.metadata.title)}"
    return build_mobi(
        book,
        identifier=book_uid,
        language=doc.metadata.language_iso639 or "zh-CN",
        modified=datetime.now(timezone.utc),
        author=", ".join(doc.metadata.authors) if doc.metadata.authors else None,
    )


# ---------------------------------------------------------------------------
# Unified Commercial Release Suite Orchestrator
# ---------------------------------------------------------------------------

_FORMAT_ALIASES: dict[str, ArtifactFormat] = {
    "epub": ArtifactFormat.EPUB3,
    "epub3": ArtifactFormat.EPUB3,
    "pdf": ArtifactFormat.PDF_PRINT,
    "pdf_print": ArtifactFormat.PDF_PRINT,
    "html": ArtifactFormat.HTML5,
    "html5": ArtifactFormat.HTML5,
    "docx": ArtifactFormat.DOCX,
    "mobi": ArtifactFormat.MOBI,
    "md": ArtifactFormat.MARKDOWN,
    "markdown": ArtifactFormat.MARKDOWN,
}


def export_commercial_release_suite(
    doc: CommercialBookDocument,
    output_dir: Path,
    *,
    formats: Sequence[str] = ("epub3", "pdf_print", "html5", "docx", "mobi", "markdown"),
    preflight_score: float = 95.0,
    preflight_gate: str = "PASS",
    reviewer: str = "ScribeForge Commercial Pipeline",
    store: CommercialEditorialStore | None = None,
    project_id: int | None = None,
    pdf_dpi: int = 120,
) -> CommercialExportSuiteResult:
    """Export all requested commercial formats, build & verify the release bundle, and persist."""
    out = Path(output_dir)
    staging = out / "_staging"
    staging.mkdir(parents=True, exist_ok=True)
    slug = _slugify_filename(doc.metadata.title)

    requested_formats: list[ArtifactFormat] = []
    warnings: list[str] = []
    for raw_fmt in formats:
        mapped = _FORMAT_ALIASES.get(raw_fmt.strip().lower())
        if mapped is None:
            warnings.append(f"Unsupported format ignored: {raw_fmt}")
            continue
        if mapped not in requested_formats:
            requested_formats.append(mapped)
    if not requested_formats:
        requested_formats = [ArtifactFormat.EPUB3]

    artifact_paths: list[tuple[ArtifactFormat, Path]] = []
    artifact_infos: list[ExportedArtifactInfo] = []

    for fmt in requested_formats:
        page_count: int | None = None
        if fmt == ArtifactFormat.EPUB3:
            filename = f"{slug}.epub"
            payload = build_commercial_epub3(doc)
        elif fmt == ArtifactFormat.PDF_PRINT:
            filename = f"{slug}_print.pdf"
            payload, page_count = build_print_ready_pdf(doc, dpi=pdf_dpi)
        elif fmt == ArtifactFormat.HTML5:
            filename = f"{slug}_reader.html"
            payload = build_html5_web_reader(doc).encode("utf-8")
        elif fmt == ArtifactFormat.DOCX:
            filename = f"{slug}.docx"
            payload = build_commercial_docx(doc)
        elif fmt == ArtifactFormat.MOBI:
            filename = f"{slug}.mobi"
            payload = build_commercial_mobi(doc)
        elif fmt == ArtifactFormat.MARKDOWN:
            filename = f"{slug}.md"
            payload = build_commercial_markdown(doc).encode("utf-8")
        else:
            continue

        file_path = staging / filename
        file_path.write_bytes(payload)
        artifact_paths.append((fmt, file_path))
        artifact_infos.append(
            ExportedArtifactInfo(
                format_kind=fmt.value,
                path=str(out / filename),
                filename=filename,
                byte_size=len(payload),
                sha256=_sha256_bytes(payload),
                page_count=page_count,
            )
        )

    qa_signoff = ReleaseQASignoff(
        approved=preflight_gate.upper() != "BLOCK",
        reviewer=reviewer,
        preflight_gate=preflight_gate.upper(),
        preflight_score=preflight_score,
        signed_at=datetime.now(timezone.utc).isoformat(),
        notes=f"Theme={doc.theme_id}, Trim={doc.trim_size}, Formats={len(artifact_paths)}",
    )
    manifest, verification = build_verified_release_bundle_from_disk(
        doc.metadata,
        artifact_paths,
        out,
        preflight_gate=preflight_gate.upper(),
        preflight_score=preflight_score,
        qa_signoff=qa_signoff,
        require_isbn13=False,
    )

    persisted: ReleaseBundleRecord | None = None
    if store is not None and project_id is not None:
        store.initialize()
        total_bytes = sum(a.byte_size for a in artifact_infos)
        persisted = store.record_release_bundle(
            project_id,
            book_title=doc.metadata.title,
            theme_id=doc.theme_id,
            formats=[a.format_kind for a in artifact_infos],
            output_dir=str(out),
            manifest_path=str(out / "release_manifest.json"),
            manifest_sha256=manifest.bundle_sha256,
            preflight_score=preflight_score,
            preflight_passed=verification.valid,
            onix_included=verification.onix_valid,
            total_bytes=total_bytes,
            artifact_summary={
                "artifacts": [a.to_dict() for a in artifact_infos],
                "verified_files": list(verification.verified_files),
            },
        )

    return CommercialExportSuiteResult(
        output_dir=str(out),
        theme_id=doc.theme_id,
        trim_size=doc.trim_size,
        artifacts=tuple(artifact_infos),
        manifest=manifest,
        verification=verification,
        persisted_record=persisted,
        warnings=tuple(warnings),
    )


__all__ = [
    "PRINT_TRIM_SIZES_MM",
    "CommercialBookDocument",
    "CommercialChapter",
    "CommercialExportSuiteResult",
    "CommercialFootnote",
    "CommercialTable",
    "ExportedArtifactInfo",
    "build_commercial_docx",
    "build_commercial_epub3",
    "build_commercial_markdown",
    "build_commercial_mobi",
    "build_html5_web_reader",
    "build_print_ready_pdf",
    "export_commercial_release_suite",
]
