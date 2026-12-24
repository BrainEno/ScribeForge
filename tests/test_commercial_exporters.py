"""Unit and end-to-end verification tests for commercial multi-format exporters."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pypdfium2 as pdfium

from scribeforge.adapters.commercial_exporters import (
    CommercialBookDocument,
    build_commercial_docx,
    build_commercial_epub3,
    build_commercial_markdown,
    build_commercial_mobi,
    build_html5_web_reader,
    build_print_ready_pdf,
    export_commercial_release_suite,
)
from scribeforge.domain.book_release_bundle_builder import BookReleaseMetadata
from scribeforge.storage.commercial_store import CommercialEditorialStore


def _sample_book_doc(*, theme_id: str = "modern-cjk-literary") -> CommercialBookDocument:
    metadata = BookReleaseMetadata(
        title="江南旧事",
        subtitle="晚清书肆考",
        authors=("周作人", "郑振铎"),
        publisher="ScribeForge Press",
        language_iso639="zh-CN",
        isbn13="9787101000016",
        description="一部关于江南藏书与版刻史的精校本。",
    )
    blocks = [
        {"page_index": 0, "block_type": "header", "text": "江南旧事"},
        {"page_index": 0, "block_type": "heading", "text": "第一章 运河书肆"},
        {
            "page_index": 0,
            "block_type": "body",
            "text": "清明细雨如丝，码头木船散发着松木与墨香[1]。",
        },
        {
            "page_index": 0,
            "block_type": "table",
            "text": "表 1 藏书统计",
            "table_rows": [
                ["书坊", "卷数"],
                ["扫叶山房", "120"],
                ["商务印书馆", "340"],
            ],
        },
        {
            "page_index": 0,
            "block_type": "footnote",
            "text": "[1] 参见《清代江南书坊考》卷二。",
        },
        {"page_index": 1, "block_type": "heading", "text": "第二章 刻本流变"},
        {
            "page_index": 1,
            "block_type": "body",
            "text": "木刻雕版与石印铅字在十九世纪末交替并存，留下珍贵史料。",
        },
    ]
    return CommercialBookDocument.from_blocks(
        metadata=metadata,
        blocks=blocks,
        theme_id=theme_id,
        trim_size="A5",
    )


def test_individual_commercial_exporters_produce_valid_artifacts(tmp_path: Path) -> None:
    doc = _sample_book_doc(theme_id="classic-cjk-vertical")

    # 1. EPUB 3 (vertical-rl + footnotes + table + mimetype uncompressed first)
    epub_bytes = build_commercial_epub3(doc)
    epub_path = tmp_path / "book.epub"
    epub_path.write_bytes(epub_bytes)
    with zipfile.ZipFile(epub_path, "r") as zf:
        names = zf.namelist()
        assert names[0] == "mimetype"
        assert zf.getinfo("mimetype").compress_type == zipfile.ZIP_STORED
        assert "OEBPS/package.opf" in names
        assert "OEBPS/nav.xhtml" in names
        assert "OEBPS/styles/theme.css" in names
        opf = zf.read("OEBPS/package.opf").decode("utf-8")
        assert 'page-progression-direction="rtl"' in opf
        ch1 = zf.read("OEBPS/ch001.xhtml").decode("utf-8")
        assert 'epub:type="noteref"' in ch1
        assert 'epub:type="footnote"' in ch1
        assert "扫叶山房" in ch1

    # 2. Print-ready PDF verified by pypdfium2
    pdf_bytes, page_count = build_print_ready_pdf(doc, dpi=100)
    assert pdf_bytes.startswith(b"%PDF-")
    assert page_count >= 3  # title page + 2 chapters
    pdf_path = tmp_path / "print.pdf"
    pdf_path.write_bytes(pdf_bytes)
    pdf_doc = pdfium.PdfDocument(str(pdf_path))
    try:
        assert len(pdf_doc) == page_count
    finally:
        pdf_doc.close()

    # 3. HTML5 Web Reader
    html5 = build_html5_web_reader(doc)
    assert "<!DOCTYPE html>" in html5
    assert "第一章 运河书肆" in html5
    assert "sfFilter" in html5

    # 4. Markdown
    md = build_commercial_markdown(doc)
    assert 'title: "江南旧事"' in md
    assert "| 书坊 | 卷数 |" in md
    assert "[^ch001-1]:" in md

    # 5. DOCX
    docx_bytes = build_commercial_docx(doc)
    docx_path = tmp_path / "book.docx"
    docx_path.write_bytes(docx_bytes)
    with zipfile.ZipFile(docx_path, "r") as zf:
        assert "word/document.xml" in zf.namelist()
        xml_text = zf.read("word/document.xml").decode("utf-8")
        assert "<w:tbl>" in xml_text
        assert "江南旧事" in xml_text

    # 6. MOBI
    mobi_bytes = build_commercial_mobi(doc)
    assert len(mobi_bytes) > 512
    assert b"BOOKMOBI" in mobi_bytes[:128]


def test_export_commercial_release_suite_verifies_bundle_and_persists(tmp_path: Path) -> None:
    doc = _sample_book_doc()
    out_dir = tmp_path / "release_bundle"
    store = CommercialEditorialStore(tmp_path / "project.db")

    result = export_commercial_release_suite(
        doc,
        out_dir,
        formats=("epub3", "pdf_print", "html5", "docx", "mobi", "markdown", "unknown_fmt"),
        preflight_score=97.5,
        preflight_gate="PASS",
        store=store,
        project_id=1,
        pdf_dpi=96,
    )

    assert len(result.artifacts) == 6
    assert len(result.warnings) == 1
    assert result.verification.valid is True
    assert result.verification.onix_valid is True
    assert result.persisted_record is not None
    assert result.persisted_record.preflight_passed is True
    assert (out_dir / "release_manifest.json").exists()

    payload = result.to_dict()
    assert payload["verification"]["valid"] is True
    assert len(payload["artifacts"]) == 6
    assert len(store.list_release_bundles(1)) == 1
