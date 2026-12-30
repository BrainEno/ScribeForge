"""CLI subcommand ``scribeforge proofread`` for Sigil-style Dry-Run ReplaceAll,
book-wide character/scanno reports, and CJK typography pre-check (issues #320, #330).
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import TextIO

from scribeforge.pipeline.proofread_workbench import (
    apply_replace_on_bundle,
    load_rollback_history,
    normalize_headings_on_bundle,
    preview_replace_on_bundle_or_store,
    rollback_bundle_batch,
    scan_bundle_or_store,
)

from ._common import EXIT_FATAL, EXIT_OK


def register_proofread_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the ``proofread`` subcommand and its actions."""
    pr = subparsers.add_parser(
        "proofread",
        help="Run Sigil-style Dry-Run ReplaceAll, CJK typography pre-checks, and book character/scanno reports.",
    )
    pr_sub = pr.add_subparsers(dest="proofread_action", required=True)

    # 1. proofread scan
    scan = pr_sub.add_parser(
        "scan",
        help="Scan a project store or .sfbundle for character frequency, OCR scannos, and CJK typography issues.",
    )
    _add_source_args(scan)
    scan.add_argument(
        "--top-limit", type=int, default=50, help="Top characters to include (default: 50)."
    )
    scan.add_argument(
        "--rare-max-count",
        type=int,
        default=1,
        help="Maximum count threshold for rare characters (default: 1).",
    )
    scan.add_argument("--json", action="store_true", help="Emit structured JSON report.")
    scan.add_argument(
        "--out", type=Path, default=None, help="Write report to this file instead of stdout."
    )
    scan.set_defaults(func=run_proofread_command)

    # 2. proofread replace-preview
    preview = pr_sub.add_parser(
        "replace-preview",
        help="Preview a Dry-Run ReplaceAll operation with context snippets and per-match IDs.",
    )
    _add_source_args(preview)
    preview.add_argument("--pattern", required=True, help="Plain text or regex search pattern.")
    preview.add_argument(
        "--replacement",
        required=True,
        help="Replacement string (supports regex groups with --regex).",
    )
    preview.add_argument(
        "--regex", action="store_true", help="Treat --pattern as a regular expression."
    )
    preview.add_argument(
        "--ignore-case", action="store_true", help="Perform case-insensitive matching."
    )
    preview.add_argument(
        "--scope",
        action="append",
        default=[],
        help="Restrict to line role(s): all, body, heading, footnote, verse (repeatable).",
    )
    preview.add_argument(
        "--max-matches", type=int, default=5000, help="Maximum preview matches (default: 5000)."
    )
    preview.add_argument("--json", action="store_true", help="Emit JSON dry-run plan.")
    preview.add_argument("--out", type=Path, default=None, help="Write preview output to file.")
    preview.set_defaults(func=run_proofread_command)

    # 3. proofread replace-apply
    apply_p = pr_sub.add_parser(
        "replace-apply",
        help="Selectively apply approved ReplaceAll matches to a .sfbundle and record an atomic rollback batch.",
    )
    apply_p.add_argument("--bundle", type=Path, required=True, help="Target .sfbundle archive.")
    apply_p.add_argument("--pattern", required=True, help="Plain text or regex search pattern.")
    apply_p.add_argument("--replacement", required=True, help="Replacement string.")
    apply_p.add_argument(
        "--regex", action="store_true", help="Treat --pattern as a regular expression."
    )
    apply_p.add_argument(
        "--ignore-case", action="store_true", help="Perform case-insensitive matching."
    )
    apply_p.add_argument("--scope", action="append", default=[], help="Restrict to line role(s).")
    apply_p.add_argument(
        "--include-id",
        action="append",
        default=[],
        help="Explicit match_id(s) to apply (default: all matches except --exclude-id).",
    )
    apply_p.add_argument(
        "--exclude-id",
        action="append",
        default=[],
        help="Explicit match_id(s) to skip.",
    )
    apply_p.add_argument(
        "--expected-digest",
        default=None,
        help="Optional book text digest from replace-preview to guard against concurrent manual edits.",
    )
    apply_p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional destination .sfbundle path (default: update --bundle atomically in place).",
    )
    apply_p.add_argument("--json", action="store_true", help="Emit JSON batch summary.")
    apply_p.set_defaults(func=run_proofread_command)

    # 4. proofread replace-rollback
    rb = pr_sub.add_parser(
        "replace-rollback",
        help="Atomically revert a previously applied replacement batch on a .sfbundle.",
    )
    rb.add_argument("--bundle", type=Path, required=True, help="Target .sfbundle archive.")
    rb.add_argument("--batch-id", required=True, help="Batch ID returned by replace-apply.")
    rb.add_argument("--json", action="store_true", help="Emit JSON rollback confirmation.")
    rb.set_defaults(func=run_proofread_command)

    # 5. proofread normalize-headings
    nh = pr_sub.add_parser(
        "normalize-headings",
        help="Preview or apply Chinese chapter heading whitespace normalization on a .sfbundle.",
    )
    nh.add_argument("--bundle", type=Path, required=True, help="Target .sfbundle archive.")
    nh.add_argument(
        "--apply", action="store_true", help="Apply normalization and record rollback batch."
    )
    nh.add_argument(
        "--include-id", action="append", default=[], help="Specific heading match_id(s) to apply."
    )
    nh.add_argument(
        "--exclude-id", action="append", default=[], help="Specific heading match_id(s) to skip."
    )
    nh.add_argument("--out", type=Path, default=None, help="Optional output .sfbundle path.")
    nh.add_argument("--json", action="store_true", help="Emit JSON output.")
    nh.set_defaults(func=run_proofread_command)

    # 6. proofread history
    hist = pr_sub.add_parser(
        "history",
        help="List recorded atomic replacement/rollback batches for a .sfbundle.",
    )
    hist.add_argument("--bundle", type=Path, required=True, help="Target .sfbundle archive.")
    hist.add_argument("--json", action="store_true", help="Emit JSON rollback history.")
    hist.set_defaults(func=run_proofread_command)


