"""Production-grade LAN Wireless Book Library & OPDS 1.2 server (#319).

Provides:
- Thread-safe lifecycle management (start, stop, restart, TTL extension, token
  rotation, and process-exit cleanup without port/thread leaks).
- Multi-NIC interface discovery & classification (Wi-Fi/Ethernet vs VPN/virtual
  vs loopback) so 127.0.0.1 or VPN fake-IPs are never misreported as LAN URLs.
- Chunked streaming downloads (64 KiB buffer) with full HTTP Range (206/416),
  HEAD support, concurrent download telemetry, and live file-integrity checks.
- Hardened local security: >=128-bit random token (192-bit default), constant-
  time comparison, per-IP auth-failure rate limiting, anti-Host-header-injection,
  strict offline CSP, Referrer-Policy: no-referrer, and explicit authorized book
  manifest preventing directory traversal or arbitrary file access.
- Three explicit sharing modes: single book, multi-book, and authorized bookshelf.
"""

from __future__ import annotations

import atexit
import base64
import errno
import hashlib
import json
import os
import secrets
import socket
import threading
import time
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from scribeforge.delivery.epub_metadata import extract_epub_metadata
from scribeforge.delivery.network import (
    NetworkInterfaceCandidate,
    discover_network_interfaces,
    select_advertised_interface,
)
from scribeforge.delivery.qr import encode_qr_matrix, render_qr_svg
from scribeforge.delivery.web_ui import (
    build_opds_catalog_xml,
    extract_epub_cover_bytes,
    render_mobile_library_html,
)

_CHUNK_SIZE = 65536
_AUTH_WINDOW_SECONDS = 60.0
_AUTH_MAX_FAILURES_PER_IP = 8
_MAX_FAILURE_HISTORY = 25

_MEDIA_TYPES: dict[str, str] = {
    ".epub": "application/epub+zip",
    ".mobi": "application/x-mobipocket-ebook",
    ".fb2": "application/x-fictionbook+xml",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
    ".html": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
}

SUPPORTED_BOOK_EXTENSIONS: frozenset[str] = frozenset(_MEDIA_TYPES.keys())


class ShareMode(str, Enum):
    """Explicit wireless sharing scope."""

    SINGLE = "single"
    MULTI = "multi"
    BOOKSHELF = "bookshelf"


class ServerState(str, Enum):
    """Lifecycle state of LanBookShareServer."""

    IDLE = "idle"
    RUNNING = "running"
    STOPPED = "stopped"


class PortInUseError(OSError):
    """Raised when the requested TCP port is already occupied."""

    def __init__(self, host: str, port: int, cause: OSError | None = None) -> None:
        self.host = host
        self.port = port
        super().__init__(
            errno.EADDRINUSE,
            f"Port {port} on {host} is already in use",
        )
        self.__cause__ = cause


class PortPermissionError(PermissionError):
    """Raised when binding the port is denied by OS permissions or a reserved port range."""

    def __init__(
        self,
        host: str,
        port: int,
        cause: OSError | None = None,
        *,
        is_reserved_or_privileged: bool = False,
    ) -> None:
        self.host = host
        self.port = port
        self.is_reserved_or_privileged = is_reserved_or_privileged
        detail = (
            f"Port {port} on {host} is reserved by the OS or requires elevated permissions"
            if is_reserved_or_privileged
            else f"Permission denied binding port {port} on {host}"
        )
        super().__init__(errno.EACCES, detail)
        self.__cause__ = cause


class BindAddressUnavailableError(OSError):
    """Raised when the requested bind host address is not available on local interfaces."""

    def __init__(self, host: str, port: int, cause: OSError | None = None) -> None:
        self.host = host
        self.port = port
        super().__init__(
            errno.EADDRNOTAVAIL,
            f"Bind address {host}:{port} is not available on this machine",
        )
        self.__cause__ = cause


_WSAEACCES = 10013
_WSAEADDRINUSE = 10048
_WSAEADDRNOTAVAIL = 10049
_WSAENETUNREACH = 10051


def _is_tcp_port_actively_listening(bind_host: str, port: int, timeout: float = 0.25) -> bool:
    """Return True if a local TCP listener accepts a connection on ``(bind_host, port)``."""
    if port <= 0:
        return False
    is_v6 = ":" in bind_host
    family = socket.AF_INET6 if is_v6 else socket.AF_INET
    if bind_host in ("0.0.0.0", ""):
        probe_host = "127.0.0.1"
    elif bind_host == "::":
        probe_host = "::1"
    else:
        probe_host = bind_host
    try:
        with socket.socket(family, socket.SOCK_STREAM) as probe:
            probe.settimeout(timeout)
            return probe.connect_ex((probe_host, port)) == 0
    except OSError:
        return False


