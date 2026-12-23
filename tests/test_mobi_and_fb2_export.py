"""Tests for native MOBI (.mobi) and FictionBook 2.0 (.fb2) exporters, checks, and CLI."""

from __future__ import annotations

import hashlib
import io
import struct
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

import scribeforge.cli as cli_module
from scribeforge.adapters.export_check import ExportIntegrityError, check_fb2, check_mobi
from scribeforge.adapters.fb2 import FB2_NS, build_fb2, write_fb2
from scribeforge.adapters.mobi import (
    build_mobi,
    palmdoc_compress,
    palmdoc_decompress,
    write_mobi,
)
from scribeforge.cli import run
from scribeforge.domain.content import (
    PageImageRole,
    VerifiedBook,
    VerifiedChapter,
    VerifiedImage,
    VerifiedInlineFigure,
    VerifiedPage,
)
from scribeforge.domain.ocr import BoundingBox
from scribeforge.domain.paragraphs import LineRole, TextLine
from scribeforge.export_receipt import verify_export_artifact
from scribeforge.storage.sqlite import SQLiteStore


def _png_bytes(color: tuple[int, int, int] = (200, 120, 40)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (24, 24), color=color).save(buf, format="PNG")
    return buf.getvalue()


def _sample_book() -> VerifiedBook:
    cover_bytes = _png_bytes((120, 80, 200))
    fig_bytes = _png_bytes((40, 180, 120))
    cover = VerifiedImage(
        page_index=0,
        file_name="page-0000.png",
        role=PageImageRole.COVER,
        data=cover_bytes,
        media_type="image/png",
        sha256=hashlib.sha256(cover_bytes).hexdigest(),
        alt="Cover illustration",
    )
    inline_fig = VerifiedInlineFigure(
        page_index=2,
        file_name="figure-0002-01.png",
        confirmation_id=1,
        run_id=1,
        block_index=0,
        reading_position=1,
        data=fig_bytes,
        media_type="image/png",
        sha256=hashlib.sha256(fig_bytes).hexdigest(),
        alt="Diagram",
        caption="图一：结构示意图",
    )
    page1_lines = (
        TextLine("第一章 序曲", BoundingBox(0.1, 0.1, 0.5, 0.05), role=LineRole.HEADING),
        TextLine(
            "这是带有 *斜体强调* 的第一段正文。",
            BoundingBox(0.1, 0.2, 0.8, 0.04),
            role=LineRole.BODY,
        ),
        TextLine("春眠不觉晓", BoundingBox(0.22, 0.3, 0.28, 0.04), role=LineRole.VERSE),
        TextLine("处处闻啼鸟", BoundingBox(0.22, 0.35, 0.28, 0.04), role=LineRole.VERSE),
    )
    page2_lines = (
        TextLine("第二章 续篇", BoundingBox(0.1, 0.1, 0.5, 0.05), role=LineRole.HEADING),
        TextLine(
            "引文内容在此呈现。", BoundingBox(0.18, 0.2, 0.70, 0.04), role=LineRole.BLOCKQUOTE
        ),
        TextLine(
            "眉批：版本异文记录。", BoundingBox(0.75, 0.3, 0.20, 0.04), role=LineRole.MARGINALIA
        ),
        TextLine(
            "① 本注见于民国刻本。", BoundingBox(0.1, 0.85, 0.70, 0.04), role=LineRole.FOOTNOTE
        ),
    )
    return VerifiedBook(
        title="多格式导出测试书",
        pages=(
            VerifiedPage(page_index=0, lines=()),
            VerifiedPage(
                page_index=1,
                lines=tuple(line.text for line in page1_lines),
                line_boxes=tuple(line.box for line in page1_lines),
                line_roles=tuple(line.role for line in page1_lines),
            ),
            VerifiedPage(
                page_index=2,
                lines=tuple(line.text for line in page2_lines),
                line_boxes=tuple(line.box for line in page2_lines),
                line_roles=tuple(line.role for line in page2_lines),
            ),
        ),
        chapters=(
            VerifiedChapter(title="第一章 序曲", level=1, page_index=1),
            VerifiedChapter(title="第二章 续篇", level=1, page_index=2),
        ),
        images=(cover,),
        inline_figures=(inline_fig,),
    )


