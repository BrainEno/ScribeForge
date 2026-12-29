"""CLI parser registration and runner for LAN wireless book sharing (#319) and colophon flags (#318)."""

from __future__ import annotations

import argparse
import json
import signal
import sys
import threading
import time
from pathlib import Path
from typing import TextIO

from scribeforge.delivery.firewall_diagnostics import inspect_windows_firewall_for_port
from scribeforge.delivery.lan_server import (
    BindAddressUnavailableError,
    LanBookShareServer,
    PortInUseError,
    PortPermissionError,
    SharedBookItem,
    ShareMode,
    collect_bookshelf_items,
)
from scribeforge.delivery.network import discover_network_interfaces

from ._common import EXIT_FATAL, EXIT_OK


def add_colophon_export_arguments(export: argparse.ArgumentParser) -> None:
    """Attach optional personal colophon & Ex-Libris flags to the ``export`` parser."""
    export.add_argument(
        "--colophon",
        action="store_true",
        help="Embed a personal digital restoration colophon & Ex-Libris bookplate and write a .colophon.json sidecar.",
    )
    export.add_argument(
        "--ex-libris-owner",
        default="",
        help="Owner name printed on the Ex-Libris bookplate (implies --colophon when non-empty).",
    )
    export.add_argument(
        "--ex-libris-motto",
        default="",
        help="Optional personal motto printed on the Ex-Libris bookplate.",
    )
    export.add_argument(
        "--ex-libris-style",
        choices=("classic_seal", "minimal_press", "editorial_crest"),
        default="classic_seal",
        help="Vector Ex-Libris bookplate style (default: classic_seal).",
    )
    export.add_argument(
        "--archive-serial",
        default="",
        help="Optional custom personal archive serial number for the colophon.",
    )


