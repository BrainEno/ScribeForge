"""Export-related CLI command handlers extracted from the God module (F-001).

Keeps the public API stable: ``scribeforge.cli`` continues to re-export these
names, so existing tests and callers are unaffected.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from argparse import Namespace
from typing import TextIO

from scribeforge import report_comparison
from scribeforge.export_readiness import ReadinessOptions, read_export_readiness
from scribeforge.export_receipt import verify_export_artifact
from scribeforge.pipeline.assembly import UnresolvedContentError

from ._common import EXIT_FATAL, EXIT_OK, StoreLayout


def _compare_processing_reports(args: Namespace, out: TextIO) -> int:
    snapshots = []
    for label in ("baseline", "candidate"):
        try:
            snapshots.append(report_comparison.load_snapshot(getattr(args, label)))
        except (ValueError, OSError) as exc:
            print(f"error: {label} report: {exc}", file=sys.stderr)
            return EXIT_FATAL
    try:
        result = report_comparison.compare_snapshots(
            snapshots[0],
            snapshots[1],
            options=report_comparison.CompareOptions(
                args.filter,
                args.order,
                args.offset,
                args.limit,
                args.baseline_sha256,
                args.candidate_sha256,
                args.allow_unmatched,
            ),
        )
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(result, ensure_ascii=True, allow_nan=False), file=out)
    return EXIT_OK


def _verify_export(args: Namespace, out: TextIO) -> int:
    try:
        result = verify_export_artifact(args.file, expected_source=args.source_sha256)
    except (ValueError, OSError) as exc:
        print(f"error: could not verify export: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(json.dumps(result, ensure_ascii=True, allow_nan=False), file=out)
    return EXIT_OK


def _export_readiness(args: Namespace, out: TextIO) -> int:
    try:
        result = read_export_readiness(
            StoreLayout(args.store).db_path,
            ReadinessOptions(
                include_page_furniture=args.include_page_furniture,
                strict_acceptance=args.strict_acceptance,
                page=args.page,
                limit=args.limit,
            ),
        )
        payload = json.dumps(result, ensure_ascii=True, allow_nan=False)
    except (ValueError, sqlite3.Error, OSError) as exc:
        print(f"error: could not check export readiness: {exc}", file=sys.stderr)
        return EXIT_FATAL
    print(payload, file=out)
    return EXIT_OK


def _report_blocked_export(exc: UnresolvedContentError, out: TextIO) -> None:
    """Say exactly what is missing, and what command clears each kind."""

    print("error: cannot export unresolved content:", file=out)
    if exc.unresolved_pairs:
        print(f"  {len(exc.unresolved_pairs)} unresolved pair(s):", file=out)
        for item in exc.unresolved_pairs[:10]:
            detail = f"    page {item.page_index} pair {item.pair_index}"
            if item.blockers:
                detail += f": {'+'.join(item.blockers)}"
            if item.characters:
                detail += f" ({', '.join(item.characters)})"
            print(detail, file=out)
        if len(exc.unresolved_pairs) > 10:
            print(f"    ... and {len(exc.unresolved_pairs) - 10} more", file=out)
        print("    inspect with 'scribeforge review'", file=out)
        print("    decide with 'scribeforge resolve --page N --pair M --text ...'", file=out)
    if exc.unverified_pages:
        print(f"  {len(exc.unverified_pages)} unverified page(s):", file=out)
        print("    " + ", ".join(str(index) for index in exc.unverified_pages[:20]), file=out)
        print("    re-run the pipeline for these pages", file=out)
    if exc.unconfirmed_pages:
        # A textless page is exportable only once somebody says so on the record.
        print(
            f"  {len(exc.unconfirmed_pages)} page(s) with no text at all, "
            "not yet confirmed as textless:",
            file=out,
        )
        for index in exc.unconfirmed_pages[:20]:
            ink = exc.measured_ink.get(index)
            if ink is None:
                print(f"    page {index}: no ink measurement available", file=out)
            else:
                # The number tells the operator which of the two problems this is.
                hint = (
                    "nothing on the page"
                    if ink < 0.01
                    else "there is content here that was not read"
                )
                print(f"    page {index}: measured ink {ink:.2%} — {hint}", file=out)
        print(
            "    if the page really has no text: "
            "'scribeforge confirm --page N --kind blank --reason ...'",
            file=out,
        )
        print(
            "    if it is a plate or illustration with no caption to read: --kind non_text",
            file=out,
        )
        print("    otherwise those pages failed to read and must be re-run", file=out)