def _classify_bind_error(exc: OSError, bind_host: str, port: int) -> OSError:
    """Map platform-specific socket bind failures to precise, diagnosable exceptions."""
    err_no = exc.errno
    win_err = getattr(exc, "winerror", None)

    if err_no == errno.EADDRINUSE or win_err == _WSAEADDRINUSE:
        return PortInUseError(bind_host, port, exc)

    if win_err == _WSAEACCES:
        # On Windows, WSAEACCES (10013) occurs either when another socket holds
        # the port exclusively (e.g. SO_EXCLUSIVEADDRUSE / bound listener) OR
        # when the port lies inside an OS-excluded range (Hyper-V/WinNAT) or
        # policy-blocked range. Probe the port so true permission/reserved-port
        # failures are never misclassified as PortInUseError.
        if port > 0 and _is_tcp_port_actively_listening(bind_host, port):
            return PortInUseError(bind_host, port, exc)
        return PortPermissionError(
            bind_host,
            port,
            exc,
            is_reserved_or_privileged=True,
        )

    if err_no in (errno.EADDRNOTAVAIL, errno.ENETUNREACH) or win_err in (
        _WSAEADDRNOTAVAIL,
        _WSAENETUNREACH,
    ):
        return BindAddressUnavailableError(bind_host, port, exc)

    if isinstance(exc, PermissionError) or err_no in (errno.EACCES, errno.EPERM):
        return PortPermissionError(
            bind_host,
            port,
            exc,
            is_reserved_or_privileged=(0 < port < 1024),
        )

    return exc


def media_type_for_path(path: Path) -> str:
    return _MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")


def detect_lan_ip() -> str:
    """Return the best LAN-reachable IP address (or 127.0.0.1 if offline)."""
    selected = select_advertised_interface()
    return selected.address


def _stable_book_id(resolved_path: Path) -> str:
    digest = hashlib.sha256(str(resolved_path).encode("utf-8")).hexdigest()[:16]
    return f"bk_{digest}"


@dataclass(frozen=True, slots=True)
class SharedBookItem:
    """One authorized exported book file exposed by the LAN transfer server."""

    path: Path
    title: str
    author: str = ""
    language: str = "zh-CN"
    media_type: str = "application/epub+zip"
    size_bytes: int = 0
    book_id: str = ""
    has_cover: bool = False

    def __post_init__(self) -> None:
        if not self.book_id:
            object.__setattr__(self, "book_id", _stable_book_id(self.path.resolve()))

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
        opf_meta = extract_epub_metadata(resolved) if resolved.suffix.lower() == ".epub" else None
        resolved_title = (
            (title.strip() if title and title.strip() else "")
            or (opf_meta.title if opf_meta and opf_meta.title else "")
            or resolved.stem
        )
        resolved_author = author.strip() or (opf_meta.author_display if opf_meta else "")
        resolved_language = (
            opf_meta.language
            if (language == "zh-CN" and opf_meta and opf_meta.language)
            else (language.strip() or "und")
        )
        cover_available = (
            opf_meta.has_cover
            if opf_meta is not None
            else (extract_epub_cover_bytes(resolved) is not None)
        )
        return cls(
            path=resolved,
            title=resolved_title,
            author=resolved_author,
            language=resolved_language,
            media_type=media_type_for_path(resolved),
            size_bytes=stat.st_size,
            book_id=_stable_book_id(resolved),
            has_cover=cover_available,
        )


def collect_bookshelf_items(
    bookshelf_dir: Path,
    *,
    language: str = "zh-CN",
    recursive: bool = False,
) -> list[SharedBookItem]:
    """Collect authorized ebook files strictly inside ``bookshelf_dir``."""
    root = bookshelf_dir.resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Bookshelf directory not found: {root}")
    iterator = root.rglob("*") if recursive else root.iterdir()
    items: list[SharedBookItem] = []
    for candidate in sorted(iterator):
        try:
            resolved = candidate.resolve()
            resolved.relative_to(root)
        except (OSError, ValueError):
            continue
        if resolved.is_file() and resolved.suffix.lower() in SUPPORTED_BOOK_EXTENSIONS:
            items.append(SharedBookItem.from_file(resolved, language=language))
    return items


@dataclass(frozen=True, slots=True)
class DownloadFailureRecord:
    """One recorded transfer or authorization failure event (token-redacted)."""

    timestamp: str
    book_id: str
    book_title: str
    reason: str
    status_code: int
    client_ip: str

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "timestamp": self.timestamp,
            "book_id": self.book_id,
            "book_title": self.book_title,
            "reason": self.reason,
            "status_code": self.status_code,
            "client_ip": self.client_ip,
        }


