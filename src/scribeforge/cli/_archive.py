"""CLI subcommand ``scribeforge archive`` for portable ``.sfbundle`` export,
integrity verification, and self-healing restore / re-export (issue #322).
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from scribeforge.adapters.epub import build_epub
from scribeforge.adapters.export_check import check_epub
from scribeforge.delivery.sfbundle import (
    BundleIntegrityError,
    BundleMetadata,
    export_sfbundle,
    restore_sfbundle,
    verify_sfbundle,
)
from scribeforge.pipeline.proofread_workbench import load_book_from_store

from ._common import EXIT_FATAL, EXIT_OK


def register_archive_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the ``archive`` subcommand for ``.sfbundle`` lifecycle operations."""
    arch = subparsers.add_parser(
        "archive",
        help="Export, verify, and restore portable single-file .sfbundle book archives.",
    )
    arch_sub = arch.add_subparsers(dest="archive_action", required=True)

    # 1. archive export
    exp = arch_sub.add_parser(
        "export",
        help="Export a verified ScribeForge project store into a portable .sfbundle ZIP archive.",
    )
    exp.add_argument("--store", type=Path, required=True, help="Path to ScribeForge project store.")
    exp.add_argument("--out", type=Path, required=True, help="Destination .sfbundle path.")
    exp.add_argument(
        "--project-id", type=int, default=None, help="Optional project ID inside --store."
    )
    exp.add_argument("--author", default="", help="Optional author metadata.")
    exp.add_argument("--language", default="zh-CN", help="BCP 47 language tag (default: zh-CN).")
    exp.add_argument("--subtitle", default="", help="Optional book subtitle.")
    exp.add_argument("--publisher", default="", help="Optional publisher metadata.")
    exp.add_argument("--isbn", default="", help="Optional ISBN identifier.")
    exp.add_argument(
        "--colophon-json",
        type=Path,
        default=None,
        help="Optional path to a personal colophon JSON sidecar to embed in the bundle.",
    )
    exp.add_argument("--json", action="store_true", help="Emit JSON export report.")
    exp.set_defaults(func=run_archive_command)

    # 2. archive verify
    ver = arch_sub.add_parser(
        "verify",
        help="Verify SHA-256 checksums, manifest schema, and structural safety of a .sfbundle.",
    )
    ver.add_argument("bundle", type=Path, help="Path to the .sfbundle archive to verify.")
    ver.add_argument("--json", action="store_true", help="Emit JSON verification report.")
    ver.set_defaults(func=run_archive_command)

    # 3. archive restore
    res = arch_sub.add_parser(
        "restore",
        help="Restore a .sfbundle and optionally re-export directly to verified EPUB 3 without re-running OCR.",
    )
    res.add_argument("bundle", type=Path, help="Path to the .sfbundle archive to restore.")
    res.add_argument(
        "--reexport-epub",
        type=Path,
        default=None,
        help="Optional destination .epub path to immediately re-render and verify EPUB 3 output.",
    )
    res.add_argument(
        "--layout",
        choices=("chapter", "page"),
        default="chapter",
        help="EPUB layout when --reexport-epub is specified (default: chapter).",
    )
    res.add_argument("--json", action="store_true", help="Emit JSON restore summary.")
    res.set_defaults(func=run_archive_command)


def run_archive_command(args: argparse.Namespace, out: TextIO | None = None) -> int:
    stream = out or sys.stdout
    action = getattr(args, "archive_action", "")
    try:
        if action == "export":
            book, _ = load_book_from_store(args.store, project_id=args.project_id)
            colophon = None
            if args.colophon_json is not None:
                colophon = json.loads(args.colophon_json.read_text(encoding="utf-8"))
            meta = BundleMetadata(
                title=book.title,
                author=args.author,
                language=args.language,
                subtitle=args.subtitle,
                publisher=args.publisher,
                isbn=args.isbn,
            )
            report = export_sfbundle(book, args.out, metadata=meta, colophon=colophon)
            if args.json:
                print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), file=stream)
            else:
                print(
                    f"Exported .sfbundle -> {report.output_path} "
                    f"({report.page_count} page(s), {report.chapter_count} chapter(s), "
                    f"{report.archive_bytes} bytes, sha256={report.archive_sha256[:12]})",
                    file=stream,
                )
            return EXIT_OK

        if action == "verify":
            verify_report = verify_sfbundle(args.bundle)
            if args.json:
                print(
                    json.dumps(verify_report.to_dict(), ensure_ascii=False, indent=2), file=stream
                )
            else:
                verdict = "VALID" if verify_report.valid else "INVALID"
                print(
                    f".sfbundle verification: {verdict} "
                    f"({verify_report.verified_entries} verified entries, {len(verify_report.errors)} error(s))",
                    file=stream,
                )
                for err in verify_report.errors:
                    print(f"  - {err}", file=stream)
            return EXIT_OK if verify_report.valid else EXIT_FATAL

        if action == "restore":
            restored = restore_sfbundle(args.bundle, verify_checksums=True)
            epub_path_str: str | None = None
            epub_bytes_len = 0
            if args.reexport_epub is not None:
                epub_bytes = build_epub(
                    restored.book,
                    identifier=f"urn:uuid:sfbundle-{restored.metadata.title}",
                    language=restored.metadata.language,
                    author=restored.metadata.author,
                    modified=datetime.now(timezone.utc),
                    layout=args.layout,
                )
                check_epub(epub_bytes, restored.book, layout=args.layout)
                target = args.reexport_epub.resolve()
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(epub_bytes)
                epub_path_str = str(target)
                epub_bytes_len = len(epub_bytes)

            if args.json:
                payload = {
                    "status": "restored",
                    "schema_version": restored.schema_version,
                    "metadata": restored.metadata.to_dict(),
                    "page_count": len(restored.book.pages),
                    "chapter_count": len(restored.book.chapters),
                    "image_count": len(restored.book.images),
                    "has_colophon": restored.colophon is not None,
                    "reexported_epub": epub_path_str,
                    "reexported_epub_bytes": epub_bytes_len,
                }
                print(json.dumps(payload, ensure_ascii=False, indent=2), file=stream)
            else:
                msg = (
                    f"Restored '{restored.metadata.title}' "
                    f"({len(restored.book.pages)} page(s), {len(restored.book.chapters)} chapter(s))"
                )
                if epub_path_str is not None:
                    msg += (
                        f" -> re-exported verified EPUB 3: {epub_path_str} ({epub_bytes_len} bytes)"
                    )
                print(msg, file=stream)
            return EXIT_OK

        print(f"error: unknown archive action {action!r}", file=sys.stderr)
        return EXIT_FATAL
    except (OSError, ValueError, BundleIntegrityError, json.JSONDecodeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