def test_palmdoc_lz77_roundtrip_ascii_cjk_and_repetitions() -> None:
    samples = [
        b"Hello world! Hello world! Hello world! " * 20,
        "床前明月光，疑是地上霜。举头望明月，低头思故乡。".encode() * 15,
        bytes(range(256)),
        b"a b c d e f g h i j k l m n o p q r s t u v w x y z " * 10,
    ]
    for raw in samples:
        compressed = palmdoc_compress(raw)
        assert palmdoc_decompress(compressed) == raw


def test_build_and_write_mobi_passes_integrity_check(tmp_path: Path) -> None:
    book = _sample_book()
    out_path = tmp_path / "sample.mobi"
    written = write_mobi(
        book,
        out_path,
        identifier="urn:scribeforge:mobi-test",
        language="zh",
        modified=datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
        author="测试作者",
    )
    assert written == out_path
    data = out_path.read_bytes()
    assert data[60:68] == b"BOOKMOBI"
    check_mobi(data, book)


def test_check_mobi_rejects_corrupted_payload() -> None:
    book = _sample_book()
    data = build_mobi(
        book,
        identifier="urn:scribeforge:mobi-bad",
        language="zh",
        modified=datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
    )
    with pytest.raises(ExportIntegrityError, match="BOOKMOBI"):
        check_mobi(b"\x00" * 100, book)

    r0_offset = struct.unpack(">I", data[78:82])[0]
    mutated = bytearray(data)
    mutated[r0_offset + 4 : r0_offset + 8] = struct.pack(">I", 1)
    with pytest.raises(ExportIntegrityError, match="length"):
        check_mobi(bytes(mutated), book)


def test_build_and_write_fb2_preserves_semantics_and_images(tmp_path: Path) -> None:
    book = _sample_book()
    out_path = tmp_path / "sample.fb2"
    written = write_fb2(
        book,
        out_path,
        identifier="urn:scribeforge:fb2-test",
        language="zh",
        modified=datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
        author="Jane Doe",
    )
    assert written == out_path
    data = out_path.read_bytes()
    check_fb2(data, book)

    root = ET.fromstring(data)
    ns = {"fb": FB2_NS}
    assert root.find(".//fb:poem/fb:stanza/fb:v", ns) is not None
    assert root.find(".//fb:cite/fb:p", ns) is not None
    assert root.find(".//fb:emphasis", ns) is not None
    notes_body = root.find("fb:body[@name='notes']", ns)
    assert notes_body is not None
    assert "民国刻本" in "".join(notes_body.itertext())
    binaries = root.findall("fb:binary", ns)
    assert len(binaries) == 2


def test_check_fb2_rejects_malformed_or_tampered_xml() -> None:
    book = _sample_book()
    with pytest.raises(ExportIntegrityError, match="well-formed XML"):
        check_fb2(b"<FictionBook><unclosed>", book)

    data = build_fb2(
        book,
        identifier="urn:scribeforge:fb2-bad",
        language="zh",
        modified=datetime(2026, 5, 1, 12, 0, tzinfo=timezone.utc),
    )
    tampered = data.replace("多格式导出测试书".encode(), "篡改书名".encode())
    with pytest.raises(ExportIntegrityError, match="book-title"):
        check_fb2(tampered, book)


def test_cli_export_supports_mobi_and_fb2_with_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store_dir = tmp_path / "store"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("多格式CLI测试", "book.pdf", "a" * 64)
    book = _sample_book()

    def _assemble(_store: SQLiteStore, _project_id: int, *, include_page_furniture: bool):
        return book

    monkeypatch.setattr(cli_module, "assemble_verified_content", _assemble)

    for ext in (".mobi", ".fb2"):
        out_file = tmp_path / f"book{ext}"
        buf = io.StringIO()
        code = run(
            [
                "export",
                "--store",
                str(store_dir),
                "--out",
                str(out_file),
                "--language",
                "zh",
                "--modified",
                "2026-05-01T12:00:00Z",
            ],
            stdout=buf,
        )
        assert code == 0
        assert out_file.exists()
        receipt_check = verify_export_artifact(out_file)
        assert receipt_check["status"] == "consistent"