@dataclass(frozen=True, slots=True)
class ShareSessionInfo:
    """Connection metadata and live snapshot emitted for a LAN sharing session."""

    host: str
    port: int
    token: str
    url: str
    opds_url: str
    expires_at: str
    qr_matrix: list[list[bool]]
    qr_svg: str
    books: tuple[dict[str, Any], ...]
    mode: str = ShareMode.SINGLE.value
    bind_host: str = "0.0.0.0"
    interface_name: str = "lan"
    interface_kind: str = "lan"
    is_lan_reachable: bool = True
    is_loopback: bool = False
    ttl_seconds: int = 900
    remaining_seconds: int = 900
    interfaces: tuple[dict[str, Any], ...] = ()
    download_count: int = 0
    bytes_transferred: int = 0
    active_connections: int = 0
    recent_failures: tuple[dict[str, Any], ...] = ()

    def to_json_dict(self) -> dict[str, Any]:
        return {
            "status": "listening",
            "mode": self.mode,
            "host": self.host,
            "bind_host": self.bind_host,
            "interface_name": self.interface_name,
            "interface_kind": self.interface_kind,
            "is_lan_reachable": self.is_lan_reachable,
            "is_loopback": self.is_loopback,
            "port": self.port,
            "token": self.token,
            "url": self.url,
            "opds_url": self.opds_url,
            "expires_at": self.expires_at,
            "ttl_seconds": self.ttl_seconds,
            "remaining_seconds": self.remaining_seconds,
            "qr_matrix": self.qr_matrix,
            "qr_svg": self.qr_svg,
            "books": list(self.books),
            "interfaces": list(self.interfaces),
            "download_count": self.download_count,
            "bytes_transferred": self.bytes_transferred,
            "active_connections": self.active_connections,
            "recent_failures": list(self.recent_failures),
        }


def parse_byte_range(range_header: str, total_size: int) -> tuple[int, int] | None:
    """Parse a single RFC 9110 ``Range: bytes=...`` header.

    Returns ``(start, end)`` inclusive, or ``None`` if unsatisfiable/malformed.
    """
    if total_size <= 0:
        return None
    raw = range_header.strip()
    if not raw.lower().startswith("bytes="):
        return None
    spec = raw[6:].strip()
    if "," in spec or "-" not in spec:
        return None
    start_str, end_str = spec.split("-", 1)
    start_str = start_str.strip()
    end_str = end_str.strip()
    try:
        if not start_str:
            # Suffix range: bytes=-N
            suffix_len = int(end_str)
            if suffix_len <= 0:
                return None
            start = max(0, total_size - suffix_len)
            end = total_size - 1
            return (start, end)
        start = int(start_str)
        end = total_size - 1 if not end_str else int(end_str)
    except ValueError:
        return None
    if start < 0 or start >= total_size or end < start:
        return None
    return (start, min(end, total_size - 1))


def _generate_secure_token() -> str:
    # 24 random bytes -> 192 bits of entropy (>= 128-bit requirement), 32 URL-safe chars
    return secrets.token_urlsafe(24)


def redact_token(token: str) -> str:
    """Return a log-safe redacted representation of a transfer token."""
    if len(token) <= 6:
        return "***"
    return f"{token[:3]}…{token[-3:]}"


class _ReusableThreadingHTTPServer(ThreadingHTTPServer):
    # On POSIX, SO_REUSEADDR allows rapid rebind across TIME_WAIT while still
    # failing with EADDRINUSE if another listener is active. On Windows,
    # SO_REUSEADDR allows port hijacking or raises WSAEACCES (10013) against
    # exclusive listeners, so disable it and request SO_EXCLUSIVEADDRUSE.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class _ReusableThreadingHTTPServerV6(_ReusableThreadingHTTPServer):
    address_family = socket.AF_INET6


