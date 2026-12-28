"""Comprehensive tests for LAN Wireless Library, QR encoder, network discovery, and OPDS 1.2 (#319)."""

from __future__ import annotations

import base64
import concurrent.futures
import http.client
import io
import json
import socket
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree

import pytest

from scribeforge.cli import main
from scribeforge.delivery.lan_server import (
    BindAddressUnavailableError,
    LanBookShareServer,
    PortInUseError,
    PortPermissionError,
    ServerState,
    SharedBookItem,
    ShareMode,
    _classify_bind_error,
    build_opds_catalog_xml,
    collect_bookshelf_items,
)
from scribeforge.delivery.network import (
    NetworkInterfaceCandidate,
    _parse_linux_ip_addr,
    _parse_unix_ifconfig,
    _parse_windows_ipconfig,
    classify_interface,
    select_advertised_interface,
)
from scribeforge.delivery.qr import (
    QrPayloadTooLongError,
    encode_qr_matrix,
    render_qr_svg,
)
from scribeforge.delivery.web_ui import extract_epub_cover_bytes


def _make_epub_with_cover(path: Path, *, payload_padding: int = 0) -> bytes:
    """Create a minimal valid EPUB ZIP containing a 1x1 PNG cover image."""
    png_1x1 = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
        b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            "<rootfiles>"
            '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            "<manifest>"
            '<item id="cover-img" href="images/cover.png" media-type="image/png" properties="cover-image"/>'
            "</manifest></package>",
        )
        zf.writestr("OEBPS/images/cover.png", png_1x1)
        if payload_padding > 0:
            zf.writestr("OEBPS/padding.bin", b"A" * payload_padding)
    data = buf.getvalue()
    path.write_bytes(data)
    return data


# ---------------------------------------------------------------------------
# Stage 3: QR encoder tests (V1-V10, Level M / Level L, boundaries, overflow)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("payload", "ec_level", "expected_min_size"),
    [
        ("http://10.0.0.2:8080/?t=a", "M", 21),
        ("http://192.168.1.42:54321/?token=AbCdEfGhIjKlMnOpQrStUvWxYz012345", "M", 29),
        ("http://[fe80::1]:8080/?token=" + "a" * 32, "M", 29),
        ("http://192.168.1.42:54321/download/0?token=" + "x" * 170, "M", 57),
        ("http://192.168.1.42:54321/download/0?token=" + "y" * 220, "L", 57),
    ],
)
def test_qr_encoder_versions_1_to_10_and_svg_quiet_zone(
    payload: str, ec_level: str, expected_min_size: int
) -> None:
    matrix = encode_qr_matrix(payload, error_correction=ec_level)
    size = len(matrix)
    assert size >= expected_min_size
    assert size in {21 + 4 * (v - 1) for v in range(1, 11)}
    assert all(len(row) == size for row in matrix)
    # All three 7x7 finder outer borders must be dark
    for r0, c0 in ((0, 0), (0, size - 7), (size - 7, 0)):
        assert all(matrix[r0][c0 + i] for i in range(7))
        assert all(matrix[r0 + 6][c0 + i] for i in range(7))

    svg = render_qr_svg(payload, error_correction=ec_level, module_size=6, quiet_zone=4)
    root = ElementTree.fromstring(svg)
    assert root.tag.endswith("svg")
    expected_dim = (size + 8) * 6
    assert root.get("viewBox") == f"0 0 {expected_dim} {expected_dim}"


def test_qr_encoder_rejects_empty_invalid_ec_and_oversized_payload() -> None:
    with pytest.raises(ValueError, match="empty"):
        encode_qr_matrix("")
    with pytest.raises(ValueError, match="Unsupported"):
        encode_qr_matrix("https://example.com", error_correction="H")
    with pytest.raises(QrPayloadTooLongError, match="too long"):
        encode_qr_matrix("x" * 214, error_correction="M")
    with pytest.raises(QrPayloadTooLongError, match="too long"):
        encode_qr_matrix("x" * 272, error_correction="L")


# ---------------------------------------------------------------------------
# Stage 2.2: Cross-platform network interface discovery & classification
# ---------------------------------------------------------------------------


def test_network_interface_classification_and_selection() -> None:
    en0 = classify_interface("en0", "192.168.1.2")
    assert en0 is not None and en0.is_lan_reachable is True and en0.url_host() == "192.168.1.2"
    eth0 = classify_interface("eth0", "10.0.0.15")
    assert eth0 is not None and eth0.kind == "ethernet" and eth0.is_lan_reachable is True
    # Tailscale CGNAT and Clash fake-IP ranges must be flagged as non-LAN VPN
    ts = classify_interface("utun5", "100.81.113.18")
    assert ts is not None and ts.kind == "vpn" and ts.is_lan_reachable is False
    clash = classify_interface("utun1024", "198.18.0.1")
    assert clash is not None and clash.kind == "vpn" and clash.is_lan_reachable is False
    lo = classify_interface("lo0", "127.0.0.1")
    assert lo is not None and lo.kind == "loopback" and lo.is_lan_reachable is False

    v6 = classify_interface("en0", "fd00::42")
    assert v6 is not None and v6.url_host() == "[fd00::42]"


def test_parse_macos_linux_and_windows_interface_outputs() -> None:
    mac_sample = (
        "lo0: flags=8049<UP,LOOPBACK,RUNNING>\n"
        "\tinet 127.0.0.1 netmask 0xff000000\n"
        "en0: flags=8863<UP,BROADCAST,RUNNING>\n"
        "\tinet 192.168.1.20 netmask 0xffffff00 broadcast 192.168.1.255\n"
        "utun5: flags=8051<UP,POINTOPOINT,RUNNING>\n"
        "\tinet 100.81.113.18 --> 100.81.113.18 netmask 0xffffffff\n"
    )
    mac_candidates = [
        c
        for name, addr in _parse_unix_ifconfig(mac_sample)
        if (c := classify_interface(name, addr)) is not None
    ]
    selected = select_advertised_interface(candidates=mac_candidates)
    assert selected.address == "192.168.1.20"
    assert selected.is_lan_reachable is True

    linux_sample = (
        "2: wlp2s0: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500\n"
        "    inet 192.168.50.8/24 brd 192.168.50.255 scope global dynamic wlp2s0\n"
        "3: docker0: <NO-CARRIER,BROADCAST,MULTICAST,UP> mtu 1500\n"
        "    inet 172.17.0.1/16 brd 172.17.255.255 scope global docker0\n"
    )
    linux_candidates = [
        c
        for name, addr in _parse_linux_ip_addr(linux_sample)
        if (c := classify_interface(name, addr)) is not None
    ]
    selected_linux = select_advertised_interface(candidates=linux_candidates)
    assert selected_linux.address == "192.168.50.8"

    win_sample = (
        "Wireless LAN adapter Wi-Fi:\n"
        "   IPv4 Address. . . . . . . . . . . : 192.168.3.99(Preferred)\n"
        "Ethernet adapter vEthernet (WSL):\n"
        "   IPv4 Address. . . . . . . . . . . : 172.25.160.1\n"
    )
    win_candidates = [
        c
        for name, addr in _parse_windows_ipconfig(win_sample)
        if (c := classify_interface(name, addr)) is not None
    ]
    selected_win = select_advertised_interface(candidates=win_candidates)
    assert selected_win.address == "192.168.3.99"


def test_select_lan_interface_honors_explicit_choice_and_never_pretends_loopback_is_lan() -> None:
    ifaces = [
        NetworkInterfaceCandidate("lo0", "127.0.0.1", "ipv4", "loopback", False, True, False),
        NetworkInterfaceCandidate("en0", "192.168.1.5", "ipv4", "wifi", True, False, False, True),
        NetworkInterfaceCandidate("en1", "10.0.0.9", "ipv4", "ethernet", True, False, False),
    ]
    picked = select_advertised_interface(preferred_interface="en1", candidates=ifaces)
    assert picked.address == "10.0.0.9"
    only_lo = select_advertised_interface(candidates=[ifaces[0]])
    assert only_lo.is_loopback is True and only_lo.is_lan_reachable is False


# ---------------------------------------------------------------------------
# Stage 2.1, 2.3, 2.4 & Stage 4: Server lifecycle, streaming, Range, security,
# modes, covers, web UI, and OPDS 1.2
# ---------------------------------------------------------------------------


