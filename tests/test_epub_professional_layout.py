"""Tests for professional EPUB 3 / HTML5 / Markdown layout improvements:

1. Running header/footer filtering (small-print bottom notes, 2-page small
   alternating headers, book-title headers, and footnote preservation guards).
2. EPUB 3 interactive popup footnotes (noteref -> chapter-end footnotes section
   with back-links) plus HTML5 and Markdown linked footnotes.
3. Structured table assembly (LineRole.TABLE) and semantic <table> / GFM table
   rendering with full export_check integrity verification.
"""

from __future__ import annotations

import io
import zipfile
from datetime import UTC, datetime

from scribeforge.adapters.epub import build_epub
from scribeforge.adapters.export_check import check_epub
from scribeforge.adapters.html_markdown_export import build_html5, build_markdown
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.furniture import (
    REASON_BOOK_TITLE_HEADER,
    REASON_REPEATED_IN_MARGIN,
    REASON_SMALL_BOTTOM_NOTE,
    detect_page_furniture,
)
from scribeforge.domain.ocr import (
    BlockType,
    BoundingBox,
    OCRBlock,
    OCRLine,
    PageDirection,
    PageOCRResult,
)
from scribeforge.domain.paragraphs import LineRole, TextLine, assemble_paragraphs

_MODIFIED = datetime(2026, 4, 15, 12, 0, tzinfo=UTC)


def _line(text: str, y: float, height: float = 0.04, x: float = 0.1, width: float = 0.8) -> OCRLine:
    return OCRLine(
        text=text,
        box=BoundingBox(x=x, y=y, width=width, height=height),
        tokens=(),
        confidence=0.98,
    )


def _page_ocr(
    page_index: int,
    lines: list[OCRLine],
    blocks: list[OCRBlock] | None = None,
) -> PageOCRResult:
    return PageOCRResult(
        page_index=page_index,
        engine="paddle",
        engine_version="1.0",
        lines=tuple(lines),
        blocks=tuple(blocks or ()),
        direction=PageDirection.HORIZONTAL_LR,
    )


def _read_epub_xhtml(epub_bytes: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as archive:
        xhtml_names = [
            name
            for name in archive.namelist()
            if name.startswith("OEBPS/")
            and name.endswith(".xhtml")
            and not name.endswith("nav.xhtml")
        ]
        return "\n".join(archive.read(name).decode("utf-8") for name in sorted(xhtml_names))


# ---------------------------------------------------------------------------
# 1. Running Header / Footer Furniture Detection
# ---------------------------------------------------------------------------


def test_detects_small_bottom_running_footer_band_across_book() -> None:
    pages = {}
    for p in range(4):
        lines = [
            _line("正文第一行内容较长用来撑起正常字高。", y=0.18, height=0.045),
            _line("正文第二行继续叙述这段历史背景。", y=0.26, height=0.045),
            _line("正文第三行保持一致的行高和版心位置。", y=0.34, height=0.045),
            _line(f"第{p + 1}节 导论选读", y=0.92, height=0.025),
        ]
        pages[p] = _page_ocr(p, lines)

    detected = detect_page_furniture(pages)
    for p in range(4):
        assert detected[p][3] == REASON_SMALL_BOTTOM_NOTE


def test_bottom_footnote_is_never_dropped_as_small_bottom_footer() -> None:
    pages = {}
    for p in range(4):
        lines = [
            _line("正文第一行提到某本古籍的记载①。", y=0.18, height=0.045),
            _line("正文第二行继续展开论证细节。", y=0.26, height=0.045),
            _line("正文第三行总结本段核心观点。", y=0.34, height=0.045),
            _line(f"① 见《史记》卷{p + 1}相关校注。", y=0.92, height=0.025),
        ]
        pages[p] = _page_ocr(p, lines)

    detected = detect_page_furniture(pages)
    for p in range(4):
        assert 3 not in detected.get(p, {})


def test_detects_two_page_small_print_alternating_headers() -> None:
    # 4 pages total: even pages share small-print book title (2x),
    # odd pages share small-print chapter rubric (2x).
    pages = {}
    for p in range(4):
        header_text = "文学理论导读" if p % 2 == 0 else "第一章 叙事结构"
        lines = [
            _line(header_text, y=0.04, height=0.026),
            _line("正文第一行内容。", y=0.18, height=0.045),
            _line("正文第二行内容。", y=0.26, height=0.045),
            _line("正文第三行内容。", y=0.34, height=0.045),
        ]
        pages[p] = _page_ocr(p, lines)

    detected = detect_page_furniture(pages)
    for p in range(4):
        assert detected[p][0] == REASON_REPEATED_IN_MARGIN


def test_detects_book_title_header_on_inner_pages_but_protects_cover() -> None:
    pages = {
        0: _page_ocr(
            0,
            [
                _line("现代排版工艺史", y=0.05, height=0.06),
                _line("作者 某某", y=0.20, height=0.04),
                _line("出版社 2026", y=0.30, height=0.04),
                _line("第一版", y=0.40, height=0.04),
            ],
            blocks=[
                OCRBlock(
                    block_type=BlockType.TITLE,
                    box=BoundingBox(x=0.1, y=0.05, width=0.8, height=0.06),
                    line_start=0,
                    line_end=1,
                )
            ],
        ),
        1: _page_ocr(
            1,
            [
                _line("现代排版工艺史 12", y=0.04, height=0.028),
                _line("正文第一行内容。", y=0.18, height=0.045),
                _line("正文第二行内容。", y=0.26, height=0.045),
                _line("正文第三行内容。", y=0.34, height=0.045),
            ],
        ),
    }

    detected = detect_page_furniture(pages, book_title="现代排版工艺史")
    assert 0 not in detected.get(0, {})
    assert detected[1][0] == REASON_BOOK_TITLE_HEADER


# ---------------------------------------------------------------------------
# 2. EPUB 3 Popup Footnotes + HTML5 / Markdown Linked Footnotes
# ---------------------------------------------------------------------------


def _book_with_linked_and_unlinked_footnotes() -> VerifiedBook:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "第一章 注释测试",
            "文本中第一次引用了古籍①，随后又引用了另一处文献[2]。",
            "① 参见《文心雕龙·神思》篇。",
            "[2] 参见《诗品》卷上。",
            "注3：这是一条正文里没有对应标号的独立脚注。",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.BODY,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
            LineRole.FOOTNOTE,
        ),
        printed_label="1",
    )
    return VerifiedBook(title="脚注排版测试", pages=(page0,))


