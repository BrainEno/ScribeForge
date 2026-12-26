"""Tests for literature-focused reflowable EPUB, MOBI, and DOCX export pipeline."""

from __future__ import annotations

import io
import zipfile
from datetime import datetime, timezone
from xml.etree import ElementTree as ET

from scribeforge.adapters.docx import build_docx
from scribeforge.adapters.epub import build_epub
from scribeforge.adapters.export_check import check_docx, check_epub, check_mobi
from scribeforge.adapters.mobi import build_mobi, palmdoc_decompress
from scribeforge.domain.content import VerifiedBook, VerifiedChapter, VerifiedPage
from scribeforge.domain.flow import CHAPTER_LAYOUT, PAGE_LAYOUT, build_flow
from scribeforge.domain.ocr import PageDirection
from scribeforge.domain.paragraphs import LineRole, TextLine, assemble_paragraphs, is_scene_break
from scribeforge.domain.reading_audit import audit_reading_experience

_MODIFIED = datetime(2026, 12, 26, 6, 0, 0, tzinfo=timezone.utc)


def _extract_mobi_html(data: bytes) -> str:
    import struct

    num_records = struct.unpack(">H", data[76:78])[0]
    offsets = [struct.unpack(">I", data[78 + i * 8 : 82 + i * 8])[0] for i in range(num_records)]
    records = [
        data[offsets[i] : (offsets[i + 1] if i + 1 < num_records else len(data))]
        for i in range(num_records)
    ]
    compression, _unused, _text_len, text_record_count, _rec_size = struct.unpack(
        ">HHIHH", records[0][:12]
    )
    chunks = [
        palmdoc_decompress(rec) if compression == 2 else rec
        for rec in records[1 : 1 + text_record_count]
    ]
    return b"".join(chunks).decode("utf-8")


def test_scene_break_ornaments_never_merge_into_prose() -> None:
    assert is_scene_break("* * *")
    assert is_scene_break("— — —")
    assert is_scene_break("◇")
    assert is_scene_break("※")
    assert not is_scene_break("-")
    assert not is_scene_break("普通正文句子。")

    lines = (
        TextLine("夜色沉沉地压在码头上，远处的汽笛响了一声"),
        TextLine("* * *"),
        TextLine("第二天清晨，他又回到了东大街。"),
    )
    paragraphs = assemble_paragraphs(lines, PageDirection.HORIZONTAL_LR)
    assert [p.text for p in paragraphs] == [
        "夜色沉沉地压在码头上，远处的汽笛响了一声",
        "* * *",
        "第二天清晨，他又回到了东大街。",
    ]


def test_scene_break_at_page_boundary_prevents_cross_page_merge() -> None:
    book = VerifiedBook(
        "测试小说",
        (
            VerifiedPage(0, ("她推开门望向漆黑的走廊", "* * *")),
            VerifiedPage(1, ("多年以后他依然记得那个冬夜。",)),
        ),
        chapters=(VerifiedChapter("第一章", 1, 0),),
    )
    flow = build_flow(book)
    assert len(flow.documents) == 1
    assert [p.text for p in flow.documents[0].paragraphs] == [
        "她推开门望向漆黑的走廊",
        "* * *",
        "多年以后他依然记得那个冬夜。",
    ]


def test_chapterless_book_with_chapter_layout_reflows_continuously() -> None:
    book = VerifiedBook(
        "无目录老扫描诗集",
        (
            VerifiedPage(0, ("那年冬天雪下得很大，街灯昏黄得像旧照片里的",)),
            VerifiedPage(1, ("褪色光晕，行人裹紧大衣匆匆穿过广场。",)),
            VerifiedPage(2, ("第二段在第三页重新开始。",)),
        ),
        chapters=(),
    )
    flow = build_flow(book, layout=CHAPTER_LAYOUT)
    assert flow.layout == CHAPTER_LAYOUT
    assert len(flow.documents) == 1
    assert flow.documents[0].paragraphs[0].text == (
        "那年冬天雪下得很大，街灯昏黄得像旧照片里的褪色光晕，行人裹紧大衣匆匆穿过广场。"
    )
    assert (
        flow.documents[0].paragraphs[0].start_page,
        flow.documents[0].paragraphs[0].end_page,
    ) == (
        0,
        1,
    )
    epub_bytes = build_epub(
        book,
        identifier="urn:test:chapterless-reflow",
        language="zh-CN",
        modified=_MODIFIED,
        layout=CHAPTER_LAYOUT,
    )
    check_epub(epub_bytes, book, layout=CHAPTER_LAYOUT)