def register_share_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the ``share`` subcommand for LAN wireless transfer & OPDS 1.2 library."""
    share = subparsers.add_parser(
        "share",
        help="Serve exported book file(s) or an authorized bookshelf over local Wi-Fi with QR code and OPDS 1.2 feed.",
    )
    share.add_argument(
        "--file",
        type=Path,
        action="append",
        default=[],
        help="Exported book file to share (repeatable for multi-book mode).",
    )
    share.add_argument(
        "--bookshelf-dir",
        type=Path,
        default=None,
        help="Explicitly authorized bookshelf directory to share as a temporary wireless library.",
    )
    share.add_argument(
        "--recursive",
        action="store_true",
        help="When using --bookshelf-dir, also include ebook files in subdirectories.",
    )
    share.add_argument(
        "--mode",
        choices=("auto", "single", "multi", "bookshelf"),
        default="auto",
        help="Sharing mode: auto (default), single, multi, or bookshelf.",
    )
    share.add_argument(
        "--title",
        default=None,
        help="Display title for a single shared book or the wireless library heading.",
    )
    share.add_argument("--author", default="", help="Optional author metadata for OPDS feed.")
    share.add_argument("--language", default="zh-CN", help="BCP 47 language tag (default: zh-CN).")
    share.add_argument(
        "--interface",
        default=None,
        help="Preferred network interface name (e.g. en0, Wi-Fi, eth0).",
    )
    share.add_argument(
        "--host",
        default=None,
        help="Explicit advertised LAN host/IP (default: auto-selected physical LAN adapter).",
    )
    share.add_argument(
        "--port",
        type=int,
        default=0,
        help="TCP port to listen on (default: 0 for ephemeral free port).",
    )
    share.add_argument(
        "--ttl",
        type=int,
        default=900,
        help="Auto-shutdown timeout in seconds (default: 900).",
    )
    share.add_argument(
        "--list-interfaces",
        action="store_true",
        help="List discovered local network interfaces and exit without starting the server.",
    )
    share.add_argument(
        "--control-stdin",
        action="store_true",
        help="Accept JSON-line control commands (status, extend, rotate_token, stop) on stdin.",
    )
    share.add_argument(
        "--once",
        action="store_true",
        help="Print session info and exit immediately after verifying startup (useful for smoke tests).",
    )
    share.add_argument("--json", action="store_true", help="Emit machine-readable JSON handshake.")


def _emit_json_line(payload: dict[str, object], out: TextIO) -> None:
    print(json.dumps(payload, ensure_ascii=False), file=out, flush=True)


def _control_loop(server: LanBookShareServer, out: TextIO, stop_event: threading.Event) -> None:
    """Read JSON-line control commands from stdin for live Desktop management."""
    for raw_line in sys.stdin:
        if stop_event.is_set() or not server.is_running:
            break
        line = raw_line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if not isinstance(req, dict):
                raise TypeError("control command must be a JSON object")
            cmd = str(req.get("cmd") or "").strip().lower()
            if cmd == "status":
                _emit_json_line({"event": "status", **server.status_snapshot()}, out)
            elif cmd == "extend":
                seconds = int(req.get("seconds", 900))
                session = server.extend_ttl(seconds)
                _emit_json_line({"event": "extended", **session.to_json_dict()}, out)
            elif cmd == "rotate_token":
                session = server.rotate_token()
                _emit_json_line({"event": "token_rotated", **session.to_json_dict()}, out)
            elif cmd == "stop":
                server.stop()
                _emit_json_line({"event": "stopped", **server.status_snapshot()}, out)
                stop_event.set()
                break
            else:
                _emit_json_line({"event": "error", "message": f"unknown command: {cmd}"}, out)
        except Exception as exc:  # noqa: BLE001
            _emit_json_line({"event": "error", "message": str(exc)}, out)


def _share(args: argparse.Namespace, out: TextIO) -> int:
    """Serve exported book files or a bookshelf over LAN with QR code and OPDS 1.2 (#319)."""
    if getattr(args, "list_interfaces", False):
        interfaces = discover_network_interfaces(include_ipv6=True, include_loopback=True)
        if getattr(args, "json", False):
            _emit_json_line(
                {"interfaces": [item.to_json_dict() for item in interfaces]},
                out,
            )
        else:
            for item in interfaces:
                tag = "LAN" if item.is_lan_reachable else item.kind.upper()
                print(f"{item.name:16s} {item.address:30s} [{tag}]", file=out)
        return EXIT_OK

    files: list[Path] = list(getattr(args, "file", []) or [])
    bookshelf_dir: Path | None = getattr(args, "bookshelf_dir", None)
    if not files and bookshelf_dir is None:
        print("error: at least one --file or --bookshelf-dir is required", file=sys.stderr)
        return EXIT_FATAL

    language = str(getattr(args, "language", "zh-CN") or "zh-CN")
    author = str(getattr(args, "author", "") or "")
    raw_mode = str(getattr(args, "mode", "auto") or "auto")
    items: list[SharedBookItem] = []

    try:
        if bookshelf_dir is not None:
            items.extend(
                collect_bookshelf_items(
                    bookshelf_dir,
                    language=language,
                    recursive=bool(getattr(args, "recursive", False)),
                )
            )
        for path in files:
            items.append(
                SharedBookItem.from_file(
                    path,
                    title=args.title if (len(files) == 1 and bookshelf_dir is None) else None,
                    author=author,
                    language=language,
                )
            )
    except (FileNotFoundError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL

    if raw_mode == "auto":
        if bookshelf_dir is not None:
            mode = ShareMode.BOOKSHELF
        elif len(items) == 1:
            mode = ShareMode.SINGLE
        else:
            mode = ShareMode.MULTI
    else:
        mode = ShareMode(raw_mode)

    if not items and mode is not ShareMode.BOOKSHELF:
        print("error: no supported ebook files found to share", file=sys.stderr)
        return EXIT_FATAL

    ttl = int(getattr(args, "ttl", 900))
    if ttl <= 0:
        print("error: --ttl must be positive", file=sys.stderr)
        return EXIT_FATAL

    library_title = (
        str(args.title).strip()
        if (args.title and mode is not ShareMode.SINGLE)
        else "ScribeForge 局域网无线书库"
    )
    server = LanBookShareServer(
        items,
        mode=mode,
        advertised_host=getattr(args, "host", None),
        preferred_interface=getattr(args, "interface", None),
        port=int(getattr(args, "port", 0)),
        ttl_seconds=ttl,
        library_title=library_title,
        allow_empty_bookshelf=(mode is ShareMode.BOOKSHELF),
    )

    stop_event = threading.Event()

    def _handle_signal(_signum: int, _frame: object) -> None:
        stop_event.set()
        server.stop()

    prev_sigterm = None
    if threading.current_thread() is threading.main_thread():
        try:
            prev_sigterm = signal.signal(signal.SIGTERM, _handle_signal)
        except (OSError, ValueError):
            prev_sigterm = None

    try:
        session = server.start()
        firewall_diag = inspect_windows_firewall_for_port(session.port)
        if getattr(args, "json", False):
            payload = dict(session.to_json_dict())
            payload["firewall_diagnostics"] = firewall_diag.to_json_dict()
            _emit_json_line(payload, out)
        else:
            print(f"LAN wireless transfer ready: {session.url}", file=out, flush=True)
            print(f"OPDS 1.2 catalog feed:      {session.opds_url}", file=out, flush=True)
            print(
                f"Interface:                  {session.interface_name} ({session.interface_kind})",
                file=out,
                flush=True,
            )
            if session.is_loopback:
                print(
                    "Warning: no LAN adapter detected; 127.0.0.1 is local-only and unreachable from phones.",
                    file=out,
                    flush=True,
                )
            if firewall_diag.likely_blocked:
                print(
                    f"Firewall notice:            {firewall_diag.summary_en}",
                    file=out,
                    flush=True,
                )
                if firewall_diag.allow_port_powershell_cmd:
                    print(
                        f"Allow TCP port (Admin PS):  {firewall_diag.allow_port_powershell_cmd}",
                        file=out,
                        flush=True,
                    )
            print(f"Expires at:                 {session.expires_at}", file=out, flush=True)

        if getattr(args, "once", False):
            return EXIT_OK

        if getattr(args, "control_stdin", False):
            ctrl_thread = threading.Thread(
                target=_control_loop,
                args=(server, out, stop_event),
                name="scribeforge-share-ctrl",
                daemon=True,
            )
            ctrl_thread.start()

        while not stop_event.is_set() and server.is_running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        pass
    except PortInUseError as exc:
        if getattr(args, "json", False):
            _emit_json_line(
                {"status": "error", "error_code": "port_in_use", "message": str(exc)},
                out,
            )
        else:
            print(f"error: port already in use: {exc}", file=sys.stderr)
        return EXIT_FATAL
    except PortPermissionError as exc:
        if getattr(args, "json", False):
            _emit_json_line(
                {
                    "status": "error",
                    "error_code": "port_permission_denied",
                    "message": str(exc),
                },
                out,
            )
        else:
            print(f"error: port permission denied or reserved by OS: {exc}", file=sys.stderr)
        return EXIT_FATAL
    except BindAddressUnavailableError as exc:
        if getattr(args, "json", False):
            _emit_json_line(
                {
                    "status": "error",
                    "error_code": "bind_address_unavailable",
                    "message": str(exc),
                },
                out,
            )
        else:
            print(f"error: bind address unavailable: {exc}", file=sys.stderr)
        return EXIT_FATAL
    except (OSError, ValueError) as exc:
        if getattr(args, "json", False):
            _emit_json_line(
                {"status": "error", "error_code": "start_failed", "message": str(exc)},
                out,
            )
        else:
            print(f"error: failed to start LAN share server: {exc}", file=sys.stderr)
        return EXIT_FATAL
    finally:
        stop_event.set()
        server.stop()
        if prev_sigterm is not None and threading.current_thread() is threading.main_thread():
            try:
                signal.signal(signal.SIGTERM, prev_sigterm)
            except (OSError, ValueError):
                pass
    return EXIT_OK