def test_epub3_popup_footnotes_and_integrity_check() -> None:
    book = _book_with_linked_and_unlinked_footnotes()
    epub_bytes = build_epub(
        book,
        identifier="urn:uuid:fn-test-001",
        language="zh-CN",
        modified=_MODIFIED,
        author="测试作者",
    )
    # Explicit integrity check must pass with zero text loss.
    check_epub(epub_bytes, book)

    xhtml = _read_epub_xhtml(epub_bytes)
    # Inline superscript noterefs for matched footnotes ① and [2].
    assert 'epub:type="noteref"' in xhtml
    assert 'role="doc-noteref"' in xhtml
    assert "<sup>①</sup></a>" in xhtml
    assert "<sup>[2]</sup></a>" in xhtml

    # Matched footnotes moved to chapter-end <section epub:type="footnotes"> with back-links.
    assert '<section epub:type="footnotes" role="doc-endnotes" class="footnotes">' in xhtml
    assert 'role="doc-backlink"' in xhtml
    assert "参见《文心雕龙·神思》篇。" in xhtml
    assert "参见《诗品》卷上。" in xhtml

    # Unlinked footnote stays safely in place before the footnotes section.
    unlinked_pos = xhtml.index("这是一条正文里没有对应标号的独立脚注。")
    section_pos = xhtml.index('<section epub:type="footnotes"')
    assert unlinked_pos < section_pos


def test_html5_and_markdown_linked_footnotes() -> None:
    book = _book_with_linked_and_unlinked_footnotes()
    html5 = build_html5(
        book,
        identifier="urn:uuid:fn-test-002",
        language="zh-CN",
        modified=_MODIFIED,
        author="测试作者",
    ).decode("utf-8")
    assert 'role="doc-noteref"' in html5
    assert 'role="doc-endnotes"' in html5
    assert "<sup>①</sup></a>" in html5
    assert 'title="① 参见《文心雕龙·神思》篇。"' in html5

    md = build_markdown(
        book,
        identifier="urn:uuid:fn-test-003",
        language="zh-CN",
        modified=_MODIFIED,
        author="测试作者",
    ).decode("utf-8")
    assert "[^fn-" in md
    assert "]: ① 参见《文心雕龙·神思》篇。" in md
    assert "]: [2] 参见《诗品》卷上。" in md


# ---------------------------------------------------------------------------
# 3. Structured Table Assembly & Rendering
# ---------------------------------------------------------------------------


def test_assemble_paragraphs_groups_consecutive_table_lines() -> None:
    lines = (
        TextLine("年份 | 城市 | 人口", BoundingBox(0.1, 0.20, 0.8, 0.04), LineRole.TABLE),
        TextLine("1990 | 北京 | 1086万", BoundingBox(0.1, 0.26, 0.8, 0.04), LineRole.TABLE),
        TextLine("2000 | 北京 | 1382万", BoundingBox(0.1, 0.32, 0.8, 0.04), LineRole.TABLE),
    )
    paragraphs = assemble_paragraphs(lines, PageDirection.HORIZONTAL_LR)
    assert len(paragraphs) == 1
    assert paragraphs[0].role is LineRole.TABLE
    assert paragraphs[0].text == "年份 | 城市 | 人口\n1990 | 北京 | 1086万\n2000 | 北京 | 1382万"


def test_epub3_html5_markdown_table_rendering_and_integrity() -> None:
    page0 = VerifiedPage(
        page_index=0,
        lines=(
            "统计表",
            "项目 | 数值 | 单位",
            "字数 | 12000 | 字",
            "页数 | 48 | 页",
        ),
        line_roles=(
            LineRole.HEADING,
            LineRole.TABLE,
            LineRole.TABLE,
            LineRole.TABLE,
        ),
        printed_label="1",
    )
    book = VerifiedBook(title="表格排版测试", pages=(page0,))

    epub_bytes = build_epub(
        book,
        identifier="urn:uuid:table-test-001",
        language="zh-CN",
        modified=_MODIFIED,
    )
    check_epub(epub_bytes, book)
    xhtml = _read_epub_xhtml(epub_bytes)
    assert '<table class="sf-table">' in xhtml
    assert "<thead><tr><th>项目</th><th>数值</th><th>单位</th></tr></thead>" in xhtml
    assert "<tbody><tr><td>字数</td><td>12000</td><td>字</td></tr>" in xhtml

    html5 = build_html5(
        book,
        identifier="urn:uuid:table-test-002",
        language="zh-CN",
        modified=_MODIFIED,
    ).decode("utf-8")
    assert '<table class="sf-table">' in html5
    assert "<th>项目</th>" in html5

    md = build_markdown(
        book,
        identifier="urn:uuid:table-test-003",
        language="zh-CN",
        modified=_MODIFIED,
    ).decode("utf-8")
    assert "| 项目 | 数值 | 单位 |" in md
    assert "| --- | --- | --- |" in md
    assert "| 字数 | 12000 | 字 |" in md
