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


# ---------------------------------------------------------------------------
# Engineering rework tests: independent PalmDOC decoder, MOBI6 binary audit,
# strict FB2 2.0 structural checks, and 4-format CLI E2E + atomic cleanup
# ---------------------------------------------------------------------------


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _independent_palmdoc_decode(payload: bytes) -> bytes:
    """Independent reference PalmDOC LZ77 decoder (not using scribeforge.adapters.mobi)."""

    out = bytearray()
    pos = 0
    total = len(payload)
    while pos < total:
        token = payload[pos]
        pos += 1
        if token == 0x00 or (0x09 <= token <= 0x7F):
            out.append(token)
        elif 0x01 <= token <= 0x08:
            if pos + token > total:
                raise ValueError("truncated literal run")
            out.extend(payload[pos : pos + token])
            pos += token
        elif 0x80 <= token <= 0xBF:
            if pos >= total:
                raise ValueError("truncated distance-length pair")
            pair = (token << 8) | payload[pos]
            pos += 1
            distance = (pair >> 3) & 0x07FF
            length = (pair & 0x0007) + 3
            if distance == 0 or distance > len(out):
                raise ValueError("invalid back-reference distance")
            for _ in range(length):
                out.append(out[-distance])
        else:
            out.append(0x20)
            out.append(token ^ 0x80)
    return bytes(out)


def test_palmdoc_stress_with_independent_decoder() -> None:
    """Stress-test PalmDOC LZ77 across 10 edge cases with an independent decoder."""

    cases = [
        b"",
        b"X",
        b"Simple ASCII prose with spaces and punctuation. " * 20,
        "古籍数字化与繁简校对测试：床前明月光，疑是地上霜。".encode() * 50,
        "吾輩は猫である。名前はまだ無い。".encode() * 40,
        b"A" * 4096,
        ("长章节多记录测试" * 2000).encode("utf-8"),  # > 40KB CJK
        bytes(range(256)) * 4,
        # Exact max back-reference distance = 2047 bytes:
        b"XYZ1234567" + b"a" * (2047 - 10) + b"XYZ1234567",
    ]
    for raw in cases:
        compressed = palmdoc_compress(raw)
        assert _independent_palmdoc_decode(compressed) == raw
        assert palmdoc_decompress(compressed) == raw

    # Corrupt/truncated inputs must fail loudly.
    with pytest.raises(ValueError):
        palmdoc_decompress(b"\x80")  # truncated 2-byte back-ref
    with pytest.raises(ValueError):
        palmdoc_decompress(b"\x80\x08")  # distance 1 on empty output


