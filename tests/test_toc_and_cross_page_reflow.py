"""Tests for PDF/printed TOC navigation and cross-page paragraph reflow."""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from scribeforge.adapters.epub import build_epub
from scribeforge.adapters.export_check import check_epub
from scribeforge.adapters.pdf_pages import PdfTocItem, extract_pdf_toc
from scribeforge.domain.content import VerifiedBook, VerifiedChapter, VerifiedPage
from scribeforge.domain.flow import build_flow
from scribeforge.domain.ocr import BlockType, BoundingBox, OCRBlock, OCRLine, PageOCRResult
from scribeforge.domain.paragraphs import LineRole, TextLine, measure_page
from scribeforge.domain.structure import (
    NumberingScheme,
    PageLabel,
    TocPage,
    map_toc_chapters,
    parse_page_label,
    parse_toc_entries,
)
from scribeforge.pipeline.structure import (
    build_book_structure,
    detect_chapters,
    detect_page_label,
    persist_book_structure,
)
from scribeforge.storage.sqlite import SQLiteStore

_XHTML = {"x": "http://www.w3.org/1999/xhtml"}
_MODIFIED = datetime(2026, 12, 26, 12, 0, 0, tzinfo=timezone.utc)


def test_parse_page_label_rejects_zero_without_crashing() -> None:
    label = parse_page_label("0")
    assert not label.is_numbered
    assert label.scheme is NumberingScheme.NONE
    assert label.sequence is None


def test_parse_toc_entries_handles_spaced_cjk_wrapped_lines_and_missing_folio() -> None:
    lines = (
        "目录",
        "第一章 本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，溜达到远手点",
        "第 二 章 全病帮 41",
        "第八章 蕾切尔取回了溜溜球，鲁尼唱了一支歌曲，",
        "斯坦西尔拜访了布拉迪·奇克立茨 227",
        "第 九 章蒙多根的故事 245",
        "尾声 1919 年 502",
    )
    entries = parse_toc_entries(lines)
    assert [(e.title, e.printed_label, e.kind) for e in entries] == [
        ("第一章 本尼·普鲁费恩，一个大傻瓜蛋，活人溜溜球，溜达到远手点", "", "chapter"),
        ("第 二 章 全病帮", "41", "chapter"),
        (
            "第八章 蕾切尔取回了溜溜球，鲁尼唱了一支歌曲，斯坦西尔拜访了布拉迪·奇克立茨",
            "227",
            "chapter",
        ),
        ("第 九 章蒙多根的故事", "245", "chapter"),
        ("尾声 1919 年", "502", "entry"),
    ]


def test_map_toc_chapters_anchors_entry_with_missing_folio_by_heading() -> None:
    entries = parse_toc_entries(
        (
            "第一章 开端",
            "第 二 章 发展 41",
        )
    )
    pages = (
        TocPage(18, PageLabel("1", NumberingScheme.ARABIC, 1, 1), ("第一章",)),
        TocPage(58, PageLabel("41", NumberingScheme.ARABIC, 41, 41), ("第二章",)),
    )
    mapping = map_toc_chapters(entries, pages)
    assert [(ch.title, ch.start_page_index) for ch in mapping.chapters] == [
        ("第一章 开端", 18),
        ("第 二 章 发展", 58),
    ]
    assert mapping.unmapped == ()


def test_detect_page_label_finds_bottom_folio_even_when_header_block_is_declared() -> None:
    result = PageOCRResult(
        page_index=58,
        engine="mineru",
        engine_version="1.0",
        lines=(
            OCRLine("外国现当代文学系列·V.", BoundingBox(0.14, 0.04, 0.18, 0.014), ()),
            OCRLine("正文段落内容。", BoundingBox(0.14, 0.12, 0.77, 0.20), ()),
            OCRLine("42", BoundingBox(0.15, 0.91, 0.03, 0.014), ()),
        ),
        blocks=(
            OCRBlock(BlockType.HEADER, BoundingBox(0.14, 0.04, 0.18, 0.014), 0, 1),
            OCRBlock(BlockType.TEXT, BoundingBox(0.14, 0.12, 0.77, 0.20), 1, 2),
        ),
    )
    label = detect_page_label(result)
    assert label.is_numbered
    assert label.printed_label == "42"
    assert label.sequence == 42


