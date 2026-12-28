"""Zero-dependency LAN wireless book transfer & OPDS 1.2 feed server (#319).

Inspired by Koodo Reader, KOReader, Readest, and Calibre-Web: lets users send
freshly restored EPUB/MOBI/FB2/DOCX books straight to phones, tablets, Boox,
Kobo, or Kindle/KOReader over local Wi-Fi with zero cloud accounts.
"""

from __future__ import annotations

import hashlib
import html
import secrets
import socket
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse
from xml.sax.saxutils import escape as xml_escape

from scribeforge.delivery.qr import encode_qr_matrix, render_qr_svg

_MEDIA_TYPES: dict[str, str] = {
    ".epub": "application/epub+zip",
    ".mobi": "application/x-mobipocket-ebook",
    ".fb2": "application/x-fictionbook+xml",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
    ".html": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}


def media_type_for_path(path: Path) -> str:
    return _MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


def detect_lan_ip() -> str:
    """Best-effort local LAN IPv4 address (never transmits packets)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = str(sock.getsockname()[0])
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    return "127.0.0.1"


@dataclass(frozen=True, slots=True)
class SharedBookItem:
    """One exported book file exposed by the LAN transfer server."""

    path: Path
    title: str
    author: str = ""
    language: str = "zh-CN"
    media_type: str = "application/epub+zip"
    size_bytes: int = 0

    @classmethod
    def from_file(
        cls,
        path: Path,
        *,
        title: str | None = None,
        author: str = "",
        language: str = "zh-CN",
    ) -> SharedBookItem:
        resolved = path.resolve()
        if not resolved.is_file():
            raise FileNotFoundError(f"Shared book file not found: {resolved}")
        stat = resolved.stat()
        return cls(
            path=resolved,
            title=(title or resolved.stem).strip() or resolved.stem,
            author=author.strip(),
            language=language.strip() or "und",
            media_type=media_type_for_path(resolved),
            size_bytes=stat.st_size,
        )


@dataclass(frozen=True, slots=True)
class ShareSessionInfo:
    """Connection metadata emitted when a LAN transfer session starts."""

    host: str
    port: int
    token: str
    url: str
    opds_url: str
    expires_at: str
    qr_matrix: list[list[bool]]
    qr_svg: str
    books: tuple[dict[str, Any], ...]

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "status": "listening",
            "host": self.host,
            "port": self.port,
            "token": self.token,
            "url": self.url,
            "opds_url": self.opds_url,
            "expires_at": self.expires_at,
            "qr_matrix": self.qr_matrix,
            "qr_svg": self.qr_svg,
            "books": list(self.books),
        }


def build_opds_catalog_xml(
    books: Sequence[SharedBookItem],
    *,
    base_url: str,
    token: str,
    updated_iso: str,
    feed_title: str = "ScribeForge Local Bookshelf",
) -> str:
    """Build a valid OPDS 1.2 Atom acquisition feed for e-readers."""
    feed_id = (
        "urn:scribeforge:opds:" + hashlib.sha256(f"{base_url}:{token}".encode()).hexdigest()[:16]
    )
    self_href = f"{base_url}/opds?token={quote(token, safe='')}"
    entries: list[str] = []
    for idx, book in enumerate(books):
        entry_id = (
            "urn:scribeforge:book:"
            + hashlib.sha256(f"{book.path.name}:{book.size_bytes}".encode()).hexdigest()[:16]
        )
        dl_href = f"{base_url}/download/{idx}?token={quote(token, safe='')}"
        author_xml = (
            f"<author><name>{xml_escape(book.author)}</name></author>"
            if book.author
            else "<author><name>ScribeForge</name></author>"
        )
        entries.append(
            "<entry>"
            f"<title>{xml_escape(book.title)}</title>"
            f"<id>{entry_id}</id>"
            f"<updated>{xml_escape(updated_iso)}</updated>"
            f"{author_xml}"
            f"<dc:language>{xml_escape(book.language)}</dc:language>"
            f'<link rel="http://opds-spec.org/acquisition" '
            f'href="{xml_escape(dl_href)}" '
            f'type="{xml_escape(book.media_type)}" '
            f'length="{book.size_bytes}"/>'
            "</entry>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom" '
        'xmlns:dc="http://purl.org/dc/terms/" '
        'xmlns:opds="http://opds-spec.org/2010/catalog">\n'
        f"  <id>{feed_id}</id>\n"
        f"  <title>{xml_escape(feed_title)}</title>\n"
        f"  <updated>{xml_escape(updated_iso)}</updated>\n"
        f'  <link rel="self" href="{xml_escape(self_href)}" '
        'type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>\n'
        f'  <link rel="start" href="{xml_escape(self_href)}" '
        'type="application/atom+xml;profile=opds-catalog;kind=acquisition"/>\n'
        + "\n".join(f"  {entry}" for entry in entries)
        + "\n</feed>\n"
    )


def _format_size(size_bytes: int) -> str:
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


def _render_landing_html(
    books: Sequence[SharedBookItem],
    *,
    base_url: str,
    token: str,
) -> str:
    opds_url = f"{base_url}/opds?token={quote(token, safe='')}"
    cards: list[str] = []
    for idx, book in enumerate(books):
        dl_url = f"/download/{idx}?token={quote(token, safe='')}"
        ext = book.path.suffix.lstrip(".").upper() or "FILE"
        author_line = f'<p class="meta">{html.escape(book.author)}</p>' if book.author else ""
        cards.append(
            '<article class="card">'
            f'<div class="badge">{html.escape(ext)} · {_format_size(book.size_bytes)}</div>'
            f"<h2>{html.escape(book.title)}</h2>"
            f"{author_line}"
            f'<a class="btn" href="{html.escape(dl_url)}">下载到本设备</a>'
            "</article>"
        )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN"><head><meta charset="utf-8"/>'
        '<meta name="viewport" content="width=device-width,initial-scale=1"/>'
        "<title>ScribeForge 无线传书</title>"
        "<style>"
        "body{font-family:-apple-system,BlinkMacSystemFont,'PingFang SC',serif;"
        "background:#f6f3ec;color:#1f1d1a;margin:0;padding:24px 16px;}"
        "main{max-width:520px;margin:0 auto;}"
        "h1{font-size:1.35rem;margin:0 0 6px;}"
        ".sub{color:#665e54;font-size:0.9rem;margin:0 0 20px;}"
        ".card{background:#fff;border:1px solid #e2ddd3;border-radius:12px;"
        "padding:18px;margin-bottom:14px;box-shadow:0 2px 6px rgba(0,0,0,0.04);}"
        ".badge{display:inline-block;font-size:0.78rem;color:#7a3e2d;"
        "background:#f7ebe6;padding:3px 9px;border-radius:999px;margin-bottom:8px;}"
        "h2{font-size:1.15rem;margin:4px 0 8px;}"
        ".meta{color:#665e54;font-size:0.88rem;margin:0 0 12px;}"
        ".btn{display:inline-block;background:#1f1d1a;color:#fff;text-decoration:none;"
        "padding:10px 18px;border-radius:8px;font-size:0.95rem;}"
        ".opds{margin-top:20px;padding:12px;background:#efeae0;border-radius:8px;"
        "font-size:0.82rem;word-break:break-all;}"
        "</style></head><body><main>"
        "<h1>ScribeForge 局域网无线传书</h1>"
        '<p class="sub">仅在当前局域网内直传，无需云端账号。</p>'
        + "".join(cards)
        + f'<div class="opds"><strong>OPDS 1.2 书库地址（KOReader / Readest / Foliate）：</strong><br/>'
        f"{html.escape(opds_url)}</div>"
        "</main></body></html>\n"
    )


class LanBookShareServer:
    """Token-authenticated local HTTP server for LAN QR download + OPDS 1.2."""

    def __init__(
        self,
        books: Sequence[SharedBookItem],
        *,
        bind_host: str = "0.0.0.0",
        advertised_host: str | None = None,
        port: int = 0,
        ttl_seconds: int = 900,
        token: str | None = None,
    ) -> None:
        if not books:
            raise ValueError("At least one book must be provided to share")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self._books: tuple[SharedBookItem, ...] = tuple(books)
        self._bind_host = bind_host
        self._advertised_host = advertised_host or detect_lan_ip()
        self._requested_port = port
        self._ttl_seconds = ttl_seconds
        self._token = token or secrets.token_urlsafe(6)
        self._lock = threading.Lock()
        self._download_count = 0
        self._httpd: ThreadingHTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._timer: threading.Timer | None = None
        self._session: ShareSessionInfo | None = None

    @property
    def download_count(self) -> int:
        with self._lock:
            return self._download_count

    @property
    def session(self) -> ShareSessionInfo | None:
        return self._session

    def _increment_downloads(self) -> None:
        with self._lock:
            self._download_count += 1

    def start(self) -> ShareSessionInfo:
        if self._httpd is not None and self._session is not None:
            return self._session

        owner = self
        now = datetime.now(timezone.utc)
        expires_at = (now + timedelta(seconds=self._ttl_seconds)).isoformat()
        updated_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                return  # Keep stdout clean for JSON handshake

            def _authorized(self, query: dict[str, list[str]]) -> bool:
                token_param = (query.get("token") or [""])[0]
                token_header = self.headers.get("X-ScribeForge-Token", "")
                provided = token_param or token_header
                return bool(provided) and secrets.compare_digest(provided, owner._token)

            def do_GET(self) -> None:
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                if not self._authorized(query):
                    self.send_response(HTTPStatus.FORBIDDEN)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(b"403 Forbidden: invalid or missing transfer token\n")
                    return

                assert owner._session is not None
                base_url = f"http://{owner._session.host}:{owner._session.port}"

                if parsed.path in ("", "/"):
                    body = _render_landing_html(
                        owner._books,
                        base_url=base_url,
                        token=owner._token,
                    ).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if parsed.path == "/opds":
                    xml_bytes = build_opds_catalog_xml(
                        owner._books,
                        base_url=base_url,
                        token=owner._token,
                        updated_iso=updated_iso,
                    ).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self.send_header(
                        "Content-Type",
                        "application/atom+xml;profile=opds-catalog;kind=acquisition;charset=utf-8",
                    )
                    self.send_header("Content-Length", str(len(xml_bytes)))
                    self.end_headers()
                    self.wfile.write(xml_bytes)
                    return

                if parsed.path.startswith("/download/"):
                    raw_idx = parsed.path[len("/download/") :].strip("/")
                    try:
                        idx = int(raw_idx)
                    except ValueError:
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    if not (0 <= idx < len(owner._books)):
                        self.send_error(HTTPStatus.NOT_FOUND)
                        return
                    book = owner._books[idx]
                    data = book.path.read_bytes()
                    ascii_fallback = f"book{book.path.suffix}"
                    utf8_name = quote(book.path.name, safe="")
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", book.media_type)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header(
                        "Content-Disposition",
                        f"attachment; filename=\"{ascii_fallback}\"; filename*=UTF-8''{utf8_name}",
                    )
                    self.end_headers()
                    self.wfile.write(data)
                    owner._increment_downloads()
                    return

                self.send_error(HTTPStatus.NOT_FOUND)

        httpd = ThreadingHTTPServer((self._bind_host, self._requested_port), _Handler)
        bound_port = int(httpd.server_address[1])
        base_url = f"http://{self._advertised_host}:{bound_port}"
        landing_url = f"{base_url}/?token={quote(self._token, safe='')}"
        opds_url = f"{base_url}/opds?token={quote(self._token, safe='')}"
        qr_matrix = encode_qr_matrix(landing_url)
        qr_svg = render_qr_svg(landing_url)
        self._session = ShareSessionInfo(
            host=self._advertised_host,
            port=bound_port,
            token=self._token,
            url=landing_url,
            opds_url=opds_url,
            expires_at=expires_at,
            qr_matrix=qr_matrix,
            qr_svg=qr_svg,
            books=tuple(
                {
                    "title": b.title,
                    "author": b.author,
                    "filename": b.path.name,
                    "media_type": b.media_type,
                    "size_bytes": b.size_bytes,
                }
                for b in self._books
            ),
        )
        self._httpd = httpd
        self._server_thread = threading.Thread(
            target=httpd.serve_forever,
            name="scribeforge-lan-share",
            daemon=True,
        )
        self._server_thread.start()
        self._timer = threading.Timer(self._ttl_seconds, self.stop)
        self._timer.daemon = True
        self._timer.start()
        return self._session

    def stop(self) -> None:
        timer = self._timer
        self._timer = None
        if timer is not None:
            timer.cancel()
        httpd = self._httpd
        self._httpd = None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()
        thread = self._server_thread
        self._server_thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def __enter__(self) -> LanBookShareServer:  # noqa: PYI034
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()