def test_mobi6_multirecord_utf8_boundaries_headers_and_multi_image_recindex() -> None:
    """Verify MOBI6 header offsets, UTF-8 record boundaries, EXTH, and multi-image recindex."""

    from scribeforge.adapters.export_check import ExportIntegrityError, check_mobi
    from scribeforge.domain.content import VerifiedChapter, VerifiedInlineFigure

    cover_bytes = _png_bytes((220, 200, 180))
    plate_bytes = _png_bytes((180, 210, 190))
    fig_bytes = _png_bytes((190, 190, 220))

    cover = VerifiedImage(
        0, "cover.png", "image/png", PageImageRole.COVER, _sha(cover_bytes), cover_bytes, alt="封面"
    )
    plate = VerifiedImage(
        1,
        "plate.png",
        "image/png",
        PageImageRole.FIGURE,
        _sha(plate_bytes),
        plate_bytes,
        alt="插图一",
        caption="古籍插图说明",
    )
    inline_fig = VerifiedInlineFigure(
        page_index=2,
        run_id=1,
        block_index=0,
        confirmation_id=10,
        file_name="inline-fig.png",
        media_type="image/png",
        sha256=_sha(fig_bytes),
        data=fig_bytes,
        alt="内文附图",
        caption="内文图注",
        reading_position=1,
    )
    # Long CJK text > 10KB forces >= 3 PalmDOC text records so UTF-8 boundary splitting is tested.
    long_cjk_lines = tuple(
        f"第{i}段：古籍原文繁简对照与校勘记实，确保多记录边界不截断汉字。" for i in range(120)
    )
    book = VerifiedBook(
        "多记录多图古籍测试",
        (
            VerifiedPage(0, ()),
            VerifiedPage(1, ()),
            VerifiedPage(2, long_cjk_lines[:60]),
            VerifiedPage(3, long_cjk_lines[60:]),
        ),
        chapters=(VerifiedChapter("上卷", 1, 2), VerifiedChapter("下卷", 1, 3)),
        images=(cover, plate),
        inline_figures=(inline_fig,),
    )
    data = build_mobi(
        book,
        identifier="urn:scribeforge:mobi-audit",
        language="zh",
        modified=datetime(2026, 1, 1, tzinfo=timezone.utc),
        author="测试作者",
    )

    # Parse PalmDB header independently.
    assert data[60:68] == b"BOOKMOBI"
    num_records = struct.unpack(">H", data[76:78])[0]
    offsets = [struct.unpack(">I", data[78 + i * 8 : 82 + i * 8])[0] for i in range(num_records)]
    records = [
        data[offsets[i] : (offsets[i + 1] if i + 1 < num_records else len(data))]
        for i in range(num_records)
    ]
    rec0 = records[0]
    comp, _, text_len, text_rec_count, rec_size = struct.unpack(">HHIHH", rec0[:12])
    assert comp == 2 and rec_size == 4096
    assert text_rec_count >= 3

    # Verify exact MOBI6 header offsets 0x50..0xF7.
    assert struct.unpack(">I", rec0[0x50:0x54])[0] == 1 + text_rec_count
    assert struct.unpack(">I", rec0[0x6C:0x70])[0] == 1 + text_rec_count  # first_image_index
    assert struct.unpack(">I", rec0[0x80:0x84])[0] == 0x40  # EXTH flag
    assert struct.unpack(">HH", rec0[0xC0:0xC4]) == (1, text_rec_count + 3)
    fcis_idx = struct.unpack(">I", rec0[0xC8:0xCC])[0]
    flis_idx = struct.unpack(">I", rec0[0xD0:0xD4])[0]
    assert records[flis_idx][:4] == b"FLIS"
    assert records[fcis_idx][:4] == b"FCIS"
    assert records[-1] == b"\xe9\x8e\x0d\x0a"

    # Every text record must decode independently via the independent PalmDOC decoder & UTF-8.
    decompressed_chunks = [_independent_palmdoc_decode(r) for r in records[1 : 1 + text_rec_count]]
    for chunk in decompressed_chunks:
        assert len(chunk) <= 4096
        chunk.decode("utf-8")  # must not split any multi-byte UTF-8 CJK char!
    html = b"".join(decompressed_chunks).decode("utf-8")
    assert len(b"".join(decompressed_chunks)) == text_len
    assert "<mbp:pagebreak/>" in html
    assert 'recindex="00002"' in html  # plate (cover is 00001)
    assert 'recindex="00003"' in html  # inline figure
    assert "古籍插图说明" in html and "内文图注" in html

    # Imageless MOBI must set first_image_index to 0xFFFFFFFF.
    imageless = VerifiedBook("无图测试", (VerifiedPage(0, ("仅有正文。",)),))
    imageless_data = build_mobi(
        imageless,
        identifier="urn:scribeforge:imageless",
        language="en",
        modified=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    img_rec0_off = struct.unpack(">I", imageless_data[78:82])[0]
    img_rec1_off = struct.unpack(">I", imageless_data[86:90])[0]
    assert (
        struct.unpack(">I", imageless_data[img_rec0_off + 0x6C : img_rec0_off + 0x70])[0]
        == 0xFFFFFFFF
    )
    assert img_rec1_off > img_rec0_off

    # Corrupting EOF record must be rejected by check_mobi.
    with pytest.raises(ExportIntegrityError):
        check_mobi(data[:-4] + b"\x00\x00\x00\x00", book)


def test_fb2_strict_structural_verification_and_negative_controls() -> None:
    """Verify FB2 2.0 metadata order, footnote bijectivity, semantic tags, and corrupt rejection."""

    import xml.etree.ElementTree as ET

    from scribeforge.adapters.export_check import ExportIntegrityError, check_fb2
    from scribeforge.domain.content import VerifiedChapter
    from scribeforge.domain.paragraphs import LineRole

    cover_bytes = _png_bytes((210, 195, 175))
    cover = VerifiedImage(
        0, "cover.png", "image/png", PageImageRole.COVER, _sha(cover_bytes), cover_bytes, alt="封面"
    )
    texts = (
        "第一章",
        "日本語と中文と *English* 混排。",
        "春眠不觉晓",
        "处处闻啼鸟",
        "引文一段。",
        "① 第一条脚注。",
    )
    roles = (
        LineRole.HEADING,
        LineRole.BODY,
        LineRole.VERSE,
        LineRole.VERSE,
        LineRole.BLOCKQUOTE,
        LineRole.FOOTNOTE,
    )
    book = VerifiedBook(
        "FB2 严格校验",
        (VerifiedPage(0, ()), VerifiedPage(1, texts, line_roles=roles)),
        chapters=(VerifiedChapter("第一章", 1, 1),),
        images=(cover,),
    )
    fb2_bytes = build_fb2(
        book,
        identifier="urn:scribeforge:fb2-strict",
        language="ja",
        modified=datetime(2026, 1, 1, tzinfo=timezone.utc),
        author="夏目 漱石",
    )
    root = ET.fromstring(fb2_bytes)
    ns = {"fb": "http://www.gribuser.ru/xml/fictionbook/2.0"}
    title_children = [el.tag.split("}")[-1] for el in root.find("fb:description/fb:title-info", ns)]  # type: ignore[union-attr]
    assert title_children == ["genre", "author", "book-title", "coverpage", "lang"]
    doc_children = [
        el.tag.split("}")[-1] for el in root.find("fb:description/fb:document-info", ns)
    ]  # type: ignore[union-attr]
    assert doc_children == ["author", "program-used", "date", "src-ocr", "id", "version"]

    # Negative control 1: dangling footnote link must fail check_fb2.
    broken_note = fb2_bytes.replace(b'id="note-1"', b'id="note-999"')
    with pytest.raises(ExportIntegrityError):
        check_fb2(broken_note, book)

    # Negative control 2: unreferenced extra binary must fail check_fb2.
    extra_bin = fb2_bytes.replace(
        b"</FictionBook>",
        b'<binary id="orphan.png" content-type="image/png">AAAA</binary></FictionBook>',
    )
    with pytest.raises(ExportIntegrityError):
        check_fb2(extra_bin, book)

    # Negative control 3: reordered/corrupted text must fail check_fb2.
    corrupted_text = fb2_bytes.replace(
        b"\xe6\x98\xa5\xe7\x9c\xa0\xe4\xb8\x8d\xe8\xa7\x89\xe6\x99\x93", b"WRONG"
    )
    with pytest.raises(ExportIntegrityError):
        check_fb2(corrupted_text, book)


def test_cli_export_all_four_formats_receipts_and_atomic_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End-to-end CLI export + verify-export across .epub, .mobi, .fb2, .docx + failure cleanup."""

    import json

    store_dir = tmp_path / "book.scribeforge"
    store = SQLiteStore(store_dir / "project.sqlite3")
    store.initialize()
    store.create_project("四格式测试", "/tmp/book.pdf", "a" * 64)
    book = _sample_book()

    def _assemble(_store: SQLiteStore, _project_id: int, *, include_page_furniture: bool):
        return book

    monkeypatch.setattr(cli_module, "assemble_verified_content", _assemble)

    for ext in (".epub", ".mobi", ".fb2", ".docx"):
        out_file = tmp_path / f"out{ext}"
        stdout = io.StringIO()
        rc = run(
            [
                "export",
                "--store",
                str(store_dir),
                "--out",
                str(out_file),
                "--language",
                "zh",
                "--modified",
                "2026-01-01T00:00:00Z",
                "--json",
            ],
            stdout=stdout,
        )
        assert rc == 0, f"CLI export failed for {ext}"
        assert out_file.is_file()
        report = json.loads(stdout.getvalue())
        assert report["pages"] == len(book.pages)
        assert report["output"] == str(out_file)
        if ext in (".epub", ".mobi", ".fb2"):
            assert report["images"] == len(book.images)
            assert report["cover_image"] is not None
        else:
            assert report["images"] == 0
        verified = verify_export_artifact(out_file, expected_source="a" * 64)
        assert verified["status"] == "consistent"

        # Corrupting the exported file must fail receipt verification.
        saved = out_file.read_bytes()
        out_file.write_bytes(saved + b"CORRUPT")
        corrupt_check = verify_export_artifact(out_file, expected_source="a" * 64)
        assert corrupt_check["status"] != "consistent"
        out_file.write_bytes(saved)

    # Unsupported extension must fail cleanly without creating any partial output file.
    bad_file = tmp_path / "bad.azw3"
    rc_bad = run(
        ["export", "--store", str(store_dir), "--out", str(bad_file)], stdout=io.StringIO()
    )
    assert rc_bad != 0
    assert not bad_file.exists()
    assert not bad_file.with_name(f".{bad_file.name}.tmp").exists()
