"""EPUB 3 Navigation Document (nav.xhtml), print page-list & landmarks builder.

Commercial ebooks (especially academic monographs and digitized historical
editions) require three EPUB 3 navigation structures:
1. ``epub:type="toc"`` — nested chapter/section table of contents.
2. ``epub:type="page-list"`` — print-edition folio to digital anchor mapping so
   scholars can cite exact print page numbers on reflowable e-readers.
3. ``epub:type="landmarks"`` — structural entry points (``cover``, ``toc``,
   ``bodymatter``, ``bibliography``, ``index``, ``colophon``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from html import escape as html_escape


class LandmarkKind(str, Enum):
    """Standard EPUB 3 structural semantic landmarks."""

    COVER = "cover"
    TOC = "toc"
    FRONTMATTER = "frontmatter"
    BODYMATTER = "bodymatter"
    BACKMATTER = "backmatter"
    BIBLIOGRAPHY = "bibliography"
    INDEX = "index"
    COLOPHON = "colophon"


@dataclass(frozen=True, slots=True)
class NavTocEntry:
    """Single table-of-contents node with optional nested children."""

    label: str
    href: str
    children: tuple[NavTocEntry, ...] = ()


@dataclass(frozen=True, slots=True)
class PageListMapping:
    """Print-edition folio mapped to a digital XHTML fragment anchor."""

    folio_label: str
    href: str


@dataclass(frozen=True, slots=True)
class LandmarkEntry:
    """EPUB 3 landmark pointer."""

    kind: LandmarkKind
    label: str
    href: str


@dataclass(frozen=True, slots=True)
class NavAuditResult:
    """Validation summary for an EPUB 3 navigation document."""

    toc_node_count: int
    page_list_count: int
    landmark_count: int
    has_bodymatter_landmark: bool
    warnings: tuple[str, ...]

    @property
    def is_valid(self) -> bool:
        return self.toc_node_count > 0 and self.has_bodymatter_landmark


def _count_toc_nodes(entries: Sequence[NavTocEntry]) -> int:
    return sum(1 + _count_toc_nodes(e.children) for e in entries)


def _render_toc_ol(entries: Sequence[NavTocEntry], indent: int = 6) -> str:
    pad = " " * indent
    lines = [f"{pad}<ol>"]
    for entry in entries:
        href = html_escape(entry.href, quote=True)
        label = html_escape(entry.label)
        if entry.children:
            lines.append(f'{pad}  <li><a href="{href}">{label}</a>')
            lines.append(_render_toc_ol(entry.children, indent=indent + 4))
            lines.append(f"{pad}  </li>")
        else:
            lines.append(f'{pad}  <li><a href="{href}">{label}</a></li>')
    lines.append(f"{pad}</ol>")
    return "\n".join(lines)


def audit_navigation_inputs(
    *,
    toc: Sequence[NavTocEntry],
    page_list: Sequence[PageListMapping] = (),
    landmarks: Sequence[LandmarkEntry] = (),
) -> NavAuditResult:
    """Audit EPUB 3 navigation inputs for store & accessibility compliance."""
    warnings: list[str] = []
    toc_count = _count_toc_nodes(toc)
    if toc_count == 0:
        warnings.append("目录 (toc) 为空，EPUB 3 规范要求至少包含一个目录节点")

    has_body = any(lm.kind == LandmarkKind.BODYMATTER for lm in landmarks)
    if not has_body:
        warnings.append("缺少 bodymatter 地标节点，部分阅读器无法自动定位正文首页")

    seen_folios: set[str] = set()
    for pm in page_list:
        if pm.folio_label in seen_folios:
            warnings.append(f"page-list 存在重复印刷页码映射: {pm.folio_label}")
        seen_folios.add(pm.folio_label)

    return NavAuditResult(
        toc_node_count=toc_count,
        page_list_count=len(page_list),
        landmark_count=len(landmarks),
        has_bodymatter_landmark=has_body,
        warnings=tuple(warnings),
    )


def render_epub3_nav_xhtml(
    *,
    book_title: str,
    language: str,
    toc: Sequence[NavTocEntry],
    page_list: Sequence[PageListMapping] = (),
    landmarks: Sequence[LandmarkEntry] = (),
) -> str:
    """Render a standards-compliant EPUB 3 ``nav.xhtml`` document."""
    is_zh = language.lower().startswith("zh")
    toc_heading = "目录" if is_zh else "Table of Contents"
    page_heading = "原书页码索引" if is_zh else "Page List"
    landmark_heading = "结构导览" if is_zh else "Landmarks"

    sections: list[str] = [
        (
            '    <nav epub:type="toc" id="toc" role="doc-toc">\n'
            f"      <h1>{html_escape(toc_heading)}</h1>\n"
            f"{_render_toc_ol(toc, indent=6)}\n"
            "    </nav>"
        )
    ]

    if page_list:
        page_items = "\n".join(
            f'        <li><a href="{html_escape(p.href, quote=True)}">{html_escape(p.folio_label)}</a></li>'
            for p in page_list
        )
        sections.append(
            '    <nav epub:type="page-list" id="page-list" role="doc-pagelist" hidden="hidden">\n'
            f"      <h2>{html_escape(page_heading)}</h2>\n"
            "      <ol>\n"
            f"{page_items}\n"
            "      </ol>\n"
            "    </nav>"
        )

    if landmarks:
        lm_items = "\n".join(
            f'        <li><a epub:type="{lm.kind.value}" href="{html_escape(lm.href, quote=True)}">'
            f"{html_escape(lm.label)}</a></li>"
            for lm in landmarks
        )
        sections.append(
            '    <nav epub:type="landmarks" id="landmarks" hidden="hidden">\n'
            f"      <h2>{html_escape(landmark_heading)}</h2>\n"
            "      <ol>\n"
            f"{lm_items}\n"
            "      </ol>\n"
            "    </nav>"
        )

    body = "\n".join(sections)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="{html_escape(language)}">\n'
        "<head>\n"
        f"  <title>{html_escape(book_title)} — {html_escape(toc_heading)}</title>\n"
        "</head>\n"
        "<body>\n"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )
