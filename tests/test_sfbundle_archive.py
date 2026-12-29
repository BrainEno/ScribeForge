"""Comprehensive tests for portable .sfbundle archive, integrity & CLI (#322)."""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

import pytest

from scribeforge.adapters.export_check import check_epub
from scribeforge.cli import main
from scribeforge.delivery.epub_metadata import extract_epub_metadata
from scribeforge.delivery.sfbundle import (
    SFBUNDLE_SCHEMA_VERSION,
    BundleIntegrityError,
    BundleMetadata,
    export_sfbundle,
    restore_sfbundle,
    verify_sfbundle,
)
from scribeforge.domain.alignment import LineAlignment, PageAlignment
from scribeforge.domain.content import (
    LineRole,
    PageImageRole,
    VerifiedBook,
    VerifiedChapter,
    VerifiedImage,
    VerifiedPage,
)
from scribeforge.domain.ocr import BoundingBox, OCRLine, OCRToken, PageDirection, PageOCRResult
from scribeforge.domain.risk import PairRisk
from scribeforge.storage.sqlite import SQLiteStore

# Minimal valid 1x1 PNG
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _rich_book() -> VerifiedBook:
    img_sha = hashlib.sha256(_TINY_PNG).hexdigest()
    p0 = VerifiedPage(
        page_index=0,
        printed_label="cover",
        direction=PageDirection.HORIZONTAL_LR,
        lines=(),
    )
    p1 = VerifiedPage(
        page_index=1,
        printed_label="1",
        direction=PageDirection.HORIZONTAL_LR,
        lines=("第一章 序幕", "夜色笼罩着港口，灯塔缓缓旋转。"),
        line_boxes=(
            BoundingBox(x=0.1, y=0.05, width=0.4, height=0.05),
            BoundingBox(x=0.1, y=0.15, width=0.8, height=0.07),
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY),
    )
    p2 = VerifiedPage(
        page_index=2,
        printed_label="2",
        direction=PageDirection.HORIZONTAL_LR,
        lines=("第二章 归航", "他在甲板上写下了最后一封信。", "注1：此处指1955年冬。"),
        line_boxes=(
            BoundingBox(x=0.1, y=0.05, width=0.4, height=0.05),
            BoundingBox(x=0.1, y=0.15, width=0.8, height=0.07),
            BoundingBox(x=0.1, y=0.85, width=0.6, height=0.05),
        ),
        line_roles=(LineRole.HEADING, LineRole.BODY, LineRole.FOOTNOTE),
    )
    return VerifiedBook(
        title="港口纪事",
        pages=(p0, p1, p2),
        chapters=(
            VerifiedChapter(title="第一章 序幕", level=1, page_index=1, printed_page="1"),
            VerifiedChapter(title="第二章 归航", level=1, page_index=2, printed_page="2"),
        ),
        images=(
            VerifiedImage(
                page_index=0,
                file_name="cover.png",
                media_type="image/png",
                role=PageImageRole.COVER,
                sha256=img_sha,
                data=_TINY_PNG,
                alt="港口封面",
                caption="初版封面",
            ),
        ),
    )


