"""Tests for EPUB OPF metadata extraction (#333) & Windows Firewall diagnostics (#334)."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from scribeforge.cli import main
from scribeforge.delivery.epub_metadata import (
    extract_epub_cover_bytes_safe,
    extract_epub_metadata,
)
from scribeforge.delivery.firewall_diagnostics import (
    build_allow_port_powershell_command,
    inspect_windows_firewall_for_port,
)
from scribeforge.delivery.lan_server import SharedBookItem, collect_bookshelf_items
from scribeforge.delivery.web_ui import build_opds_catalog_xml

_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _write_epub3(
    path: Path,
    *,
    title: str = "百年孤独",
    authors: tuple[str, ...] = ("加西亚·马尔克斯", "范晔"),
    language: str = "zh-CN",
    include_cover: bool = True,
) -> Path:
    creators = "\n    ".join(f"<dc:creator>{a}</dc:creator>" for a in authors)
    cover_manifest = (
        '<item id="cov" href="images/cover.png" media-type="image/png" properties="cover-image"/>'
        if include_cover
        else ""
    )
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""
    opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:identifier id="uid">urn:uuid:12345</dc:identifier>
    <dc:title>{title}</dc:title>
    {creators}
    <dc:language>{language}</dc:language>
    <dc:publisher>南海出版公司</dc:publisher>
    <dc:description>魔幻现实主义经典</dc:description>
  </metadata>
  <manifest>
    {cover_manifest}
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine><itemref idref="ch1"/></spine>
</package>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/ch1.xhtml", "<html/>")
        if include_cover:
            zf.writestr("OEBPS/images/cover.png", _TINY_PNG)
    return path


def _write_epub2(path: Path, *, title: str = "旧版诗歌集", author: str = "北岛") -> Path:
    container = """<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""
    opf = f"""<?xml version="1.0" encoding="UTF-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>{title}</dc:title>
    <dc:creator>{author}</dc:creator>
    <dc:language>zh</dc:language>
    <meta name="cover" content="cover-img"/>
  </metadata>
  <manifest>
    <item id="cover-img" href="cover.png" media-type="image/png"/>
  </manifest>
  <spine/>
</package>"""
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("content.opf", opf)
        zf.writestr("cover.png", _TINY_PNG)
    return path


class TestEpubMetadataExtractor:
    def test_extracts_epub3_metadata_and_cover(self, tmp_path: Path) -> None:
        epub = _write_epub3(tmp_path / "opaque_filename_001.epub")
        meta = extract_epub_metadata(epub)
        assert meta is not None
        assert meta.title == "百年孤独"
        assert meta.authors == ("加西亚·马尔克斯", "范晔")
        assert meta.author_display == "加西亚·马尔克斯, 范晔"
        assert meta.language == "zh-CN"
        assert meta.publisher == "南海出版公司"
        assert meta.has_cover is True
        assert meta.cover_path == "OEBPS/images/cover.png"

        cover = extract_epub_cover_bytes_safe(epub)
        assert cover is not None
        assert cover[0] == _TINY_PNG
        assert cover[1] == "image/png"

    def test_extracts_epub2_meta_cover(self, tmp_path: Path) -> None:
        epub = _write_epub2(tmp_path / "poem_old.epub")
        meta = extract_epub_metadata(epub)
        assert meta is not None
        assert meta.title == "旧版诗歌集"
        assert meta.author_display == "北岛"
        assert meta.language == "zh"
        assert meta.has_cover is True

    def test_rejects_xxe_doctype_and_path_traversal(self, tmp_path: Path) -> None:
        xxe_epub = tmp_path / "xxe.epub"
        with zipfile.ZipFile(xxe_epub, "w") as zf:
            zf.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><container/>',
            )
        assert extract_epub_metadata(xxe_epub) is None
        assert extract_epub_cover_bytes_safe(xxe_epub) is None

        traversal_epub = tmp_path / "traversal.epub"
        with zipfile.ZipFile(traversal_epub, "w") as zf:
            zf.writestr(
                "META-INF/container.xml",
                '<container><rootfiles><rootfile full-path="../secret.opf"/></rootfiles></container>',
            )
        assert extract_epub_metadata(traversal_epub) is None

    def test_bookshelf_scan_populates_opf_metadata_and_opds_feed(self, tmp_path: Path) -> None:
        bookshelf = tmp_path / "shelf"
        bookshelf.mkdir()
        _write_epub3(bookshelf / "scan_001.epub", title="追忆似水年华", authors=("普鲁斯特",))
        broken = bookshelf / "broken_fallback.epub"
        broken.write_bytes(b"corrupted zip bytes")

        items = collect_bookshelf_items(bookshelf)
        assert len(items) == 2
        by_name = {item.path.name: item for item in items}

        good = by_name["scan_001.epub"]
        assert good.title == "追忆似水年华"
        assert good.author == "普鲁斯特"
        assert good.has_cover is True

        fallback = by_name["broken_fallback.epub"]
        assert fallback.title == "broken_fallback"
        assert fallback.author == ""
        assert fallback.has_cover is False

        # Explicit override still takes precedence over OPF metadata
        overridden = SharedBookItem.from_file(
            bookshelf / "scan_001.epub",
            title="自定义标题",
            author="自定义作者",
        )
        assert overridden.title == "自定义标题"
        assert overridden.author == "自定义作者"

        # OPDS 1.2 feed reflects OPF title and author
        opds_xml = build_opds_catalog_xml(
            items,
            base_url="http://192.168.1.10:8080",
            token="testtoken123",
            updated_iso="2026-12-28T00:00:00Z",
            feed_title="Test Shelf",
        )
        assert "追忆似水年华" in opds_xml
        assert "普鲁斯特" in opds_xml


