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


# ---------------------------------------------------------------------------
# Engineering rework tests: verse/prose boundaries, italic parser, EPUB 3 audit
# ---------------------------------------------------------------------------


def test_inline_italic_parser_handles_math_code_cjk_and_edge_cases() -> None:
    # Math expressions with spaces and without spaces must stay untouched.
    assert render_inline_markup("2 * 3 = 6 * 4") == "2 * 3 = 6 * 4"
    assert render_inline_markup("2*3 + 4*5 = 26") == "2*3 + 4*5 = 26"
    assert render_inline_markup("f(x) = a*b*c + 3*x") == "f(x) = a*b*c + 3*x"

    # Multiple independent italic spans.
    assert (
        render_inline_markup("*alpha* and *beta* and *gamma*")
        == "<em>alpha</em> and <em>beta</em> and <em>gamma</em>"
    )

    # Lone asterisks, consecutive asterisks, and unclosed italic markers.
    assert render_inline_markup("*注：此处存疑") == "*注：此处存疑"
    assert render_inline_markup("Keep **bold** and ***stars*** literal.") == (
        "Keep **bold** and ***stars*** literal."
    )
    assert render_inline_markup("An *unclosed italic span") == "An *unclosed italic span"

    # Markdown inline code spans must not be parsed for italics.
    assert render_inline_markup("Use `*not italic*` in code.") == "Use `*not italic*` in code."
    assert (
        render_inline_markup("Double ``*also not*`` and *real italic*.")
        == "Double ``*also not*`` and <em>real italic</em>."
    )

    # Mixed CJK + Latin and XML special symbols.
    assert (
        render_inline_markup("中文*italic*混排与*A & B < C*符号。")
        == "中文<em>italic</em>混排与<em>A &amp; B &lt; C</em>符号。"
    )
    assert strip_inline_emphasis("2*3 + 4*5 and `*code*` and *ok*") == (
        "2*3 + 4*5 and `*code*` and ok"
    )


def test_verse_and_prose_never_merge_without_vertical_gap() -> None:
    """Prose->verse, verse->prose (even indented prose), verse+blockquote, verse+heading."""

    lines = [
        # Heading directly above verse
        TextLine("古风二首", BoundingBox(0.10, 0.04, 0.30, 0.03), role=LineRole.HEADING),
        # Full-measure prose baseline (establishes left=0.10, right=0.90)
        TextLine(
            "正文第一行铺满整个版心宽度，用来建立版心的左右边界基准。",
            BoundingBox(0.10, 0.08, 0.80, 0.03),
        ),
        # Tightly adjacent verse (zero extra gap: 0.01 same as body gap)
        TextLine("春眠不觉晓", BoundingBox(0.24, 0.12, 0.16, 0.03)),
        TextLine("处处闻啼鸟", BoundingBox(0.24, 0.16, 0.16, 0.03)),
        # Tightly adjacent indented prose paragraph right after verse (zero extra gap)
        TextLine(
            "随后紧接一段首行缩进的普通散文段落，铺满整行版心宽度。",
            BoundingBox(0.18, 0.20, 0.72, 0.03),
        ),
        TextLine(
            "散文第二行回到左边界继续展开，绝不能与上面的诗歌合并。",
            BoundingBox(0.10, 0.24, 0.80, 0.03),
        ),
        # Two stanzas separated by blank line (including alternating indent)
        TextLine("夜来风雨声", BoundingBox(0.24, 0.28, 0.16, 0.03)),
        TextLine("花落知多少", BoundingBox(0.24, 0.32, 0.16, 0.03)),
        TextLine(""),
        TextLine("红豆生南国", BoundingBox(0.28, 0.36, 0.16, 0.03)),
        TextLine("春来发几枝", BoundingBox(0.24, 0.40, 0.16, 0.03)),
        # Blockquote tightly adjacent to verse (zero extra gap)
        TextLine(
            "这是一段较长的缩进引文，紧跟在诗歌之后且没有额外行距。",
            BoundingBox(0.20, 0.44, 0.68, 0.03),
        ),
        TextLine(
            "引文第二行同样缩进并接近版心右侧，应保持为引文而非诗歌。",
            BoundingBox(0.20, 0.48, 0.68, 0.03),
        ),
    ]
    paragraphs = assemble_paragraphs(lines, PageDirection.HORIZONTAL_LR)
    roles = [p.role for p in paragraphs]
    assert roles == [
        LineRole.HEADING,
        LineRole.BODY,
        LineRole.VERSE,
        LineRole.BODY,
        LineRole.VERSE,
        LineRole.VERSE,
        LineRole.BLOCKQUOTE,
    ]
    assert paragraphs[2].text == "春眠不觉晓\n处处闻啼鸟"
    assert paragraphs[4].text == "夜来风雨声\n花落知多少"
    assert paragraphs[5].text == "红豆生南国\n春来发几枝"