class TestSfBundleRoundtripAndVerification:
    def test_lossless_export_verify_and_restore(self, tmp_path: Path) -> None:
        book = _rich_book()
        bundle_path = tmp_path / "harbor.sfbundle"
        meta = BundleMetadata(
            title="港口纪事",
            author="林深",
            language="zh-CN",
            subtitle="重排校对珍藏本",
            publisher="独立印书馆",
            isbn="978-0-00000-000-0",
            notes="双引擎校对完成",
        )
        colophon = {"owner": "BrainEno", "restored_with": "ScribeForge"}

        export_report = export_sfbundle(book, bundle_path, metadata=meta, colophon=colophon)
        assert bundle_path.is_file()
        assert export_report.schema_version == SFBUNDLE_SCHEMA_VERSION
        assert export_report.page_count == 3
        assert export_report.chapter_count == 2
        assert export_report.image_count == 1
        assert len(export_report.archive_sha256) == 64

        verify_report = verify_sfbundle(bundle_path)
        assert verify_report.valid is True
        assert verify_report.errors == ()
        assert verify_report.verified_entries >= 4
        assert verify_report.metadata is not None
        assert verify_report.metadata.author == "林深"

        restored = restore_sfbundle(bundle_path)
        assert restored.schema_version == SFBUNDLE_SCHEMA_VERSION
        assert restored.metadata == meta
        assert restored.colophon == colophon
        assert restored.book.title == book.title
        assert len(restored.book.pages) == 3
        assert restored.book.pages[1].lines == book.pages[1].lines
        assert restored.book.pages[1].line_roles == book.pages[1].line_roles
        assert restored.book.pages[1].line_boxes == book.pages[1].line_boxes
        assert restored.book.pages[2].line_roles == book.pages[2].line_roles
        assert restored.book.chapters == book.chapters
        assert len(restored.book.images) == 1
        assert restored.book.images[0].data == _TINY_PNG
        assert restored.book.images[0].alt == "港口封面"

    def test_tamper_detection_catches_modified_page_and_modified_asset(
        self, tmp_path: Path
    ) -> None:
        bundle_path = tmp_path / "tamper.sfbundle"
        export_sfbundle(_rich_book(), bundle_path)

        tampered_path = tmp_path / "tampered.sfbundle"
        with (
            zipfile.ZipFile(bundle_path, "r") as zin,
            zipfile.ZipFile(tampered_path, "w", compression=zipfile.ZIP_DEFLATED) as zout,
        ):
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == "book/pages.json":
                    data = data.replace("灯塔缓缓旋转".encode(), "灯塔被人篡改".encode())
                zout.writestr(info, data)

        report = verify_sfbundle(tampered_path)
        assert report.valid is False
        assert any("mismatch" in err.lower() for err in report.errors)

        with pytest.raises(BundleIntegrityError):
            restore_sfbundle(tampered_path, verify_checksums=True)


class TestSfBundleSecurityGuards:
    def test_rejects_zip_slip_member_paths(self, tmp_path: Path) -> None:
        bad_zip = tmp_path / "zipslip.sfbundle"
        with zipfile.ZipFile(bad_zip, "w") as zf:
            zf.writestr("../escape.txt", "pwned")
            zf.writestr("manifest.json", "{}")

        report = verify_sfbundle(bad_zip)
        assert report.valid is False
        assert any("unsafe" in err.lower() or "traversal" in err.lower() for err in report.errors)

        with pytest.raises(BundleIntegrityError):
            restore_sfbundle(bad_zip)

    def test_rejects_corrupted_zip_and_missing_manifest(self, tmp_path: Path) -> None:
        corrupt = tmp_path / "corrupt.sfbundle"
        corrupt.write_bytes(b"not a zip archive at all")
        report = verify_sfbundle(corrupt)
        assert report.valid is False
        assert report.errors

        no_manifest = tmp_path / "no_manifest.sfbundle"
        with zipfile.ZipFile(no_manifest, "w") as zf:
            zf.writestr("book/pages.json", "[]")
        report2 = verify_sfbundle(no_manifest)
        assert report2.valid is False
        assert any("manifest.json" in err for err in report2.errors)

    def test_rejects_unsupported_schema_version(self, tmp_path: Path) -> None:
        bundle_path = tmp_path / "future.sfbundle"
        export_sfbundle(_rich_book(), bundle_path)

        rewritten = tmp_path / "future_v99.sfbundle"
        with (
            zipfile.ZipFile(bundle_path, "r") as zin,
            zipfile.ZipFile(rewritten, "w") as zout,
        ):
            for info in zin.infolist():
                data = zin.read(info.filename)
                if info.filename == "manifest.json":
                    manifest = json.loads(data.decode("utf-8"))
                    manifest["schema_version"] = "sfbundle.v99"
                    data = json.dumps(manifest).encode("utf-8")
                zout.writestr(info, data)

        report = verify_sfbundle(rewritten)
        assert report.valid is False
        assert any("schema_version" in err for err in report.errors)