class TestWindowsFirewallDiagnostics:
    def test_non_windows_platform_reports_no_risk(self) -> None:
        report = inspect_windows_firewall_for_port(53419, platform_name="darwin")
        assert report.checked is False
        assert report.likely_blocked is False
        assert report.risk_level == "low"
        assert report.allow_port_powershell_cmd is None

    def test_windows_public_profile_without_rule_flags_high_risk(self) -> None:
        payload = {
            "profiles": ["Domain", "Private", "Public"],
            "categories": ["Public"],
            "rule_count": 0,
        }

        def fake_runner(_cmd: list[str], _timeout: float) -> tuple[int, str, str]:
            return 0, json.dumps(payload), ""

        report = inspect_windows_firewall_for_port(53419, platform_name="win32", runner=fake_runner)
        assert report.checked is True
        assert report.likely_blocked is True
        assert report.risk_level == "high"
        assert report.network_category == "Public"
        assert report.inbound_rule_found is False
        assert report.allow_port_powershell_cmd is not None
        assert "53419" in report.allow_port_powershell_cmd
        assert report.troubleshooting_hints_zh
        assert report.troubleshooting_hints_en

    def test_windows_private_profile_without_rule_flags_medium_risk(self) -> None:
        payload = {
            "profiles": ["Private"],
            "categories": ["Private"],
            "rule_count": 0,
        }
        report = inspect_windows_firewall_for_port(
            54000,
            platform_name="win32",
            runner=lambda _c, _t: (0, json.dumps(payload), ""),
        )
        assert report.checked is True
        assert report.likely_blocked is True
        assert report.risk_level == "medium"

    def test_windows_with_allow_rule_reports_low_risk(self) -> None:
        payload = {
            "profiles": ["Private"],
            "categories": ["Private"],
            "rule_count": 1,
        }
        report = inspect_windows_firewall_for_port(
            54001,
            platform_name="win32",
            runner=lambda _c, _t: (0, json.dumps(payload), ""),
        )
        assert report.checked is True
        assert report.likely_blocked is False
        assert report.risk_level == "low"
        assert report.inbound_rule_found is True

    def test_windows_runner_failure_returns_unknown_gracefully(self) -> None:
        report = inspect_windows_firewall_for_port(
            54002,
            platform_name="win32",
            runner=lambda _c, _t: (1, "", "Access denied"),
        )
        assert report.checked is False
        assert report.risk_level == "unknown"
        assert report.allow_port_powershell_cmd is not None

    def test_invalid_port_raises_value_error(self) -> None:
        with pytest.raises(ValueError):
            build_allow_port_powershell_command(0)
        with pytest.raises(ValueError):
            inspect_windows_firewall_for_port(70000, platform_name="win32")

    def test_share_cli_json_includes_firewall_diagnostics(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        epub = _write_epub3(tmp_path / "share_diag.epub", title="无线传书测试")
        code = main(
            ["share", "--file", str(epub), "--host", "127.0.0.1", "--port", "0", "--once", "--json"]
        )
        assert code == 0
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[0])
        assert "firewall_diagnostics" in payload
        assert payload["firewall_diagnostics"]["port"] == payload["port"]
        assert payload["books"][0]["title"] == "无线传书测试"