def test_lan_server_lifecycle_restart_port_conflict_and_ttl_expiry(tmp_path: Path) -> None:
    epub = tmp_path / "book.epub"
    _make_epub_with_cover(epub)
    item = SharedBookItem.from_file(epub, title="测试书", author="作者甲")

    server = LanBookShareServer(
        [item],
        bind_host="127.0.0.1",
        advertised_host="127.0.0.1",
        port=0,
        ttl_seconds=60,
    )
    assert server.state is ServerState.IDLE
    session1 = server.start()
    assert server.state is ServerState.RUNNING
    assert len(session1.token) >= 22  # >= 128-bit URL-safe token (192-bit = 32 chars)

    # Calling start() while already running returns the same active session without leaking ports
    session1_again = server.start()
    assert session1_again.port == session1.port
    assert session1_again.token == session1.token

    # Port conflict must raise PortInUseError cleanly
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = blocker.getsockname()[1]
        conflict_server = LanBookShareServer(
            [item],
            bind_host="127.0.0.1",
            advertised_host="127.0.0.1",
            port=busy_port,
            ttl_seconds=60,
        )
        with pytest.raises(PortInUseError):
            conflict_server.start()
        assert conflict_server.state is ServerState.STOPPED
        assert conflict_server.session is None
        assert conflict_server._httpd is None
        assert conflict_server._server_thread is None
        assert conflict_server._timer is None

    # After the blocker releases the port, conflict_server can bind and start cleanly
    recovered = conflict_server.start()
    assert conflict_server.state is ServerState.RUNNING
    assert recovered.port == busy_port
    conflict_server.stop()
    assert conflict_server.state is ServerState.STOPPED

    # Stop revokes server immediately and further downloads fail
    port1 = session1.port
    server.stop()
    assert server.state is ServerState.STOPPED
    server.stop()  # idempotent
    with pytest.raises((urllib.error.URLError, OSError)):
        urllib.request.urlopen(f"http://127.0.0.1:{port1}/?token={session1.token}", timeout=2)

    # Restart works cleanly and generates a brand-new token
    session2 = server.start()
    assert server.state is ServerState.RUNNING
    assert session2.token != session1.token
    server.stop()

    # Short TTL auto-shutdown
    short_server = LanBookShareServer(
        [item],
        bind_host="127.0.0.1",
        advertised_host="127.0.0.1",
        port=0,
        ttl_seconds=1,
    )
    short_server.start()
    time.sleep(1.35)
    assert short_server.state is ServerState.STOPPED