def _add_source_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--bundle", type=Path, default=None, help="Path to a portable .sfbundle archive."
    )
    group.add_argument(
        "--store", type=Path, default=None, help="Path to a ScribeForge project store directory."
    )
    parser.add_argument(
        "--project-id", type=int, default=None, help="Optional project ID inside --store."
    )


def _emit_output(text: str, out_path: Path | None, stream: TextIO) -> None:
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    else:
        print(text, file=stream, end="" if text.endswith("\n") else "\n")


def run_proofread_command(args: argparse.Namespace, out: TextIO | None = None) -> int:
    stream = out or sys.stdout
    action = getattr(args, "proofread_action", "")
    try:
        if action == "scan":
            report = scan_bundle_or_store(
                bundle_path=args.bundle,
                store_dir=args.store,
                project_id=args.project_id,
                top_limit=args.top_limit,
                rare_max_count=args.rare_max_count,
            )
            rendered = (
                json.dumps(report.to_dict(), ensure_ascii=False, indent=2) + "\n"
                if args.json
                else report.render_markdown()
            )
            _emit_output(rendered, args.out, stream)
            return EXIT_OK

        if action == "replace-preview":
            plan = preview_replace_on_bundle_or_store(
                args.pattern,
                args.replacement,
                bundle_path=args.bundle,
                store_dir=args.store,
                project_id=args.project_id,
                is_regex=bool(args.regex),
                case_sensitive=not bool(args.ignore_case),
                scopes=args.scope or None,
                max_matches=args.max_matches,
            )
            if args.json:
                rendered = json.dumps(plan.to_dict(), ensure_ascii=False, indent=2) + "\n"
            else:
                lines = [
                    f"Dry-Run Plan: {plan.plan_id} ({plan.match_count} match(es) across {plan.affected_page_count} page(s))",
                ]
                for m in plan.matches[:30]:
                    lines.append(
                        f"  [{m.match_id}] p.{m.page_index + 1} ({m.role}): "
                        f"{m.context_before}[{m.matched_text} -> {m.replacement_text}]{m.context_after}"
                    )
                if plan.match_count > 30:
                    lines.append(
                        f"  ... ({plan.match_count - 30} more match(es); pass --json for full list)"
                    )
                rendered = "\n".join(lines) + "\n"
            _emit_output(rendered, args.out, stream)
            return EXIT_OK

        if action == "replace-apply":
            batch = apply_replace_on_bundle(
                args.bundle,
                args.pattern,
                args.replacement,
                is_regex=bool(args.regex),
                case_sensitive=not bool(args.ignore_case),
                scopes=args.scope or None,
                selected_match_ids=args.include_id or None,
                excluded_match_ids=args.exclude_id or None,
                expected_digest=args.expected_digest,
                output_bundle_path=args.out,
            )
            if args.json:
                payload = {
                    "status": "applied",
                    "batch_id": batch.rollback.batch_id,
                    "applied_count": batch.rollback.applied_count,
                    "skipped_count": len(batch.skipped_match_ids),
                    "before_digest": batch.rollback.before_digest,
                    "after_digest": batch.rollback.after_digest,
                }
                print(json.dumps(payload, ensure_ascii=False, indent=2), file=stream)
            else:
                print(
                    f"Applied {batch.rollback.applied_count} replacement(s) "
                    f"(skipped {len(batch.skipped_match_ids)}); rollback batch_id={batch.rollback.batch_id}",
                    file=stream,
                )
            return EXIT_OK

        if action == "replace-rollback":
            rec = rollback_bundle_batch(args.bundle, args.batch_id)
            if args.json:
                print(
                    json.dumps(
                        {
                            "status": "reverted",
                            "batch_id": rec.batch_id,
                            "restored_digest": rec.before_digest,
                            "reverted_lines": len(rec.deltas),
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=stream,
                )
            else:
                print(
                    f"Reverted batch {rec.batch_id} ({len(rec.deltas)} line(s) restored)",
                    file=stream,
                )
            return EXIT_OK

        if action == "normalize-headings":
            heading_plan, heading_batch = normalize_headings_on_bundle(
                args.bundle,
                apply_changes=bool(args.apply),
                selected_match_ids=args.include_id or None,
                excluded_match_ids=args.exclude_id or None,
                output_bundle_path=args.out,
            )
            if args.json:
                payload = {
                    "plan": heading_plan.to_dict(),
                    "applied": heading_batch is not None,
                    "batch_id": (
                        heading_batch.rollback.batch_id if heading_batch is not None else None
                    ),
                }
                print(json.dumps(payload, ensure_ascii=False, indent=2), file=stream)
            else:
                status = (
                    f"applied ({heading_batch.rollback.applied_count} heading(s), batch_id={heading_batch.rollback.batch_id})"
                    if heading_batch is not None
                    else f"preview ({heading_plan.match_count} heading(s) to normalize)"
                )
                print(f"Heading normalization {status}", file=stream)
                for m in heading_plan.matches[:20]:
                    print(
                        f"  [{m.match_id}] p.{m.page_index + 1}: {m.matched_text!r} -> {m.replacement_text!r}",
                        file=stream,
                    )
            return EXIT_OK

        if action == "history":
            entries = load_rollback_history(args.bundle)
            if args.json:
                payload = {
                    "bundle": str(args.bundle),
                    "count": len(entries),
                    "entries": [entry.to_dict() for entry in entries],
                }
                print(json.dumps(payload, ensure_ascii=False, indent=2), file=stream)
            else:
                if not entries:
                    print("No rollback batches recorded.", file=stream)
                else:
                    for entry in entries:
                        state = "reverted" if entry.reverted else "active"
                        rec = entry.record
                        print(
                            f"  [{rec.batch_id}] {state} | {entry.applied_at} | "
                            f"{rec.applied_count} replacement(s) ({rec.pattern!r} -> {rec.replacement!r})",
                            file=stream,
                        )
            return EXIT_OK

        print(f"error: unknown proofread action {action!r}", file=sys.stderr)
        return EXIT_FATAL
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