def test_cross_page_verse_preserves_role_and_does_not_merge_into_body() -> None:
    from scribeforge.domain.content import VerifiedChapter
    from scribeforge.domain.flow import build_flow

    p0_lines = (
        "正文开篇铺满整个版心宽度，用来建立版心的左右边界基准。",
        "长恨歌第一句",
        "长恨歌第二句",
    )
    p0_boxes = (
        BoundingBox(0.10, 0.10, 0.80, 0.03),
        BoundingBox(0.25, 0.18, 0.26, 0.03),
        BoundingBox(0.25, 0.22, 0.26, 0.03),
    )
    p1_lines = (
        "长恨歌第三句",
        "长恨歌第四句",
        "正文在次页恢复正常散文排版，铺满整个版心左右边界基准。",
    )
    p1_boxes = (
        BoundingBox(0.25, 0.10, 0.26, 0.03),
        BoundingBox(0.25, 0.14, 0.26, 0.03),
        BoundingBox(0.10, 0.22, 0.80, 0.03),
    )
    book = VerifiedBook(
        "跨页诗歌测试",
        (
            VerifiedPage(0, p0_lines, line_boxes=p0_boxes),
            VerifiedPage(1, p1_lines, line_boxes=p1_boxes),
        ),
        chapters=(VerifiedChapter("第一章", 1, 0),),
    )
    flow = build_flow(book, layout="chapter")
    assert len(flow.documents) == 1
    doc = flow.documents[0]
    assert [p.role for p in doc.paragraphs] == [
        LineRole.BODY,
        LineRole.VERSE,
        LineRole.VERSE,
        LineRole.BODY,
    ]
    assert doc.paragraphs[1].text == "长恨歌第一句\n长恨歌第二句"
    assert doc.paragraphs[2].text == "长恨歌第三句\n长恨歌第四句"


def test_epub3_structure_stylesheet_manifest_and_nav_completeness() -> None:
    import xml.etree.ElementTree as ET

    from scribeforge.domain.content import VerifiedChapter

    texts = (
        "第一章",
        "散文含 *斜体* 与 2 * 3 = 6。",
        "床前明月光",
        "疑是地上霜",
        "引文内容。",
        "旁批说明。",
        "① 脚注说明。",
    )
    roles = (
        LineRole.HEADING,
        LineRole.BODY,
        LineRole.VERSE,
        LineRole.VERSE,
        LineRole.BLOCKQUOTE,
        LineRole.MARGINALIA,
        LineRole.FOOTNOTE,
    )
    book = VerifiedBook(
        "EPUB3 完整性验证",
        (
            VerifiedPage(0, texts, line_roles=roles),
            VerifiedPage(
                1, ("第二章", "第二章正文。"), line_roles=(LineRole.HEADING, LineRole.BODY)
            ),
        ),
        chapters=(VerifiedChapter("第一章", 1, 0), VerifiedChapter("第二章", 1, 1)),
    )
    data = build_epub(
        book,
        identifier="urn:scribeforge:epub3-audit",
        language="zh",
        modified=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = set(zf.namelist())
        assert "OEBPS/styles/book.css" in names
        assert zf.read("OEBPS/styles/book.css").decode("utf-8") == BOOK_STYLESHEET
        opf = ET.fromstring(zf.read("OEBPS/content.opf"))
        ns = {"o": "http://www.idpf.org/2007/opf"}
        css_items = [
            it
            for it in opf.findall("o:manifest/o:item", ns)
            if it.get("href") == "styles/book.css" and it.get("media-type") == "text/css"
        ]
        assert len(css_items) == 1
        spine_ids = [el.get("idref") for el in opf.findall("o:spine/o:itemref", ns)]
        manifest_hrefs = {
            el.get("id"): el.get("href") for el in opf.findall("o:manifest/o:item", ns)
        }
        ch1 = zf.read(f"OEBPS/{manifest_hrefs[spine_ids[0]]}").decode("utf-8")
        assert 'href="styles/book.css"' in ch1
        assert "<em>斜体</em>" in ch1
        assert "2 * 3 = 6" in ch1
        assert '<div class="verse">' in ch1
        assert "<blockquote>" in ch1
        assert '<aside class="marginalia">' in ch1
        assert '<aside epub:type="footnote" class="footnote">' in ch1
