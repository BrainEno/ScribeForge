"""CLI subcommand ``scribeforge ignore-regions`` for Visual Ignore Regions (#321)."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import TextIO

from scribeforge.adapters.image_masking import UnsafeMaskAreaError
from scribeforge.domain.ignore_regions import (
    DEFAULT_MARGIN_TOLERANCE,
    DEFAULT_MIN_LINE_COVERAGE,
    IgnoreRegion,
    IgnoreRegionCategory,
    MaskFillMode,
    MatchStrategy,
    NormalizedRect,
    PageScope,
    list_ignore_region_presets,
    make_deterministic_region_id,
)
from scribeforge.pipeline.ignore_regions_workbench import (
    add_or_update_region,
    apply_ignore_regions_to_bundle,
    apply_preset,
    load_regions,
    preview_ignore_regions_impact,
    remove_region,
    render_page_mask_preview,
    suggest_regions,
    sync_regions,
    toggle_region,
)

from ._common import EXIT_FATAL, EXIT_OK


def _add_target_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--store", type=Path, default=None, help="ScribeForge SQLite project store directory."
    )
    group.add_argument("--bundle", type=Path, default=None, help="Portable .sfbundle archive path.")
    parser.add_argument(
        "--project-id", type=int, default=None, help="Optional project ID inside --store."
    )


def register_ignore_regions_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register the ``ignore-regions`` subcommand and its actions."""
    ir = subparsers.add_parser(
        "ignore-regions",
        help="Manage Umi-OCR/MinerU-style visual ignore regions, presets, impact previews, and image masks.",
    )
    ir_sub = ir.add_subparsers(dest="ignore_action", required=True)

    # 1. presets
    presets_p = ir_sub.add_parser("presets", help="List built-in scan ignore-region presets.")
    presets_p.add_argument("--json", action="store_true", help="Emit JSON preset catalog.")
    presets_p.set_defaults(func=run_ignore_regions_command)

    # 2. list
    list_p = ir_sub.add_parser(
        "list", help="List persisted ignore regions for a project or bundle."
    )
    _add_target_args(list_p)
    list_p.add_argument(
        "--enabled-only", action="store_true", help="Only return currently enabled regions."
    )
    list_p.add_argument("--json", action="store_true", help="Emit JSON list.")
    list_p.set_defaults(func=run_ignore_regions_command)

    # 3. add
    add_p = ir_sub.add_parser("add", help="Add or update a normalized ignore region.")
    _add_target_args(add_p)
    add_p.add_argument("--name", required=True, help="Human-readable region name.")
    add_p.add_argument(
        "--rect",
        required=True,
        help="Normalized coordinates 'x0,y0,x1,y1' within [0.0, 1.0].",
    )
    add_p.add_argument(
        "--scope",
        default="all",
        help="Page scope: all, odd, even, first, last, or ranges like '1, 3-10' (1-based).",
    )
    add_p.add_argument(
        "--category",
        choices=[c.value for c in IgnoreRegionCategory],
        default=IgnoreRegionCategory.CUSTOM.value,
        help="Semantic category for UI coloring and audit trails.",
    )
    add_p.add_argument(
        "--strategy",
        choices=[m.value for m in MatchStrategy],
        default=MatchStrategy.LINE_COVERAGE.value,
        help="Geometric match strategy (default: line_coverage).",
    )
    add_p.add_argument(
        "--min-coverage",
        type=float,
        default=DEFAULT_MIN_LINE_COVERAGE,
        help="Minimum line area coverage ratio in (0, 1] (default: 0.50).",
    )
    add_p.add_argument(
        "--tolerance",
        type=float,
        default=DEFAULT_MARGIN_TOLERANCE,
        help="Symmetric edge tolerance in [0, 0.25] (default: 0.005).",
    )
    add_p.add_argument(
        "--fill-mode",
        choices=[f.value for f in MaskFillMode],
        default=MaskFillMode.PAPER_TONE.value,
        help="Pre-OCR image mask fill mode (default: paper_tone).",
    )
    add_p.add_argument("--region-id", default=None, help="Optional explicit region_id.")
    add_p.add_argument("--disabled", action="store_true", help="Create region initially disabled.")
    add_p.add_argument("--notes", default="", help="Optional operator note.")
    add_p.add_argument("--json", action="store_true", help="Emit JSON representation.")
    add_p.set_defaults(func=run_ignore_regions_command)

    # 4. remove
    rm_p = ir_sub.add_parser("remove", help="Remove an ignore region by region_id.")
    _add_target_args(rm_p)
    rm_p.add_argument("--region-id", required=True, help="Region ID to delete.")
    rm_p.add_argument("--json", action="store_true", help="Emit JSON confirmation.")
    rm_p.set_defaults(func=run_ignore_regions_command)

    # 5. toggle
    tog_p = ir_sub.add_parser("toggle", help="Enable or disable an ignore region.")
    _add_target_args(tog_p)
    tog_p.add_argument("--region-id", required=True, help="Region ID to toggle.")
    state_grp = tog_p.add_mutually_exclusive_group(required=True)
    state_grp.add_argument("--enable", action="store_true", help="Enable the region.")
    state_grp.add_argument("--disable", action="store_true", help="Disable the region.")
    tog_p.add_argument("--json", action="store_true", help="Emit JSON representation.")
    tog_p.set_defaults(func=run_ignore_regions_command)

    # 6. apply-preset
    ap_p = ir_sub.add_parser("apply-preset", help="Apply a built-in scan mask preset.")
    _add_target_args(ap_p)
    ap_p.add_argument("--preset", required=True, help="Preset ID from 'ignore-regions presets'.")
    ap_p.add_argument("--json", action="store_true", help="Emit JSON summary.")
    ap_p.set_defaults(func=run_ignore_regions_command)

    # 7. suggest
    sug_p = ir_sub.add_parser(
        "suggest",
        help="Automatically cluster recurring headers/footers across odd/even/all pages.",
    )
    _add_target_args(sug_p)
    sug_p.add_argument(
        "--auto-save",
        action="store_true",
        help="Persist discovered candidate regions immediately.",
    )
    sug_p.add_argument("--json", action="store_true", help="Emit JSON recommendations.")
    sug_p.set_defaults(func=run_ignore_regions_command)

    # 8. preview
    prev_p = ir_sub.add_parser(
        "preview",
        help="Dry-run active ignore regions against a project or bundle and report impact.",
    )
    _add_target_args(prev_p)
    prev_p.add_argument("--json", action="store_true", help="Emit JSON impact report.")
    prev_p.set_defaults(func=run_ignore_regions_command)

    # 9. apply-bundle
    ab_p = ir_sub.add_parser(
        "apply-bundle",
        help="Apply enabled ignore regions to a .sfbundle archive with auditable exclusion log.",
    )
    ab_p.add_argument("--bundle", type=Path, required=True, help="Source .sfbundle archive.")
    ab_p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Optional output .sfbundle path (default: update --bundle atomically in place).",
    )
    ab_p.add_argument(
        "--force-unsafe",
        action="store_true",
        help="Proceed even if high-severity excessive coverage warnings are raised.",
    )
    ab_p.add_argument("--json", action="store_true", help="Emit JSON result.")
    ab_p.set_defaults(func=run_ignore_regions_command)

    # 10. render-overlay
    ro_p = ir_sub.add_parser(
        "render-overlay",
        help="Render a paper-tone masked page PNG and/or color-coded visual overlay PNG.",
    )
    _add_target_args(ro_p)
    ro_p.add_argument("--image", type=Path, required=True, help="Input scanned page image.")
    ro_p.add_argument("--out", type=Path, required=True, help="Output masked PNG path.")
    ro_p.add_argument(
        "--overlay-out",
        type=Path,
        default=None,
        help="Optional visual hatched overlay PNG path for human/agent inspection.",
    )
    ro_p.add_argument(
        "--page-index",
        type=int,
        default=0,
        help="Zero-based physical page index for odd/even/range matching (default: 0).",
    )
    ro_p.add_argument(
        "--total-pages",
        type=int,
        default=None,
        help="Optional total page count (needed for 'last' scope).",
    )
    ro_p.add_argument("--json", action="store_true", help="Emit JSON mask report.")
    ro_p.set_defaults(func=run_ignore_regions_command)

    # 11. sync
    sync_p = ir_sub.add_parser(
        "sync",
        help="Atomically replace all persisted ignore regions from a JSON list file.",
    )
    _add_target_args(sync_p)
    sync_p.add_argument(
        "--regions-json",
        type=Path,
        required=True,
        help="Path to JSON file containing a list of serialized IgnoreRegion objects.",
    )
    sync_p.add_argument("--json", action="store_true", help="Emit JSON sync result.")
    sync_p.set_defaults(func=run_ignore_regions_command)