def test_lan_server_streaming_range_concurrent_and_deleted_file(tmp_path: Path) -> None:
    epub = tmp_path / "古诗十九首.epub"
    # > 200 KiB payload to exercise multi-chunk streaming (64 KiB chunks)
    payload = _make_epub_with_cover(epub, payload_padding=220_000)
    item = SharedBookItem.from_file(epub, title="古诗十九首", author="佚名")

    with LanBookShareServer(
        [item],
        bind_host="127.0.0.1",
        advertised_host="127.0.0.1",
        port=0,
        ttl_seconds=60,
        token="tok_stream_1234567890",
    ) as server:
        session = server.session
        assert session is not None
        dl_url = f"http://127.0.0.1:{session.port}/download/0?token={session.token}"

        # HEAD request advertises Accept-Ranges and exact Content-Length
        head_req = urllib.request.Request(dl_url, method="HEAD")
        with urllib.request.urlopen(head_req, timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Accept-Ranges") == "bytes"
            assert int(resp.headers.get("Content-Length") or "0") == len(payload)
            assert resp.read() == b""

        # Partial Range request (206 Partial Content)
        range_req = urllib.request.Request(dl_url, headers={"Range": "bytes=0-1023"})
        with urllib.request.urlopen(range_req, timeout=5) as resp:
            assert resp.status == 206
            assert resp.headers.get("Content-Range") == f"bytes 0-1023/{len(payload)}"
            assert resp.read() == payload[:1024]

        # Suffix range request
        suffix_req = urllib.request.Request(dl_url, headers={"Range": "bytes=-128"})
        with urllib.request.urlopen(suffix_req, timeout=5) as resp:
            assert resp.status == 206
            assert resp.read() == payload[-128:]

        # Unsatisfiable Range -> 416
        bad_range_req = urllib.request.Request(
            dl_url, headers={"Range": f"bytes={len(payload) + 10}-{len(payload) + 20}"}
        )
        with pytest.raises(urllib.error.HTTPError) as exc416:
            urllib.request.urlopen(bad_range_req, timeout=5)
        assert exc416.value.code == 416

        # Concurrent full downloads (4 threads)
        def _download_full() -> bytes:
            with urllib.request.urlopen(dl_url, timeout=10) as r:
                assert r.status == 200
                disposition = r.headers.get("Content-Disposition") or ""
                assert "filename*=UTF-8''" in disposition
                return r.read()

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: _download_full(), range(4)))
        assert all(blob == payload for blob in results)
        assert server.download_count == 6  # 2 partial + 4 full
        assert server.bytes_transferred >= 4 * len(payload)

        # Cover extraction endpoint serves PNG bytes
        cover_url = f"http://127.0.0.1:{session.port}/cover/0?token={session.token}"
        with urllib.request.urlopen(cover_url, timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Content-Type") == "image/png"
            assert resp.read().startswith(b"\x89PNG")

        # Delete source file while server is running -> 410 Gone + recorded failure
        epub.unlink()
        with pytest.raises(urllib.error.HTTPError) as exc410:
            urllib.request.urlopen(dl_url, timeout=5)
        assert exc410.value.code == 410
        snap = server.status_snapshot()
        assert len(snap["recent_failures"]) >= 1


def test_lan_server_security_headers_auth_modes_rotation_and_rate_limit(tmp_path: Path) -> None:
    epub = tmp_path / "sec.epub"
    epub.write_bytes(b"PK\x03\x04sec-payload")
    item = SharedBookItem.from_file(epub, title="安全测试书")

    with LanBookShareServer(
        [item],
        bind_host="127.0.0.1",
        advertised_host="127.0.0.1",
        port=0,
        ttl_seconds=60,
        token="tok_initial_12345678",
    ) as server:
        session = server.session
        assert session is not None

        # Verify security headers on landing page + zero third-party URLs
        with urllib.request.urlopen(session.url, timeout=5) as resp:
            assert resp.status == 200
            assert resp.headers.get("Referrer-Policy") == "no-referrer"
            assert "no-store" in (resp.headers.get("Cache-Control") or "")
            assert "default-src 'none'" in (resp.headers.get("Content-Security-Policy") or "")
            html = resp.read().decode("utf-8")
            assert "https://" not in html
            assert "<script src=" not in html
            assert "安全测试书" in html

        # Header auth (X-ScribeForge-Token) works
        hdr_req = urllib.request.Request(
            f"http://127.0.0.1:{session.port}/api/status",
            headers={"X-ScribeForge-Token": session.token},
        )
        with urllib.request.urlopen(hdr_req, timeout=5) as resp:
            assert resp.status == 200
            status_payload = json.loads(resp.read().decode("utf-8"))
            assert status_payload["status"] == "listening"
            assert "token" not in status_payload

        # HTTP Basic Auth works for OPDS clients
        basic_b64 = base64.b64encode(f"scribeforge:{session.token}".encode()).decode("ascii")
        opds_req = urllib.request.Request(
            f"http://127.0.0.1:{session.port}/opds",
            headers={"Authorization": f"Basic {basic_b64}"},
        )
        with urllib.request.urlopen(opds_req, timeout=5) as resp:
            assert resp.status == 200
            assert "opds-catalog" in (resp.headers.get("Content-Type") or "")

        # Directory traversal rejected
        with pytest.raises(urllib.error.HTTPError) as exc_trav:
            urllib.request.urlopen(
                f"http://127.0.0.1:{session.port}/download/..%2Fetc%2Fpasswd?token={session.token}",
                timeout=5,
            )
        assert exc_trav.value.code == 404

        # Host header injection rejected with 400
        conn = http.client.HTTPConnection("127.0.0.1", session.port, timeout=5)
        conn.request("GET", f"/?token={session.token}", headers={"Host": "evil.attacker.com"})
        bad_host_resp = conn.getresponse()
        assert bad_host_resp.status == 400
        conn.close()

        # Token rotation revokes old token immediately
        old_token = session.token
        rotated = server.rotate_token()
        assert rotated.token != old_token
        with pytest.raises(urllib.error.HTTPError) as exc_old:
            urllib.request.urlopen(f"http://127.0.0.1:{session.port}/?token={old_token}", timeout=5)
        assert exc_old.value.code == 403

        # Extend TTL increases remaining_seconds
        extended = server.extend_ttl(300)
        assert extended.ttl_seconds >= 300

        # Repeated auth failures trigger 429 Too Many Requests (limit is 8 per IP/min; 1 already used above)
        for _ in range(7):
            with pytest.raises(urllib.error.HTTPError) as exc_bad:
                urllib.request.urlopen(
                    f"http://127.0.0.1:{session.port}/?token=bad_token", timeout=5
                )
            assert exc_bad.value.code == 403
        with pytest.raises(urllib.error.HTTPError) as exc_429:
            urllib.request.urlopen(f"http://127.0.0.1:{session.port}/?token=bad_token", timeout=5)
        assert exc_429.value.code == 429


def test_bookshelf_collection_and_opds_pagination_and_empty_catalog(tmp_path: Path) -> None:
    shelf = tmp_path / "shelf"
    shelf.mkdir()
    for idx in range(5):
        p = shelf / f"书目_{idx}.epub"
        _make_epub_with_cover(p)
    # Non-book file must be ignored
    (shelf / "secret.txt").write_text("do not share", encoding="utf-8")

    items = collect_bookshelf_items(shelf)
    assert len(items) == 5
    assert all(it.path.suffix == ".epub" for it in items)

    # OPDS pagination: page 1 (per_page=2) has rel="next", page 2 has both previous and next
    xml_p1 = build_opds_catalog_xml(
        items,
        base_url="http://192.168.1.10:8080",
        token="secret99",
        updated_iso="2026-12-28T03:00:00Z",
        page=1,
        per_page=2,
    )
    root1 = ElementTree.fromstring(xml_p1)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    assert len(root1.findall("a:entry", ns)) == 2
    rels1 = {el.get("rel") for el in root1.findall("a:link", ns)}
    assert "next" in rels1
    assert "previous" not in rels1

    xml_p2 = build_opds_catalog_xml(
        items,
        base_url="http://192.168.1.10:8080",
        token="secret99",
        updated_iso="2026-12-28T03:00:00Z",
        page=2,
        per_page=2,
    )
    root2 = ElementTree.fromstring(xml_p2)
    rels2 = {el.get("rel") for el in root2.findall("a:link", ns)}
    assert "previous" in rels2 and "next" in rels2

    # Empty catalog returns valid Atom feed with 0 entries
    empty_xml = build_opds_catalog_xml(
        [],
        base_url="http://192.168.1.10:8080",
        token="secret99",
        updated_iso="2026-12-28T03:00:00Z",
    )
    empty_root = ElementTree.fromstring(empty_xml)
    assert empty_root.tag == "{http://www.w3.org/2005/Atom}feed"
    assert len(empty_root.findall("a:entry", ns)) == 0

    # EPUB cover extraction helper
    cover = extract_epub_cover_bytes(items[0].path)
    assert cover is not None
    assert cover[1] == "image/png"


# ---------------------------------------------------------------------------
# CLI `share` subcommand tests
# ---------------------------------------------------------------------------


def test_cli_share_once_json_and_list_interfaces(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code_ifaces = main(["share", "--list-interfaces", "--json"])
    assert code_ifaces == 0
    iface_data = json.loads(capsys.readouterr().out)
    assert "interfaces" in iface_data

    epub1 = tmp_path / "demo1.epub"
    epub2 = tmp_path / "demo2.epub"
    _make_epub_with_cover(epub1)
    _make_epub_with_cover(epub2)

    code = main(
        [
            "share",
            "--file",
            str(epub1),
            "--file",
            str(epub2),
            "--host",
            "127.0.0.1",
            "--once",
            "--json",
        ],
    )
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["status"] == "listening"
    assert data["mode"] == ShareMode.MULTI.value
    assert data["is_loopback"] is True
    assert data["is_lan_reachable"] is False
    assert len(data["books"]) == 2
    assert len(data["qr_matrix"]) >= 21


def test_cli_share_bookshelf_mode(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    shelf = tmp_path / "my_books"
    shelf.mkdir()
    _make_epub_with_cover(shelf / "红楼梦.epub")
    code = main(
        [
            "share",
            "--bookshelf-dir",
            str(shelf),
            "--host",
            "127.0.0.1",
            "--once",
            "--json",
        ]
    )
    assert code == 0
    data = json.loads(capsys.readouterr().out)
    assert data["mode"] == ShareMode.BOOKSHELF.value
    assert data["books"][0]["title"] == "红楼梦"


def test_classify_bind_error_distinguishes_conflict_permission_and_address_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import errno

    # POSIX EADDRINUSE -> PortInUseError
    e_in_use = OSError(errno.EADDRINUSE, "Address already in use")
    mapped = _classify_bind_error(e_in_use, "127.0.0.1", 8080)
    assert isinstance(mapped, PortInUseError)

    # Windows WSAEADDRINUSE (10048) -> PortInUseError
    e_win_in_use = OSError(errno.EACCES, "Win in use")
    e_win_in_use.winerror = 10048  # type: ignore[attr-defined]
    assert isinstance(_classify_bind_error(e_win_in_use, "127.0.0.1", 8080), PortInUseError)

    # Windows WSAEACCES (10013) WITH an active TCP listener -> PortInUseError
    e_win_acc_busy = PermissionError(errno.EACCES, "Access denied")
    e_win_acc_busy.winerror = 10013  # type: ignore[attr-defined]
    monkeypatch.setattr(
        "scribeforge.delivery.lan_server._is_tcp_port_actively_listening",
        lambda host, port: True,
    )
    assert isinstance(_classify_bind_error(e_win_acc_busy, "127.0.0.1", 50000), PortInUseError)

    # Windows WSAEACCES (10013) WITHOUT an active listener (OS reserved/Hyper-V port) -> PortPermissionError
    monkeypatch.setattr(
        "scribeforge.delivery.lan_server._is_tcp_port_actively_listening",
        lambda host, port: False,
    )
    reserved = _classify_bind_error(e_win_acc_busy, "127.0.0.1", 50000)
    assert isinstance(reserved, PortPermissionError)
    assert not isinstance(reserved, PortInUseError)
    assert reserved.is_reserved_or_privileged is True

    # POSIX EACCES on privileged port -> PortPermissionError (not PortInUseError)
    e_priv = PermissionError(errno.EACCES, "Permission denied")
    priv = _classify_bind_error(e_priv, "0.0.0.0", 80)
    assert isinstance(priv, PortPermissionError)
    assert priv.is_reserved_or_privileged is True

    # Address unavailable (POSIX EADDRNOTAVAIL & Windows 10049) -> BindAddressUnavailableError
    e_unavail = OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address")
    assert isinstance(
        _classify_bind_error(e_unavail, "192.0.2.99", 8080), BindAddressUnavailableError
    )

    e_win_unavail = OSError(0, "Cannot assign")
    e_win_unavail.winerror = 10049  # type: ignore[attr-defined]
    assert isinstance(
        _classify_bind_error(e_win_unavail, "192.0.2.99", 8080),
        BindAddressUnavailableError,
    )


def test_windows_gbk_ipconfig_decoding_and_chinese_adapters() -> None:
    from scribeforge.delivery.network import _decode_os_output

    sample_cn = (
        "Windows IP 配置\r\n\r\n"
        "以太网适配器 以太网 2:\r\n\r\n"
        "   IPv4 地址 . . . . . . . . . . . . : 192.168.1.21\r\n\r\n"
        "无线局域网适配器 WLAN：\r\n\r\n"
        "   IPv4 地址 . . . . . . . . . . . . ： 192.168.1.88\r\n"
    )
    for pref in ("cp936", "utf-8"):
        decoded = _decode_os_output(sample_cn.encode("gbk"), preferred_encoding=pref)
        parsed = _parse_windows_ipconfig(decoded)
        addrs = {addr: name for name, addr in parsed}
        assert "192.168.1.21" in addrs
        assert "192.168.1.88" in addrs
        assert "以太网" in addrs["192.168.1.21"]
        assert "WLAN" in addrs["192.168.1.88"]
