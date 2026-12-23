"""Tests for intelligent complex-layout EPUB 3: verse, blockquotes, marginalia, footnotes, italics, CSS."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone

from scribeforge.adapters.epub import BOOK_STYLESHEET, build_epub
from scribeforge.adapters.export_common import render_inline_markup, strip_inline_emphasis
from scribeforge.domain.content import VerifiedBook, VerifiedPage
from scribeforge.domain.ocr import BoundingBox, PageDirection
from scribeforge.domain.paragraphs import (
    LineRole,
    TextLine,
    assemble_paragraphs,
    classify_layout_roles,
    measure_page,
)


def test_render_inline_markup_converts_paired_italics_and_preserves_lone_asterisks() -> None:
    assert render_inline_markup("This is *italic* text.") == "This is <em>italic</em> text."
    assert (
        render_inline_markup("See *footnote* and 2 * 3 = 6.")
        == "See <em>footnote</em> and 2 * 3 = 6."
    )
    assert render_inline_markup("Note* at end of word.") == "Note* at end of word."
    assert (
        render_inline_markup("Read *Odyssey* now.", em_tag="emphasis")
        == "Read <emphasis>Odyssey</emphasis> now."
    )
    assert strip_inline_emphasis("This is *italic* and 2 * 3.") == "This is italic and 2 * 3."


def test_classify_layout_roles_detects_verse_and_blockquote() -> None:
    lines = [
        TextLine(
            "正文第一行铺满整个版心宽度，用来建立版心的左右边界基准。",
            BoundingBox(0.10, 0.06, 0.80, 0.03),
        ),
        TextLine(
            "正文第二行同样铺满整个版心宽度，说明这是普通散文段落。",
            BoundingBox(0.10, 0.10, 0.80, 0.03),
        ),
        TextLine(
            "正文第三行继续铺满版心，确保页面主体边界稳定在左一右九。",
            BoundingBox(0.10, 0.14, 0.80, 0.03),
        ),
        TextLine(
            "正文第四行继续铺满版心，为诗歌与引文的缩进提供清晰参照。",
            BoundingBox(0.10, 0.18, 0.80, 0.03),
        ),
        TextLine(
            "正文第五行继续铺满版心，随后进入居中缩进的五言绝句段落。",
            BoundingBox(0.10, 0.22, 0.80, 0.03),
        ),
        # Indented short verse stanza (4 lines)
        TextLine("床前明月光", BoundingBox(0.24, 0.30, 0.26, 0.03)),
        TextLine("疑是地上霜", BoundingBox(0.24, 0.34, 0.26, 0.03)),
        TextLine("举头望明月", BoundingBox(0.24, 0.38, 0.26, 0.03)),
        TextLine("低头思故乡", BoundingBox(0.24, 0.42, 0.26, 0.03)),
        # Indented blockquote (wide lines, indented on left)
        TextLine(
            "这是一段较长的引文，整体向右缩进但接近版心右边界。",
            BoundingBox(0.18, 0.52, 0.70, 0.03),
        ),
        TextLine(
            "引文的第二行同样缩进并延伸至右侧，因此被识别为引文块。",
            BoundingBox(0.18, 0.56, 0.70, 0.03),
        ),
        TextLine(
            "正文结尾行再次回到正常版心左边界，结束整页的排版示例。",
            BoundingBox(0.10, 0.66, 0.80, 0.03),
        ),
    ]
    classified = classify_layout_roles(lines, measure_page(lines), vertical=False)
    assert all(classified[i].role is LineRole.BODY for i in range(5))
    assert all(classified[i].role is LineRole.VERSE for i in range(5, 9))
    assert classified[9].role is LineRole.BLOCKQUOTE
    assert classified[10].role is LineRole.BLOCKQUOTE
    assert classified[11].role is LineRole.BODY

    paragraphs = assemble_paragraphs(lines, PageDirection.HORIZONTAL_LR)
    verse_paras = [p for p in paragraphs if p.role is LineRole.VERSE]
    assert len(verse_paras) == 1
    assert verse_paras[0].text == "床前明月光\n疑是地上霜\n举头望明月\n低头思故乡"

    quote_paras = [p for p in paragraphs if p.role is LineRole.BLOCKQUOTE]
    assert len(quote_paras) == 1
    assert "这是一段较长的引文" in quote_paras[0].text


def test_build_epub_renders_rich_semantic_layout_and_stylesheet() -> None:
    lines = [
        TextLine("第一章 诗歌与注释", BoundingBox(0.10, 0.08, 0.50, 0.05), role=LineRole.HEADING),
        TextLine(
            "正文提到一部经典 *The Odyssey* 的译注。",
            BoundingBox(0.10, 0.16, 0.80, 0.04),
            role=LineRole.BODY,
        ),
        TextLine("白日依山尽", BoundingBox(0.22, 0.26, 0.28, 0.04), role=LineRole.VERSE),
        TextLine("黄河入海流", BoundingBox(0.22, 0.31, 0.28, 0.04), role=LineRole.VERSE),
        TextLine(
            "此为引文段落，展示独立缩进样式。",
            BoundingBox(0.18, 0.42, 0.70, 0.04),
            role=LineRole.BLOCKQUOTE,
        ),
        TextLine(
            "眉批：此处用典出自唐诗。",
            BoundingBox(0.75, 0.50, 0.20, 0.04),
            role=LineRole.MARGINALIA,
        ),
        TextLine(
            "① 见《全唐诗》卷二百五十三。",
            BoundingBox(0.10, 0.86, 0.70, 0.04),
            role=LineRole.FOOTNOTE,
        ),
    ]
    book = VerifiedBook(
        title="复杂排版测试集",
        pages=(
            VerifiedPage(
                page_index=0,
                lines=tuple(line.text for line in lines),
                line_boxes=tuple(line.box for line in lines),
                line_roles=tuple(line.role for line in lines),
            ),
        ),
    )
    epub_bytes = build_epub(
        book,
        identifier="urn:scribeforge:rich-layout-test",
        language="zh",
        modified=datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
        author="测试作者",
    )

    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as archive:
        names = set(archive.namelist())
        assert "OEBPS/styles/book.css" in names
        assert archive.read("OEBPS/styles/book.css").decode("utf-8") == BOOK_STYLESHEET
        opf = archive.read("OEBPS/content.opf").decode("utf-8")
        assert 'href="styles/book.css"' in opf
        assert 'media-type="text/css"' in opf

        content_docs = [n for n in names if n.endswith(".xhtml") and n != "OEBPS/nav.xhtml"]
        assert len(content_docs) == 1
        page_xhtml = archive.read(content_docs[0]).decode("utf-8")
        assert '<link rel="stylesheet" type="text/css" href="styles/book.css"/>' in page_xhtml
        assert "<h2>第一章 诗歌与注释</h2>" in page_xhtml
        assert "<em>The Odyssey</em>" in page_xhtml
        assert '<div class="verse"><p>白日依山尽<br/>黄河入海流</p></div>' in page_xhtml
        assert "<blockquote><p>此为引文段落，展示独立缩进样式。</p></blockquote>" in page_xhtml
        assert '<aside class="marginalia"><p>眉批：此处用典出自唐诗。</p></aside>' in page_xhtml
        assert (
            '<aside epub:type="footnote" class="footnote"><p>① 见《全唐诗》卷二百五十三。</p></aside>'
            in page_xhtml
        )