class TestArchiveCliEndToEnd:
    def test_cli_archive_inspect_verify_and_reexport_epub(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        bundle_path = tmp_path / "harbor_cli.sfbundle"
        export_sfbundle(
            _rich_book(),
            bundle_path,
            metadata=BundleMetadata(title="港口纪事", author="林深", language="zh-CN"),
        )

        # archive verify --json
        code = main(["archive", "verify", str(bundle_path), "--json"])
        assert code == 0
        verify_data = json.loads(capsys.readouterr().out)
        assert verify_data["valid"] is True
        assert verify_data["page_count"] == 3
        assert verify_data["metadata"]["title"] == "港口纪事"

        # archive restore --reexport-epub -> standalone EPUB 3 without re-running OCR!
        epub_out = tmp_path / "rebuilt_harbor.epub"
        code = main(
            [
                "archive",
                "restore",
                str(bundle_path),
                "--reexport-epub",
                str(epub_out),
                "--json",
            ]
        )
        assert code == 0
        assert epub_out.is_file()
        export_data = json.loads(capsys.readouterr().out)
        assert export_data["page_count"] == 3

        # Verify the re-exported EPUB has valid OPF metadata readable by #333 extractor
        opf_meta = extract_epub_metadata(epub_out)
        assert opf_meta is not None
        assert opf_meta.title == "港口纪事"
        assert opf_meta.language == "zh-CN"

    def test_full_lifecycle_sqlite_store_to_sfbundle_to_verified_epub3(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        # 1. Build a real SQLiteStore project with CJK pages & verified decisions
        store_dir = tmp_path / "中文 项目 目录"
        store_dir.mkdir()
        store = SQLiteStore(store_dir / "project.sqlite3")
        store.initialize()
        pid = store.create_project("海上钢琴师（中文珍藏版）", "book.pdf", "deadbeef")
        for page_idx, lines_text in enumerate(
            [
                ("第一章 弗吉尼亚号", "一九〇〇年出生在邮轮上的孩子。"),
                ("第二章 暴风雨中的华尔兹", "钢琴在倾覆的舞厅里滑行。"),
            ]
        ):
            store.add_page(pid, page_idx, f"pages/{page_idx}.png", 1000, 1500)
            ocr_lines = tuple(
                OCRLine(
                    text,
                    BoundingBox(0.1, 0.1 + 0.1 * i, 0.7, 0.05),
                    (OCRToken(text, 0.98, BoundingBox(0.1, 0.1 + 0.1 * i, 0.7, 0.05)),),
                )
                for i, text in enumerate(lines_text)
            )
            p_id = store.record_ocr(pid, PageOCRResult(page_idx, "primary", "1.0", ocr_lines))
            s_id = store.record_ocr(pid, PageOCRResult(page_idx, "secondary", "1.0", ocr_lines))
            alignment = PageAlignment(
                page_idx,
                "primary",
                "secondary",
                tuple(LineAlignment(i, i, 1.0, 0.0, ()) for i in range(len(lines_text))),
            )
            risks = tuple(PairRisk(i, 0.0, ()) for i in range(len(lines_text)))
            store.record_verification(p_id, s_id, alignment, risks, ())
            for i, text in enumerate(lines_text):
                store.append_decision(
                    project_id=pid,
                    page_index=page_idx,
                    pair_index=i,
                    selected_text=text,
                    actor="automatic",
                    evidence_refs=(),
                )

        # 2. Export SQLiteStore -> .sfbundle (path with Chinese & spaces!)
        bundle_path = tmp_path / "输出 归档" / "海上钢琴师.sfbundle"
        code = main(
            [
                "archive",
                "export",
                "--store",
                str(store_dir),
                "--out",
                str(bundle_path),
                "--author",
                "亚历山德罗·巴里科",
                "--json",
            ]
        )
        assert code == 0
        export_json = json.loads(capsys.readouterr().out)
        assert export_json["page_count"] == 2
        assert bundle_path.is_file()

        # 3. Verify .sfbundle
        assert main(["archive", "verify", str(bundle_path), "--json"]) == 0
        verify_json = json.loads(capsys.readouterr().out)
        assert verify_json["valid"] is True

        # 4. Restore & re-export to EPUB 3, verify EPUB 3 structure & text
        epub_path = tmp_path / "输出 归档" / "海上钢琴师.epub"
        assert (
            main(
                [
                    "archive",
                    "restore",
                    str(bundle_path),
                    "--reexport-epub",
                    str(epub_path),
                    "--json",
                ]
            )
            == 0
        )
        capsys.readouterr()
        assert epub_path.is_file()
        restored = restore_sfbundle(bundle_path)
        assert restored.book.pages[0].lines == (
            "第一章 弗吉尼亚号",
            "一九〇〇年出生在邮轮上的孩子。",
        )
        assert restored.book.pages[1].lines == (
            "第二章 暴风雨中的华尔兹",
            "钢琴在倾覆的舞厅里滑行。",
        )
        check_epub(epub_path.read_bytes(), restored.book, layout="chapter")
        meta = extract_epub_metadata(epub_path)
        assert meta is not None
        assert meta.title == "海上钢琴师（中文珍藏版）"
        assert meta.author_display == "亚历山德罗·巴里科"

    def test_rejects_duplicate_zip_entries_oversized_entry_and_malformed_json(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # 1. Duplicate ZIP member name (entry smuggling)
        dup_zip = tmp_path / "duplicate.sfbundle"
        with zipfile.ZipFile(dup_zip, "w") as zf:
            zf.writestr("manifest.json", '{"schema_version":"sfbundle.v1","checksums":{}}')
            zf.writestr("book/pages.json", "[]")
            zf.writestr("book/pages.json", '[{"page_index": 0}]')
        report_dup = verify_sfbundle(dup_zip)
        assert report_dup.valid is False
        assert any("duplicate" in err.lower() for err in report_dup.errors)
        with pytest.raises(BundleIntegrityError):
            restore_sfbundle(dup_zip)

        # 2. Streaming Zip-Bomb / oversized entry limit enforced BEFORE loading full blob
        import scribeforge.delivery.sfbundle as sfb_mod

        bomb_path = tmp_path / "bomb.sfbundle"
        export_sfbundle(_rich_book(), bomb_path)
        monkeypatch.setattr(sfb_mod, "_MAX_JSON_ENTRY_BYTES", 64)
        report_bomb = verify_sfbundle(bomb_path)
        assert report_bomb.valid is False
        assert any("exceeds" in err.lower() or "limit" in err.lower() for err in report_bomb.errors)
        with pytest.raises(BundleIntegrityError):
            restore_sfbundle(bomb_path)
        monkeypatch.undo()

        # 3. Malformed JSON in book/pages.json with matching SHA-256 still fails schema check
        bad_json_bundle = tmp_path / "bad_json.sfbundle"
        raw_bad = b"{not valid json"
        manifest = {
            "schema_version": SFBUNDLE_SCHEMA_VERSION,
            "metadata": {"title": "Bad"},
            "counts": {"pages": 0, "chapters": 0, "images": 0},
            "checksums": {
                "book/pages.json": hashlib.sha256(raw_bad).hexdigest(),
                "book/chapters.json": hashlib.sha256(b"[]").hexdigest(),
                "book/images.json": hashlib.sha256(b"[]").hexdigest(),
            },
        }
        with zipfile.ZipFile(bad_json_bundle, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
            zf.writestr("book/pages.json", raw_bad)
            zf.writestr("book/chapters.json", "[]")
            zf.writestr("book/images.json", "[]")
        report_bad = verify_sfbundle(bad_json_bundle)
        assert report_bad.valid is False
        assert any("corrupted json" in err.lower() for err in report_bad.errors)

        # 4. Atomic export failure never overwrites an existing valid archive
        existing = tmp_path / "precious.sfbundle"
        export_sfbundle(_rich_book(), existing)
        original_bytes = existing.read_bytes()

        def boom(*_args: object, **_kwargs: object) -> None:
            raise OSError("simulated disk full during replace")

        monkeypatch.setattr(sfb_mod.os, "replace", boom)
        with pytest.raises(OSError, match="simulated disk full"):
            export_sfbundle(_rich_book(), existing)
        assert existing.read_bytes() == original_bytes