def test_mobi_supports_linked_footnotes_zh_toc_and_borderless_verse() -> None:
    book = VerifiedBook(
        "文学合集",
        (
            VerifiedPage(
                0,
                (
                    "第一章",
                    "他在信中提到了花花公子①这个词。",
                    "①即英文 Playboy。",
                    "* * *",
                    "风吹过寂静的港口，\n灯塔在雾里微微闪烁。",
                ),
                line_roles=(
                    LineRole.HEADING,
                    LineRole.BODY,
                    LineRole.FOOTNOTE,
                    LineRole.BODY,
                    LineRole.VERSE,
                ),
            ),
            VerifiedPage(
                1,
                ("第二章", "故事在雨声里继续。"),
                line_roles=(LineRole.HEADING, LineRole.BODY),
            ),
        ),
        chapters=(
            VerifiedChapter("第一章", 1, 0),
            VerifiedChapter("第二章", 1, 1),
        ),
    )
    mobi_bytes = build_mobi(
        book,
        identifier="urn:test:mobi-lit",
        language="zh-CN",
        modified=_MODIFIED,
        layout=CHAPTER_LAYOUT,
    )
    check_mobi(mobi_bytes, book, layout=CHAPTER_LAYOUT)
    html = _extract_mobi_html(mobi_bytes)
    assert "<h1>目录</h1>" in html
    assert '<section class="footnotes">' in html
    assert "footnote-backlink" in html
    assert 'class="scene-break"' in html
    assert "border-left" not in html
    assert "font-style: italic" in html


def test_docx_reflow_layout_merges_cross_page_paragraphs_and_formats_poetry() -> None:
    book = VerifiedBook(
        "纯文字排版本",
        (
            VerifiedPage(
                0,
                (
                    "第一章",
                    "旧书扫描件的这一句话在第一页底部还没有写完",
                ),
                line_roles=(LineRole.HEADING, LineRole.BODY),
            ),
            VerifiedPage(
                1,
                (
                    "而在第二页开头自然衔接着继续下去。",
                    "* * *",
                    "古老的东大街上夜夜是圣诞，\n水手们和他们的心上人个个都这么看。",
                ),
                line_roles=(LineRole.BODY, LineRole.BODY, LineRole.VERSE),
            ),
            VerifiedPage(
                2,
                ("第二章", "新的一章才需要分页。"),
                line_roles=(LineRole.HEADING, LineRole.BODY),
            ),
        ),
        chapters=(
            VerifiedChapter("第一章", 1, 0),
            VerifiedChapter("第二章", 1, 2),
        ),
    )
    # Chapter-reflow pure-text Word: only 1 page break (between Chapter 1 and Chapter 2), NOT 2!
    docx_reflow = build_docx(
        book,
        identifier="urn:test:docx-reflow",
        language="zh-CN",
        modified=_MODIFIED,
        layout=CHAPTER_LAYOUT,
    )
    check_docx(docx_reflow, book, layout=CHAPTER_LAYOUT)
    with zipfile.ZipFile(io.BytesIO(docx_reflow)) as zf:
        doc_xml = zf.read("word/document.xml").decode("utf-8")
    assert doc_xml.count('w:type="page"') == 1
    assert "旧书扫描件的这一句话在第一页底部还没有写完而在第二页开头自然衔接着继续下去。" in doc_xml
    assert "<w:i/>" in doc_xml
    assert "<w:br/>" in doc_xml
    assert 'w:val="center"' in doc_xml

    # Historical facsimile layout still works verbatim.
    docx_page = build_docx(
        book,
        identifier="urn:test:docx-page",
        language="zh-CN",
        modified=_MODIFIED,
        layout=PAGE_LAYOUT,
    )
    check_docx(docx_page, book, layout=PAGE_LAYOUT)
    with zipfile.ZipFile(io.BytesIO(docx_page)) as zf:
        root = ET.fromstring(zf.read("word/document.xml"))
    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
    page_breaks = [
        br
        for br in root.findall(".//w:br", ns)
        if br.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}type") == "page"
    ]
    assert len(page_breaks) == 2


def test_reading_experience_audit_reports_metrics_and_warnings() -> None:
    book = VerifiedBook(
        "体检样本",
        (
            VerifiedPage(
                0,
                (
                    "第一章",
                    "这段话跨页还没有结束①",
                    "①注释内容。",
                ),
                line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.FOOTNOTE),
            ),
            VerifiedPage(
                1,
                (
                    "在下一页顺利结束。",
                    "* * *",
                    "一行诗\n二行诗",
                ),
                line_roles=(LineRole.BODY, LineRole.BODY, LineRole.VERSE),
            ),
        ),
        chapters=(VerifiedChapter("第一章", 1, 0),),
    )
    report = audit_reading_experience(book, layout=CHAPTER_LAYOUT)
    assert report.is_reflowable is True
    assert report.document_count == 1
    assert report.cross_page_merged_paragraphs == 1
    assert report.footnote_blocks == 1
    assert report.footnote_linked_refs == 1
    assert report.footnote_unlinked == 0
    assert report.verse_blocks == 1
    assert report.scene_break_blocks == 1
    assert report.warnings == ()

    # Facsimile layout triggers an actionable reflow warning on multi-page books.
    facsimile_report = audit_reading_experience(book, layout=PAGE_LAYOUT)
    assert facsimile_report.is_reflowable is False
    assert any("per-page facsimile layout" in w for w in facsimile_report.warnings)
    assert facsimile_report.to_dict()["layout"] == PAGE_LAYOUT