def test_detect_chapters_recognizes_chapter_sink_over_multiline_paragraph_boxes() -> None:
    result = PageOCRResult(
        page_index=6,
        engine="mineru",
        engine_version="1.0",
        lines=(
            OCRLine("译者的话", BoundingBox(0.15, 0.10, 0.14, 0.021), ()),
            OCRLine("这是一段非常长的多行正文段落" * 8, BoundingBox(0.15, 0.40, 0.77, 0.35), ()),
            OCRLine("1", BoundingBox(0.90, 0.91, 0.016, 0.014), ()),
        ),
        blocks=(
            OCRBlock(BlockType.HEADER, BoundingBox(0.15, 0.10, 0.14, 0.021), 0, 1),
            OCRBlock(BlockType.TEXT, BoundingBox(0.15, 0.40, 0.77, 0.35), 1, 2),
        ),
    )
    chapters = detect_chapters(result, 6)
    assert [title for _, title in chapters] == ["译者的话"]


def test_measure_page_is_resilient_to_multiline_paragraph_boxes() -> None:
    lines = (
        TextLine("之路。", BoundingBox(0.134, 0.10, 0.070, 0.017)),
        TextLine("品钦对于文学的兴趣始于大学时代" * 10, BoundingBox(0.131, 0.14, 0.770, 0.231)),
    )
    metrics = measure_page(lines)
    assert metrics is not None
    # Tiny 0.003 horizontal scan jitter must NOT be misclassified as a 2-char indent.
    assert not metrics.is_indented(lines[0])
    # A genuine 2-character indent (~0.048) MUST still be detected.
    indented = TextLine("新段落开始。", BoundingBox(0.185, 0.40, 0.50, 0.018))
    assert metrics.is_indented(indented)


def test_cross_page_continuation_merges_past_bottom_footnote_and_passes_check_epub() -> None:
    page0 = VerifiedPage(
        0,
        (
            "第一章",
            "本尼正巧路过东大街，忽想何不去拜访坐落在东大街上①",
            "①东大街：诺福克市的一条老街。",
        ),
        printed_label="1",
        line_boxes=(
            BoundingBox(0.15, 0.10, 0.14, 0.025),
            BoundingBox(0.14, 0.70, 0.78, 0.08),
            BoundingBox(0.14, 0.85, 0.48, 0.017),
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.FOOTNOTE),
    )
    page1 = VerifiedPage(
        1,
        (
            "他的老舰艇兄弟经常光顾的水手之墓酒吧。",
            "他穿过上有拱顶的商业市场。",
        ),
        printed_label="2",
        line_boxes=(
            BoundingBox(0.14, 0.10, 0.55, 0.020),
            BoundingBox(0.19, 0.14, 0.65, 0.020),
        ),
        line_roles=(LineRole.BODY, LineRole.BODY),
    )
    book = VerifiedBook(
        "测试书",
        (page0, page1),
        chapters=(VerifiedChapter("第一章 开端", 1, 0, "1"),),
    )

    flow = build_flow(book)
    assert len(flow.documents) == 1
    body_paras = [p for p in flow.documents[0].paragraphs if p.role is LineRole.BODY]
    assert len(body_paras) == 2
    assert body_paras[0].start_page == 0
    assert body_paras[0].end_page == 1
    assert "坐落在东大街上①他的老舰艇兄弟经常光顾的水手之墓酒吧。" in body_paras[0].text

    epub_bytes = build_epub(
        book,
        identifier="urn:test:cross-page-footnote",
        language="zh-CN",
        modified=_MODIFIED,
    )
    check_epub(epub_bytes, book)

    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as zf:
        nav = ET.fromstring(zf.read("OEBPS/nav.xhtml"))
        h1 = nav.find(".//x:h1", _XHTML)
        assert h1 is not None and h1.text == "目录"
        doc_html = zf.read("OEBPS/doc-000001.xhtml").decode("utf-8")
        assert "doc-noteref" in doc_html
        assert "doc-backlink" in doc_html
        assert "他的老舰艇兄弟经常光顾的水手之墓酒吧。" in doc_html


def test_extract_pdf_toc_missing_file_returns_empty(tmp_path: Path) -> None:
    assert extract_pdf_toc(tmp_path / "missing.pdf") == ()