class LanBookShareServer:
    """Token-authenticated local HTTP Wireless Library & OPDS 1.2 server."""

    def __init__(
        self,
        books: Sequence[SharedBookItem],
        *,
        mode: ShareMode | None = None,
        bind_host: str | None = None,
        advertised_host: str | None = None,
        preferred_interface: str | None = None,
        port: int = 0,
        ttl_seconds: int = 900,
        token: str | None = None,
        library_title: str = "ScribeForge 局域网无线书库",
        qr_error_correction: str = "M",
        allow_empty_bookshelf: bool = False,
    ) -> None:
        if not books and not allow_empty_bookshelf:
            raise ValueError("At least one book must be provided to share")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        if port < 0 or port > 65535:
            raise ValueError("port must be between 0 and 65535")

        self._books: tuple[SharedBookItem, ...] = tuple(books)
        self._books_by_id: dict[str, SharedBookItem] = {b.book_id: b for b in self._books}
        if mode is not None:
            self._mode = mode
        elif len(self._books) == 1:
            self._mode = ShareMode.SINGLE
        else:
            self._mode = ShareMode.MULTI

        self._requested_bind_host = bind_host
        self._requested_advertised_host = advertised_host
        self._preferred_interface = preferred_interface
        self._requested_port = port
        self._ttl_seconds = ttl_seconds
        self._initial_token = token
        self._token = token or _generate_secure_token()
        self._library_title = library_title
        self._qr_ec = qr_error_correction

        self._lock = threading.RLock()
        self._state = ServerState.IDLE
        self._revoked = False
        self._download_count = 0
        self._bytes_transferred = 0
        self._active_connections = 0
        self._recent_failures: deque[DownloadFailureRecord] = deque(maxlen=_MAX_FAILURE_HISTORY)
        self._auth_failures_by_ip: dict[str, deque[float]] = {}
        self._cover_cache: dict[str, tuple[bytes, str] | None] = {}

        self._httpd: ThreadingHTTPServer | None = None
        self._server_thread: threading.Thread | None = None
        self._timer: threading.Timer | None = None
        self._session: ShareSessionInfo | None = None
        self._selected_iface: NetworkInterfaceCandidate | None = None
        self._discovered_ifaces: tuple[NetworkInterfaceCandidate, ...] = ()
        self._expires_monotonic: float = 0.0
        self._expires_utc: datetime | None = None
        self._updated_iso: str = ""
        self._atexit_registered = False

    @property
    def state(self) -> ServerState:
        with self._lock:
            return self._state

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._state is ServerState.RUNNING and not self._revoked

    @property
    def download_count(self) -> int:
        with self._lock:
            return self._download_count

    @property
    def bytes_transferred(self) -> int:
        with self._lock:
            return self._bytes_transferred

    @property
    def active_connections(self) -> int:
        with self._lock:
            return self._active_connections

    @property
    def recent_failures(self) -> tuple[DownloadFailureRecord, ...]:
        with self._lock:
            return tuple(self._recent_failures)

    @property
    def session(self) -> ShareSessionInfo | None:
        with self._lock:
            return self._session

    def _record_failure(
        self,
        *,
        book_id: str,
        book_title: str,
        reason: str,
        status_code: int,
        client_ip: str,
    ) -> None:
        record = DownloadFailureRecord(
            timestamp=datetime.now(timezone.utc).isoformat(),
            book_id=book_id,
            book_title=book_title,
            reason=reason,
            status_code=status_code,
            client_ip=client_ip,
        )
        with self._lock:
            self._recent_failures.append(record)

    def _is_rate_limited(self, client_ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            bucket = self._auth_failures_by_ip.get(client_ip)
            if not bucket:
                return False
            while bucket and now - bucket[0] > _AUTH_WINDOW_SECONDS:
                bucket.popleft()
            return len(bucket) >= _AUTH_MAX_FAILURES_PER_IP

    def _record_auth_failure(self, client_ip: str) -> bool:
        """Record an auth failure and return True if the client is now rate-limited."""
        now = time.monotonic()
        with self._lock:
            bucket = self._auth_failures_by_ip.setdefault(client_ip, deque())
            while bucket and now - bucket[0] > _AUTH_WINDOW_SECONDS:
                bucket.popleft()
            bucket.append(now)
            return len(bucket) >= _AUTH_MAX_FAILURES_PER_IP

    def _verify_token(self, provided: str) -> bool:
        with self._lock:
            if self._revoked or self._state is not ServerState.RUNNING or not self._token:
                return False
            expected = self._token
        return bool(provided) and secrets.compare_digest(provided, expected)

    def _get_cover(self, book: SharedBookItem) -> tuple[bytes, str] | None:
        with self._lock:
            if book.book_id in self._cover_cache:
                return self._cover_cache[book.book_id]
        result = extract_epub_cover_bytes(book.path)
        with self._lock:
            self._cover_cache[book.book_id] = result
        return result

    def _build_session_locked(self, *, bound_port: int, bind_host: str) -> ShareSessionInfo:
        assert self._selected_iface is not None
        assert self._expires_utc is not None
        url_host = self._selected_iface.url_host()
        base_url = f"http://{url_host}:{bound_port}"
        encoded_token = quote(self._token, safe="")
        landing_url = f"{base_url}/?token={encoded_token}"
        opds_url = f"{base_url}/opds?token={encoded_token}"
        qr_matrix = encode_qr_matrix(landing_url, error_correction=self._qr_ec)
        qr_svg = render_qr_svg(landing_url, error_correction=self._qr_ec)
        remaining = max(0, int(self._expires_monotonic - time.monotonic()))
        return ShareSessionInfo(
            mode=self._mode.value,
            host=self._selected_iface.address,
            bind_host=bind_host,
            interface_name=self._selected_iface.name,
            interface_kind=self._selected_iface.kind,
            is_lan_reachable=self._selected_iface.is_lan_reachable,
            is_loopback=self._selected_iface.is_loopback,
            port=bound_port,
            token=self._token,
            url=landing_url,
            opds_url=opds_url,
            expires_at=self._expires_utc.isoformat(),
            ttl_seconds=self._ttl_seconds,
            remaining_seconds=remaining,
            qr_matrix=qr_matrix,
            qr_svg=qr_svg,
            books=tuple(
                {
                    "id": b.book_id,
                    "title": b.title,
                    "author": b.author,
                    "filename": b.path.name,
                    "media_type": b.media_type,
                    "size_bytes": b.size_bytes,
                    "has_cover": b.has_cover,
                    "available": b.path.is_file(),
                }
                for b in self._books
            ),
            interfaces=tuple(item.to_json_dict() for item in self._discovered_ifaces),
            download_count=self._download_count,
            bytes_transferred=self._bytes_transferred,
            active_connections=self._active_connections,
            recent_failures=tuple(f.to_json_dict() for f in self._recent_failures),
        )

    def _schedule_ttl_timer_locked(self, delay_seconds: float) -> None:
        if self._timer is not None:
            self._timer.cancel()
        timer = threading.Timer(max(0.05, delay_seconds), self.stop)
        timer.daemon = True
        timer.start()
        self._timer = timer

    def _resolve_authorized_book(self, identifier: str) -> SharedBookItem | None:
        # Reject any path separators or traversal attempts outright
        if "/" in identifier or "\\" in identifier or ".." in identifier:
            return None
        book = self._books_by_id.get(identifier)
        if book is not None:
            return book
        # Backwards-compatible numeric index lookup strictly within authorized list
        if identifier.isdigit():
            idx = int(identifier)
            if 0 <= idx < len(self._books):
                return self._books[idx]
        return None

    def _make_handler_class(self) -> type[BaseHTTPRequestHandler]:
        owner = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format: str, *args: object) -> None:
                return  # Keep stdout clean for JSON handshake; never log tokens

            def _client_ip(self) -> str:
                return str(self.client_address[0]) if self.client_address else "unknown"

            def _send_security_headers(self, *, is_html: bool = False) -> None:
                self.send_header("Cache-Control", "no-store, private")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("X-Frame-Options", "DENY")
                if is_html:
                    self.send_header(
                        "Content-Security-Policy",
                        "default-src 'none'; style-src 'unsafe-inline'; "
                        "script-src 'unsafe-inline'; img-src 'self' data:; "
                        "connect-src 'self'; form-action 'self'; frame-ancestors 'none'",
                    )

            def _extract_token(self, query: dict[str, list[str]]) -> str:
                token_param = (query.get("token") or [""])[0]
                if token_param:
                    return token_param
                token_header = self.headers.get("X-ScribeForge-Token", "")
                if token_header:
                    return token_header.strip()
                auth_header = self.headers.get("Authorization", "")
                if auth_header.startswith("Basic "):
                    try:
                        decoded = base64.b64decode(auth_header[6:].strip()).decode("utf-8")
                        user, _, pwd = decoded.partition(":")
                        return pwd or user
                    except (ValueError, UnicodeDecodeError):
                        return ""
                return ""

            def _check_auth(self, query: dict[str, list[str]]) -> bool:
                client_ip = self._client_ip()
                if not owner.is_running:
                    self._send_text(HTTPStatus.SERVICE_UNAVAILABLE, "503 Share session stopped\n")
                    return False
                if owner._is_rate_limited(client_ip):
                    self.send_response(HTTPStatus.TOO_MANY_REQUESTS)
                    self._send_security_headers()
                    self.send_header("Retry-After", str(int(_AUTH_WINDOW_SECONDS)))
                    body = b"429 Too Many Requests: authentication rate limit exceeded\n"
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(body)
                    return False
                provided = self._extract_token(query)
                if owner._verify_token(provided):
                    return True
                limited = owner._record_auth_failure(client_ip)
                owner._record_failure(
                    book_id="",
                    book_title="",
                    reason="鉴权令牌无效或已过期",
                    status_code=int(
                        HTTPStatus.TOO_MANY_REQUESTS if limited else HTTPStatus.FORBIDDEN
                    ),
                    client_ip=client_ip,
                )
                self._send_text(
                    HTTPStatus.FORBIDDEN,
                    "403 Forbidden: invalid or missing transfer token\n",
                )
                return False

            def _send_text(self, status: HTTPStatus, message: str) -> None:
                body = message.encode("utf-8")
                self.send_response(status)
                self._send_security_headers()
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    try:
                        self.wfile.write(body)
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        pass

            def _server_base_url_and_token(self) -> tuple[str, str, str, str]:
                with owner._lock:
                    assert owner._session is not None
                    assert owner._selected_iface is not None
                    url_host = owner._selected_iface.url_host()
                    base_url = f"http://{url_host}:{owner._session.port}"
                    return base_url, owner._token, owner._updated_iso, owner._session.expires_at

            def _check_host_header(self) -> bool:
                raw_host = (self.headers.get("Host") or "").strip().lower()
                if not raw_host:
                    return True
                # Strip optional :port (handling bracketed IPv6 like [::1]:8080)
                if raw_host.startswith("["):
                    host_only = raw_host.split("]", 1)[0].lstrip("[")
                else:
                    host_only = raw_host.rsplit(":", 1)[0]
                allowed: set[str] = {"127.0.0.1", "localhost", "::1"}
                with owner._lock:
                    if owner._session is not None:
                        allowed.add(owner._session.host.lower())
                    for iface in owner._discovered_ifaces:
                        allowed.add(iface.address.lower())
                if host_only in allowed:
                    return True
                owner._record_failure(
                    book_id="",
                    book_title="",
                    reason=f"拒绝非法 Host 请求头: {host_only[:64]}",
                    status_code=int(HTTPStatus.BAD_REQUEST),
                    client_ip=self._client_ip(),
                )
                self._send_text(HTTPStatus.BAD_REQUEST, "400 Bad Request: invalid Host header\n")
                return False

            def _handle_request(self, *, head_only: bool) -> None:
                if not self._check_host_header():
                    return
                parsed = urlparse(self.path)
                query = parse_qs(parsed.query)
                if not self._check_auth(query):
                    return

                base_url, current_token, updated_iso, expires_at = self._server_base_url_and_token()
                req_path = parsed.path

                if req_path in ("", "/"):
                    body = render_mobile_library_html(
                        owner._books,
                        base_url=base_url,
                        token=current_token,
                        share_mode=owner._mode.value,
                        library_title=owner._library_title,
                        expires_at=expires_at,
                    ).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self._send_security_headers(is_html=True)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(body)
                    return

                if req_path == "/opds":
                    try:
                        page = int((query.get("page") or ["1"])[0])
                    except ValueError:
                        page = 1
                    try:
                        per_page = int((query.get("per_page") or ["25"])[0])
                    except ValueError:
                        per_page = 25
                    xml_bytes = build_opds_catalog_xml(
                        owner._books,
                        base_url=base_url,
                        token=current_token,
                        updated_iso=updated_iso,
                        feed_title=owner._library_title,
                        page=page,
                        per_page=per_page,
                    ).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self._send_security_headers()
                    self.send_header(
                        "Content-Type",
                        "application/atom+xml;profile=opds-catalog;kind=acquisition;charset=utf-8",
                    )
                    self.send_header("Content-Length", str(len(xml_bytes)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(xml_bytes)
                    return

                if req_path == "/api/status":
                    snap = owner.status_snapshot()
                    snap.pop("token", None)
                    payload_bytes = json.dumps(snap, ensure_ascii=False).encode("utf-8")
                    self.send_response(HTTPStatus.OK)
                    self._send_security_headers()
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(payload_bytes)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(payload_bytes)
                    return

                if req_path.startswith("/cover/"):
                    raw_id = req_path[len("/cover/") :].strip("/")
                    book = owner._resolve_authorized_book(raw_id)
                    if book is None:
                        self._send_text(HTTPStatus.NOT_FOUND, "404 Not Found\n")
                        return
                    cover = owner._get_cover(book)
                    if cover is None:
                        self._send_text(HTTPStatus.NOT_FOUND, "404 No cover image\n")
                        return
                    cover_bytes, cover_mime = cover
                    self.send_response(HTTPStatus.OK)
                    self._send_security_headers()
                    self.send_header("Content-Type", cover_mime)
                    self.send_header("Content-Length", str(len(cover_bytes)))
                    self.end_headers()
                    if not head_only:
                        self.wfile.write(cover_bytes)
                    return

                if req_path.startswith("/download/"):
                    raw_id = req_path[len("/download/") :].strip("/")
                    book = owner._resolve_authorized_book(raw_id)
                    if book is None:
                        owner._record_failure(
                            book_id=raw_id,
                            book_title="",
                            reason="请求的书籍不在本次授权共享清单中",
                            status_code=int(HTTPStatus.NOT_FOUND),
                            client_ip=self._client_ip(),
                        )
                        self._send_text(HTTPStatus.NOT_FOUND, "404 Not Found\n")
                        return
                    self._stream_book(book, head_only=head_only)
                    return

                self._send_text(HTTPStatus.NOT_FOUND, "404 Not Found\n")

            def _stream_book(self, book: SharedBookItem, *, head_only: bool) -> None:
                client_ip = self._client_ip()
                # Re-validate authorized file live on every transfer
                try:
                    resolved = book.path.resolve()
                    if resolved != book.path or not resolved.is_file():
                        owner._record_failure(
                            book_id=book.book_id,
                            book_title=book.title,
                            reason="文件已被移动或删除",
                            status_code=int(HTTPStatus.GONE),
                            client_ip=client_ip,
                        )
                        self._send_text(
                            HTTPStatus.GONE,
                            "410 Gone: shared book file was moved or deleted\n",
                        )
                        return
                    stat = resolved.stat()
                    total_size = stat.st_size
                    if not os.access(resolved, os.R_OK):
                        raise PermissionError("file is not readable")
                except PermissionError:
                    owner._record_failure(
                        book_id=book.book_id,
                        book_title=book.title,
                        reason="文件权限不足，无法读取",
                        status_code=int(HTTPStatus.FORBIDDEN),
                        client_ip=client_ip,
                    )
                    self._send_text(HTTPStatus.FORBIDDEN, "403 Forbidden: file unreadable\n")
                    return
                except OSError:
                    owner._record_failure(
                        book_id=book.book_id,
                        book_title=book.title,
                        reason="文件已失效或无法访问",
                        status_code=int(HTTPStatus.GONE),
                        client_ip=client_ip,
                    )
                    self._send_text(HTTPStatus.GONE, "410 Gone: shared book unavailable\n")
                    return

                range_header = self.headers.get("Range")
                start = 0
                end = max(0, total_size - 1)
                status = HTTPStatus.OK
                if range_header:
                    parsed_range = parse_byte_range(range_header, total_size)
                    if parsed_range is None:
                        self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                        self._send_security_headers()
                        self.send_header("Content-Range", f"bytes */{total_size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    start, end = parsed_range
                    status = HTTPStatus.PARTIAL_CONTENT

                content_length = (end - start + 1) if total_size > 0 else 0
                ascii_fallback = f"book{book.path.suffix}"
                utf8_name = quote(book.path.name, safe="")
                etag = f'"{book.book_id}-{total_size}-{int(stat.st_mtime)}"'

                with owner._lock:
                    owner._active_connections += 1
                sent_bytes = 0
                completed = False
                try:
                    with resolved.open("rb") as fh:
                        if start > 0:
                            fh.seek(start)
                        self.send_response(status)
                        self._send_security_headers()
                        self.send_header("Content-Type", book.media_type)
                        self.send_header("Content-Length", str(content_length))
                        self.send_header("Accept-Ranges", "bytes")
                        self.send_header("ETag", etag)
                        if status is HTTPStatus.PARTIAL_CONTENT:
                            self.send_header("Content-Range", f"bytes {start}-{end}/{total_size}")
                        self.send_header(
                            "Content-Disposition",
                            f'attachment; filename="{ascii_fallback}"; '
                            f"filename*=UTF-8''{utf8_name}",
                        )
                        self.end_headers()
                        if head_only:
                            completed = True
                            return
                        remaining = content_length
                        while remaining > 0:
                            if not owner.is_running:
                                break
                            chunk = fh.read(min(_CHUNK_SIZE, remaining))
                            if not chunk:
                                break
                            self.wfile.write(chunk)
                            sent_bytes += len(chunk)
                            remaining -= len(chunk)
                        completed = remaining == 0
                except (BrokenPipeError, ConnectionResetError, TimeoutError):
                    owner._record_failure(
                        book_id=book.book_id,
                        book_title=book.title,
                        reason="客户端在传输中途断开连接",
                        status_code=499,
                        client_ip=client_ip,
                    )
                except PermissionError:
                    owner._record_failure(
                        book_id=book.book_id,
                        book_title=book.title,
                        reason="读取文件时权限变更",
                        status_code=int(HTTPStatus.FORBIDDEN),
                        client_ip=client_ip,
                    )
                except OSError as exc:
                    owner._record_failure(
                        book_id=book.book_id,
                        book_title=book.title,
                        reason=f"文件读取异常：{exc.strerror or type(exc).__name__}",
                        status_code=int(HTTPStatus.INTERNAL_SERVER_ERROR),
                        client_ip=client_ip,
                    )
                finally:
                    with owner._lock:
                        owner._active_connections = max(0, owner._active_connections - 1)
                        owner._bytes_transferred += sent_bytes
                        if completed and not head_only:
                            owner._download_count += 1

            def do_GET(self) -> None:
                self._handle_request(head_only=False)

            def do_HEAD(self) -> None:
                self._handle_request(head_only=True)

        return _Handler

    def start(self) -> ShareSessionInfo:
        """Start (or idempotently return running) LAN wireless transfer server."""
        with self._lock:
            if (
                self._state is ServerState.RUNNING
                and self._httpd is not None
                and self._session is not None
            ):
                return self._session

            # Ensure clean state if restarting after stop()
            if self._state is ServerState.STOPPED:
                self._revoked = False
                self._token = self._initial_token or _generate_secure_token()
                self._auth_failures_by_ip.clear()

            discovered = discover_network_interfaces(include_ipv6=True, include_loopback=True)
            selected = select_advertised_interface(
                preferred_host=self._requested_advertised_host,
                preferred_interface=self._preferred_interface,
                candidates=discovered,
            )
            self._discovered_ifaces = tuple(discovered)
            self._selected_iface = selected

            if self._requested_bind_host is not None:
                bind_host = self._requested_bind_host
            elif selected.is_loopback:
                bind_host = "127.0.0.1" if selected.family == "ipv4" else "::1"
            else:
                bind_host = "0.0.0.0" if selected.family == "ipv4" else "::"

            server_cls = (
                _ReusableThreadingHTTPServerV6 if ":" in bind_host else _ReusableThreadingHTTPServer
            )
            handler_cls = self._make_handler_class()
            httpd: ThreadingHTTPServer | None = None
            try:
                httpd = server_cls((bind_host, self._requested_port), handler_cls)
                bound_port = int(httpd.server_address[1])
                now = datetime.now(timezone.utc)
                self._expires_utc = now + timedelta(seconds=self._ttl_seconds)
                self._expires_monotonic = time.monotonic() + self._ttl_seconds
                self._updated_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
                self._state = ServerState.RUNNING
                self._revoked = False
                self._httpd = httpd
                self._session = self._build_session_locked(
                    bound_port=bound_port, bind_host=bind_host
                )
                thread = threading.Thread(
                    target=httpd.serve_forever,
                    kwargs={"poll_interval": 0.2},
                    name="scribeforge-lan-share",
                    daemon=True,
                )
                self._server_thread = thread
                thread.start()
                self._schedule_ttl_timer_locked(float(self._ttl_seconds))
                if not self._atexit_registered:
                    atexit.register(self.stop)
                    self._atexit_registered = True
                return self._session
            except OSError as exc:
                self._state = ServerState.STOPPED
                self._revoked = True
                self._session = None
                if self._timer is not None:
                    self._timer.cancel()
                    self._timer = None
                if httpd is not None:
                    try:
                        httpd.server_close()
                    except OSError:
                        pass
                self._httpd = None
                self._server_thread = None
                mapped = _classify_bind_error(exc, bind_host, self._requested_port)
                if mapped is not exc:
                    raise mapped from exc
                raise

    def extend_ttl(self, extra_seconds: int = 900) -> ShareSessionInfo:
        """Extend the active sharing session TTL and reschedule auto-shutdown."""
        if extra_seconds <= 0:
            raise ValueError("extra_seconds must be positive")
        with self._lock:
            if (
                self._state is not ServerState.RUNNING
                or self._httpd is None
                or self._session is None
            ):
                raise RuntimeError("Cannot extend TTL when server is not running")
            now = datetime.now(timezone.utc)
            base_monotonic = max(time.monotonic(), self._expires_monotonic)
            self._expires_monotonic = base_monotonic + extra_seconds
            remaining = self._expires_monotonic - time.monotonic()
            self._expires_utc = now + timedelta(seconds=remaining)
            self._ttl_seconds = max(self._ttl_seconds, int(remaining))
            self._schedule_ttl_timer_locked(remaining)
            self._session = self._build_session_locked(
                bound_port=self._session.port,
                bind_host=self._session.bind_host,
            )
            return self._session

    def rotate_token(self) -> ShareSessionInfo:
        """Immediately revoke the current token and issue a fresh 192-bit token + QR."""
        with self._lock:
            if (
                self._state is not ServerState.RUNNING
                or self._httpd is None
                or self._session is None
            ):
                raise RuntimeError("Cannot rotate token when server is not running")
            self._token = _generate_secure_token()
            self._auth_failures_by_ip.clear()
            self._session = self._build_session_locked(
                bound_port=self._session.port,
                bind_host=self._session.bind_host,
            )
            return self._session

    def status_snapshot(self) -> dict[str, Any]:
        """Return a thread-safe live status payload for Desktop/CLI polling."""
        with self._lock:
            if self._state is ServerState.RUNNING and self._session is not None:
                remaining = max(0, int(self._expires_monotonic - time.monotonic()))
                payload = self._session.to_json_dict()
                payload["remaining_seconds"] = remaining
                payload["download_count"] = self._download_count
                payload["bytes_transferred"] = self._bytes_transferred
                payload["active_connections"] = self._active_connections
                payload["recent_failures"] = [f.to_json_dict() for f in self._recent_failures]
                payload["books"] = [
                    {
                        "id": b.book_id,
                        "title": b.title,
                        "author": b.author,
                        "filename": b.path.name,
                        "media_type": b.media_type,
                        "size_bytes": b.size_bytes,
                        "has_cover": b.has_cover,
                        "available": b.path.is_file(),
                    }
                    for b in self._books
                ]
                return payload
            return {
                "status": self._state.value,
                "mode": self._mode.value,
                "remaining_seconds": 0,
                "download_count": self._download_count,
                "bytes_transferred": self._bytes_transferred,
                "active_connections": self._active_connections,
                "recent_failures": [f.to_json_dict() for f in self._recent_failures],
            }

    def stop(self) -> None:
        """Immediately revoke token, stop accepting requests, and release port & threads."""
        with self._lock:
            self._revoked = True
            self._token = ""
            self._state = ServerState.STOPPED
            timer = self._timer
            self._timer = None
            httpd = self._httpd
            self._httpd = None
            thread = self._server_thread
            self._server_thread = None
            self._session = None

        if timer is not None:
            timer.cancel()
        if httpd is not None:
            try:
                httpd.shutdown()
            except OSError:
                pass
            try:
                httpd.server_close()
            except OSError:
                pass
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=3.0)

    def __enter__(self) -> LanBookShareServer:  # noqa: PYI034
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()