def run_ignore_regions_command(args: argparse.Namespace, out: TextIO | None = None) -> int:
    stream = out or sys.stdout
    action = getattr(args, "ignore_action", "")
    try:
        if action == "presets":
            presets = list_ignore_region_presets()
            if args.json:
                print(
                    json.dumps([p.to_dict() for p in presets], ensure_ascii=False, indent=2),
                    file=stream,
                )
            else:
                for p in presets:
                    print(
                        f"- {p.preset_id}: {p.title_zh} ({len(p.regions)} region(s))", file=stream
                    )
            return EXIT_OK

        if action == "list":
            regions = load_regions(
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
                enabled_only=bool(args.enabled_only),
            )
            if args.json:
                print(
                    json.dumps([r.to_dict() for r in regions], ensure_ascii=False, indent=2),
                    file=stream,
                )
            else:
                if not regions:
                    print("No ignore regions configured.", file=stream)
                for r in regions:
                    state = "ON" if r.enabled else "OFF"
                    print(
                        f"[{state}] {r.region_id} | {r.name} | {r.category.value} | "
                        f"scope={r.scope.kind.value} | rect={r.rect.as_tuple()}",
                        file=stream,
                    )
            return EXIT_OK

        if action == "add":
            rect = NormalizedRect.parse(args.rect)
            scope = PageScope.parse(args.scope)
            category = IgnoreRegionCategory(args.category)
            region_id = args.region_id or make_deterministic_region_id(
                args.name, rect, scope, category
            )
            region = IgnoreRegion(
                region_id=region_id,
                name=args.name,
                rect=rect,
                scope=scope,
                category=category,
                enabled=not bool(args.disabled),
                match_strategy=MatchStrategy(args.strategy),
                min_coverage=args.min_coverage,
                margin_tolerance=args.tolerance,
                fill_mode=MaskFillMode(args.fill_mode),
                notes=args.notes,
            )
            saved = add_or_update_region(
                region,
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
            )
            if args.json:
                print(json.dumps(saved.to_dict(), ensure_ascii=False, indent=2), file=stream)
            else:
                print(f"Saved ignore region {saved.region_id} ({saved.name})", file=stream)
            return EXIT_OK

        if action == "remove":
            removed = remove_region(
                args.region_id,
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
            )
            if not removed:
                print(f"error: ignore region not found: {args.region_id!r}", file=sys.stderr)
                return EXIT_FATAL
            if args.json:
                print(
                    json.dumps(
                        {"status": "removed", "region_id": args.region_id},
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=stream,
                )
            else:
                print(f"Removed ignore region {args.region_id}", file=stream)
            return EXIT_OK

        if action == "toggle":
            updated = toggle_region(
                args.region_id,
                enabled=bool(args.enable),
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
            )
            if args.json:
                print(json.dumps(updated.to_dict(), ensure_ascii=False, indent=2), file=stream)
            else:
                state = "enabled" if updated.enabled else "disabled"
                print(f"Ignore region {updated.region_id} is now {state}", file=stream)
            return EXIT_OK

        if action == "apply-preset":
            regions = apply_preset(
                args.preset,
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
            )
            if args.json:
                print(
                    json.dumps(
                        {
                            "status": "applied",
                            "preset": args.preset,
                            "total_regions": len(regions),
                            "regions": [r.to_dict() for r in regions],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=stream,
                )
            else:
                print(
                    f"Applied preset {args.preset!r}; project now has {len(regions)} region(s).",
                    file=stream,
                )
            return EXIT_OK

        if action == "suggest":
            candidates = suggest_regions(
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
                auto_save=bool(args.auto_save),
            )
            if args.json:
                print(
                    json.dumps(
                        {
                            "auto_saved": bool(args.auto_save),
                            "candidate_count": len(candidates),
                            "candidates": [c.to_dict() for c in candidates],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=stream,
                )
            else:
                if not candidates:
                    print("No recurring margin/header/footer ignore regions detected.", file=stream)
                for c in candidates:
                    print(
                        f"- {c.region.region_id} ({c.region.name}) "
                        f"confidence={c.confidence:.2f} pages={c.matched_pages}/{c.total_eligible_pages}",
                        file=stream,
                    )
            return EXIT_OK

        if action == "preview":
            result = preview_ignore_regions_impact(
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
            )
            if args.json:
                print(
                    json.dumps(result.to_report_dict(), ensure_ascii=False, indent=2),
                    file=stream,
                )
            else:
                print(
                    f"Ignore-region preview: {result.total_excluded_lines}/{result.total_original_lines} "
                    f"line(s) excluded across {result.total_pages} page(s); "
                    f"{len(result.warnings)} warning(s).",
                    file=stream,
                )
                for w in result.warnings:
                    print(f"  [WARN:{w.severity}] {w.message_en}", file=stream)
            return EXIT_OK

        if action == "apply-bundle":
            summary = apply_ignore_regions_to_bundle(
                args.bundle,
                output_bundle_path=args.out,
                allow_high_severity_warnings=bool(args.force_unsafe),
            )
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, indent=2), file=stream)
            else:
                print(
                    f"Applied ignore regions to {summary['output_bundle']} "
                    f"(excluded {summary['total_excluded_lines']} line(s), "
                    f"audit={summary['audit_path']})",
                    file=stream,
                )
            return EXIT_OK

        if action == "render-overlay":
            report = render_page_mask_preview(
                args.image,
                args.out,
                page_index=args.page_index,
                total_pages=args.total_pages,
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
                overlay_output_path=args.overlay_out,
            )
            if args.json:
                print(json.dumps(report, ensure_ascii=False, indent=2), file=stream)
            else:
                print(
                    f"Rendered masked page -> {report['output_path']} "
                    f"({report['mask_report']['applied_region_count']} region(s), "
                    f"{report['mask_report']['total_masked_area_ratio'] * 100:.1f}% area)",
                    file=stream,
                )
            return EXIT_OK

        if action == "sync":
            raw_payload = json.loads(args.regions_json.read_text(encoding="utf-8"))
            if isinstance(raw_payload, dict) and isinstance(raw_payload.get("regions"), list):
                raw_items = raw_payload["regions"]
            elif isinstance(raw_payload, list):
                raw_items = raw_payload
            else:
                raise TypeError(
                    "regions JSON must be a list of region objects or {'regions': [...]}"
                )
            parsed_regions = tuple(IgnoreRegion.from_dict(item) for item in raw_items)
            saved_regions = sync_regions(
                parsed_regions,
                store_dir=args.store,
                bundle_path=args.bundle,
                project_id=args.project_id,
            )
            if args.json:
                print(
                    json.dumps(
                        {
                            "status": "synced",
                            "count": len(saved_regions),
                            "regions": [r.to_dict() for r in saved_regions],
                        },
                        ensure_ascii=False,
                        indent=2,
                    ),
                    file=stream,
                )
            else:
                print(f"Synced {len(saved_regions)} ignore region(s).", file=stream)
            return EXIT_OK

        print(f"error: unknown ignore-regions action {action!r}", file=sys.stderr)
        return EXIT_FATAL
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        sqlite3.Error,
        UnsafeMaskAreaError,
        json.JSONDecodeError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_FATAL