def test_build_book_structure_prefers_pdf_outline_and_exports_clickable_toc(tmp_path: Path) -> None:
    store = SQLiteStore(tmp_path / "project.sqlite3")
    store.initialize()
    project_id = store.create_project("Outline Book", "book.pdf", "sha256-outline")
    for idx, text in enumerate(("第一页正文", "第一章内容", "第二章内容")):
        img = tmp_path / f"p{idx}.png"
        img.write_bytes(b"fake")
        store.add_page(project_id, idx, str(img), 100, 150)
        store.record_ocr(
            project_id,
            PageOCRResult(
                page_index=idx,
                engine="mineru",
                engine_version="1.0",
                lines=(OCRLine(text, BoundingBox(0.1, 0.2, 0.8, 0.02), ()),),
            ),
        )

    fake_pdf = tmp_path / "book.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4")
    fake_outline = (
        PdfTocItem(level=1, title="第一章 起点", page_index=1),
        PdfTocItem(level=2, title="第二节 延续", page_index=2),
    )
    with patch("scribeforge.pipeline.structure.extract_pdf_toc", return_value=fake_outline):
        structure = build_book_structure(
            store, project_id, engine="mineru", measure_ink_ratio=False, source_pdf=fake_pdf
        )
    report = persist_book_structure(store, project_id, structure, confirm_textless=False)
    assert report.chapter_source == "toc"
    assert [(ch.title, ch.level, ch.start_page_index, ch.source) for ch in structure.chapters] == [
        ("第一章 起点", 1, 1, "toc"),
        ("第二节 延续", 2, 2, "toc"),
    ]

    book = VerifiedBook(
        "Outline Book",
        tuple(VerifiedPage(i, (f"内容{i}。",)) for i in range(3)),
        chapters=tuple(
            VerifiedChapter(ch.title, ch.level, ch.start_page_index, ch.printed_page)
            for ch in structure.chapters
        ),
    )
    epub_bytes = build_epub(
        book,
        identifier="urn:test:pdf-outline",
        language="zh-CN",
        modified=_MODIFIED,
    )
    check_epub(epub_bytes, book)
    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as zf:
        nav = ET.fromstring(zf.read("OEBPS/nav.xhtml"))
        labels = [a.text for a in nav.findall(".//x:a", _XHTML)]
        assert labels == ["Front matter", "第一章 起点", "第二节 延续"]
    store.close()


def test_indented_passage_continues_across_page_turn_with_matching_indent() -> None:
    page0 = VerifiedPage(
        0,
        (
            "普通正文段落完整结束。",
            "今夜我将前往你在",
        ),
        printed_label="337",
        line_boxes=(
            BoundingBox(0.13, 0.20, 0.77, 0.08),
            BoundingBox(0.18, 0.75, 0.72, 0.08),
        ),
    )
    page1 = VerifiedPage(
        1,
        (
            "维托里奥萨的小舍，打开这节小小的心之豆荚。",
            "他没有求婚；但是坦白了他的爱。",
        ),
        printed_label="338",
        line_boxes=(
            BoundingBox(0.18, 0.10, 0.72, 0.08),
            BoundingBox(0.13, 0.22, 0.77, 0.08),
        ),
    )
    book = VerifiedBook("测试书", (page0, page1), chapters=(VerifiedChapter("第十一章", 1, 0),))
    flow = build_flow(book)
    assert len(flow.documents) == 1
    assert any("今夜我将前往你在维托里奥萨的小舍" in p.text for p in flow.documents[0].paragraphs)


def test_epub_verse_stylesheet_omits_left_border_and_forced_page_break() -> None:
    book = VerifiedBook(
        "诗集",
        (
            VerifiedPage(
                0,
                ("古老的东大街上夜夜是圣诞，\n水手们和他们的心上人个个都这么看。",),
                line_roles=(LineRole.VERSE,),
            ),
        ),
        chapters=(VerifiedChapter("第一章", 1, 0),),
    )
    for theme in (None, "modern-cjk-literary"):
        epub_bytes = build_epub(
            book,
            identifier="urn:test:verse-style",
            language="zh-CN",
            modified=_MODIFIED,
            theme=theme,
        )
        check_epub(epub_bytes, book)
        with zipfile.ZipFile(io.BytesIO(epub_bytes)) as zf:
            css = zf.read("OEBPS/styles/book.css").decode("utf-8")
            verse_block = css.split("div.verse {")[1].split("}")[0]
            assert "border-left" not in verse_block
            assert "page-break-inside" not in verse_block
            assert "font-style: italic" in verse_block


def test_closing_punctuation_line_does_not_merge_into_preceding_footnote() -> None:
    page = VerifiedPage(
        0,
        (
            "①即英文 Playboy，意为“花花公子”。",
            "?",
        ),
        line_roles=(LineRole.FOOTNOTE, LineRole.BODY),
    )
    book = VerifiedBook("测试书", (page,), chapters=(VerifiedChapter("第一章", 1, 0),))
    epub_bytes = build_epub(
        book,
        identifier="urn:test:closing-role",
        language="zh-CN",
        modified=_MODIFIED,
    )
    check_epub(epub_bytes, book)
