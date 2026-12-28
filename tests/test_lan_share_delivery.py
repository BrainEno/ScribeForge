"""Tests for LAN wireless book transfer & OPDS 1.2 server (#319)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from xml.etree import ElementTree

import pytest

from scribeforge.cli import main
from scribeforge.delivery.lan_server import (
    LanBookShareServer,
    SharedBookItem,
    build_opds_catalog_xml,
)
from scribeforge.delivery.qr import encode_qr_matrix, render_qr_svg


def test_qr_encoder_generates_square_matrix_and_valid_svg() -> None:
    url = "http://192.168.1.42:54321/?token=AbCd1234"
    matrix = encode_qr_matrix(url)
    size = len(matrix)
    assert size in (21, 25, 29, 33, 37, 41)
    assert all(len(row) == size for row in matrix)
    # Top-left finder pattern 7x7 outer ring must be dark
    assert all(matrix[0][c] for c in range(7))
    assert all(matrix[6][c] for c in range(7))

    svg = render_qr_svg(url)
    root = ElementTree.fromstring(svg)
    assert root.tag.endswith("svg")
    assert "<rect" in svg


def test_qr_encoder_rejects_empty_or_oversized_payload() -> None:
    with pytest.raises(ValueError, match="empty"):
        encode_qr_matrix("")
    with pytest.raises(ValueError, match="too long"):
        encode_qr_matrix("x" * 200)


def test_opds_catalog_xml_is_valid_atom_feed(tmp_path: Path) -> None:
    epub = tmp_path / "红楼梦.epub"
    epub.write_bytes(b"PK\x03\x04dummy-epub")
    item = SharedBookItem.from_file(epub, title="红楼梦", author="曹雪芹", language="zh-CN")
    xml_text = build_opds_catalog_xml(
        [item],
        base_url="http://192.168.1.10:8080",
        token="secret99",
        updated_iso="2026-12-28T03:00:00Z",
    )
    root = ElementTree.fromstring(xml_text)
    assert root.tag == "{http://www.w3.org/2005/Atom}feed"
    ns = {"a": "http://www.w3.org/2005/Atom"}
    entry = root.find("a:entry", ns)
    assert entry is not None
    title_el = entry.find("a:title", ns)
    assert title_el is not None and title_el.text == "红楼梦"
    link_el = entry.find("a:link", ns)
    assert link_el is not None
    assert link_el.get("rel") == "http://opds-spec.org/acquisition"
    assert link_el.get("type") == "application/epub+zip"
    assert "token=secret99" in (link_el.get("href") or "")


def test_lan_share_server_auth_download_and_opds(tmp_path: Path) -> None:
    epub = tmp_path / "古诗十九首.epub"
    payload = b"PK\x03\x04scribeforge-test-epub-payload"
    epub.write_bytes(payload)
    item = SharedBookItem.from_file(epub, title="古诗十九首", author="佚名")

    with LanBookShareServer(
        [item],
        bind_host="127.0.0.1",
        advertised_host="127.0.0.1",
        port=0,
        ttl_seconds=60,
        token="tok_test_123",
    ) as server:
        session = server.session
        assert session is not None
        assert session.token == "tok_test_123"
        assert session.port > 0

        # 1. Missing or wrong token -> 403 Forbidden
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(f"http://127.0.0.1:{session.port}/", timeout=5)
        assert exc_info.value.code == 403

        with pytest.raises(urllib.error.HTTPError) as exc_info2:
            urllib.request.urlopen(
                f"http://127.0.0.1:{session.port}/download/0?token=wrong",
                timeout=5,
            )
        assert exc_info2.value.code == 403

        # 2. Landing page with valid token -> 200 HTML
        with urllib.request.urlopen(session.url, timeout=5) as resp:
            assert resp.status == 200
            html_body = resp.read().decode("utf-8")
            assert "古诗十九首" in html_body
            assert "/download/0?token=tok_test_123" in html_body

        # 3. OPDS feed -> 200 Atom XML
        with urllib.request.urlopen(session.opds_url, timeout=5) as resp:
            assert resp.status == 200
            assert "opds-catalog" in (resp.headers.get("Content-Type") or "")
            opds_root = ElementTree.fromstring(resp.read())
            assert opds_root.tag.endswith("feed")

        # 4. File download -> exact bytes + RFC 5987 UTF-8 filename header
        dl_url = f"http://127.0.0.1:{session.port}/download/0?token=tok_test_123"
        with urllib.request.urlopen(dl_url, timeout=5) as resp:
            assert resp.status == 200
            assert resp.read() == payload
            disposition = resp.headers.get("Content-Disposition") or ""
            assert "filename*=UTF-8''" in disposition
            assert "%E5%8F%A4%E8%AF%97" in disposition
        assert server.download_count == 1


def test_cli_share_once_json_handshake(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    epub = tmp_path / "demo.epub"
    epub.write_bytes(b"PK\x03\x04demo")
    code = main(
        [
            "share",
            "--file",
            str(epub),
            "--title",
            "演示书籍",
            "--host",
            "127.0.0.1",
            "--once",
            "--json",
        ],
    )
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "listening"
    assert data["host"] == "127.0.0.1"
    assert data["url"].startswith("http://127.0.0.1:")
    assert data["opds_url"].startswith("http://127.0.0.1:")
    assert data["books"][0]["title"] == "演示书籍"
    assert len(data["qr_matrix"]) >= 21
