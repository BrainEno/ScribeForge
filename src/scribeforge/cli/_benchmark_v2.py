"""CLI subcommands for ScribeForge Benchmark 2.0 (run, compare, dataset)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from scribeforge.benchmark.v2 import (
    DatasetValidationError,
    append_history_jsonl,
    build_baseline_manifest,
    compare_with_baseline_path,
    compute_dataset_sha256,
    init_sample_scaffold,
    load_dataset_manifest,
    load_report_or_baseline_json,
    render_comparison_markdown,
    render_report_markdown,
    run_level1_ci,
    run_level2_hardware,
    run_level3_quality,
    save_baseline_manifest,
    save_report_json,
    validate_dataset_files,
)
from scribeforge.cli._common import EXIT_FATAL, EXIT_OK

EXIT_INCOMPLETE = 4
EXIT_BASELINE_MISSING = 5


def _cmd_benchmark_v2_run(args: argparse.Namespace) -> int:
    try:
        if args.level == "level1_ci":
            if args.dataset is None:
                print("error: --dataset is required for level1_ci", file=sys.stderr)
                return EXIT_FATAL
            report = run_level1_ci(
                dataset_manifest=args.dataset,
                epubcheck_jar=args.epubcheck_jar,
                baseline_establishment=args.baseline_establishment,
            )
        elif args.level == "level2_hardware":
            if args.telemetry_dir is None:
                print("error: --telemetry-dir is required for level2_hardware", file=sys.stderr)
                return EXIT_FATAL
            report = run_level2_hardware(
                telemetry_dir=args.telemetry_dir,
                dataset_id=args.dataset_id,
                dataset_sha256=args.dataset_sha256,
                workers=args.workers,
                engine_profile=args.engine_profile,
                epub_path=args.epub,
                epubcheck_jar=args.epubcheck_jar,
                probe_live_resources=args.probe_live_resources,
            )
        else:
            if args.dataset is None:
                print("error: --dataset is required for level3_quality", file=sys.stderr)
                return EXIT_FATAL
            report = run_level3_quality(
                dataset_manifest=args.dataset,
                predictions_dir=args.predictions_dir,
                evaluation_mode=args.evaluation_mode,
                proofing_records_path=args.proofing_records,
                epub_path=args.epub,
                second_epub_path=args.second_epub,
                epubcheck_jar=args.epubcheck_jar,
                probe_live_resources=args.probe_live_resources,
            )
    except (FileNotFoundError, ValueError, DatasetValidationError) as exc:
        print(f"error: benchmark-v2-run failed: {exc}", file=sys.stderr)
        return EXIT_FATAL

    if args.out_json is not None:
        save_report_json(report, args.out_json)
    if args.out_baseline_manifest is not None:
        manifest = build_baseline_manifest(report, branch=args.baseline_branch)
        save_baseline_manifest(manifest, args.out_baseline_manifest)
    if args.history is not None:
        append_history_jsonl(report, args.history)

    rendered = report.to_json(indent=2) if args.json else render_report_markdown(report)
    if args.out_md is not None:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(render_report_markdown(report) + "\n", encoding="utf-8")
    else:
        print(rendered)

    if report.errors or report.report_status == "failed":
        for err in report.errors:
            print(f"error: {err}", file=sys.stderr)
        if not report.errors:
            print("error: benchmark report status is 'failed'", file=sys.stderr)
        return EXIT_FATAL
    if report.report_status == "incomplete":
        print(
            "error: benchmark report status is 'incomplete' (missing or empty predictions); "
            "failing closed",
            file=sys.stderr,
        )
        return EXIT_INCOMPLETE
    if report.report_status == "not_measured" and report.evaluation_mode != "oracle_self_check":
        print(
            "error: benchmark report status is 'not_measured' (no real measurements collected)",
            file=sys.stderr,
        )
        return EXIT_INCOMPLETE
    if (
        report.stability is not None
        and report.stability.passed_count < report.stability.total_count
    ):
        return 3
    return EXIT_OK


def _cmd_benchmark_v2_compare(args: argparse.Namespace) -> int:
    try:
        current = load_report_or_baseline_json(args.current)
    except (OSError, ValueError, TypeError) as exc:
        print(f"error: cannot load current benchmark v2 report: {exc}", file=sys.stderr)
        return EXIT_FATAL

    try:
        comp = compare_with_baseline_path(
            args.baseline,
            current,
            require_manifest=args.require_manifest,
            expected_branch=args.expected_branch,
            expected_commit_sha=args.expected_commit,
            expected_level=args.expected_level,
            expected_schema_version=args.expected_schema_version,
        )
    except (OSError, ValueError, TypeError) as exc:
        print(
            f"error: cannot load or verify baseline benchmark v2 artifact: {exc}", file=sys.stderr
        )
        return EXIT_FATAL

    rendered = (
        json.dumps(comp.to_dict(), ensure_ascii=False, indent=2)
        if args.json
        else render_comparison_markdown(comp)
    )
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)

    if not comp.baseline_established:
        if not args.allow_missing_baseline:
            print(
                "error: baseline not established (missing baseline file); failing closed",
                file=sys.stderr,
            )
            return EXIT_BASELINE_MISSING
        return EXIT_OK
    if args.fail_on_incomparable and not comp.comparable:
        return 2
    if args.fail_on_regression and comp.comparison_status in {
        "regressed",
        "quality_cost_tradeoff",
    }:
        return 3
    return EXIT_OK


def _cmd_benchmark_v2_dataset(args: argparse.Namespace) -> int:
    if args.validate is not None:
        try:
            manifest = load_dataset_manifest(args.validate)
        except (OSError, ValueError, DatasetValidationError) as exc:
            print(f"error: invalid dataset manifest: {exc}", file=sys.stderr)
            return EXIT_FATAL
        root = args.validate.parent
        problems = validate_dataset_files(manifest, root)
        payload = {
            "dataset_id": manifest.dataset_id,
            "version": manifest.version,
            "sample_count": len(manifest.samples),
            "dataset_sha256": compute_dataset_sha256(manifest, root),
            "valid": len(problems) == 0,
            "problems": problems,
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return EXIT_OK if not problems else EXIT_FATAL

    if args.init_sample is not None:
        if args.source is None or args.out_dir is None:
            print("error: --source and --out-dir are required with --init-sample", file=sys.stderr)
            return EXIT_FATAL
        try:
            entry = init_sample_scaffold(
                output_dir=args.out_dir,
                sample_id=args.init_sample,
                source_file=args.source,
                page_range=args.page_range,
                document_type=args.document_type,
                language=args.language,
                direction=args.direction,
                notes=args.notes,
            )
        except (OSError, ValueError, DatasetValidationError) as exc:
            print(f"error: cannot initialize sample scaffold: {exc}", file=sys.stderr)
            return EXIT_FATAL
        print(json.dumps(entry, ensure_ascii=False, indent=2))
        return EXIT_OK

    print("error: specify --validate MANIFEST or --init-sample ID", file=sys.stderr)
    return EXIT_FATAL


def register_benchmark_v2_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    """Register Benchmark 2.0 subcommands on the main CLI parser."""

    run_p = subparsers.add_parser(
        "benchmark-v2-run",
        help="Run a Benchmark 2.0 tier (level1_ci, level2_hardware, or level3_quality).",
    )
    run_p.add_argument(
        "--level",
        choices=("level1_ci", "level2_hardware", "level3_quality"),
        default="level1_ci",
    )
    run_p.add_argument("--dataset", type=Path, default=None, help="Dataset v2 manifest JSON.")
    run_p.add_argument(
        "--telemetry-dir",
        type=Path,
        default=None,
        help="Directory containing *.events.jsonl and optional metrics.csv (level2_hardware).",
    )
    run_p.add_argument("--dataset-id", default="local-hardware-book", help="Dataset identifier.")
    run_p.add_argument("--dataset-sha256", default="unknown", help="Dataset SHA-256.")
    run_p.add_argument("--workers", type=int, default=1)
    run_p.add_argument("--engine-profile", default="dual-persistent")
    run_p.add_argument("--predictions-dir", type=Path, default=None)
    run_p.add_argument(
        "--proofing-records",
        type=Path,
        default=None,
        help="Offline JSON or JSONL file containing real ProofingEvaluationInput records.",
    )
    run_p.add_argument(
        "--evaluation-mode",
        choices=("real_predictions", "oracle_self_check", "simulated_predictions"),
        default="real_predictions",
        help="Level 3 evaluation mode (defaults to real_predictions; refuses GT self-scoring).",
    )
    run_p.add_argument(
        "--probe-live-resources",
        action="store_true",
        help="Run live OS process & GPU VRAM release probes (only valid right after a live run).",
    )
    run_p.add_argument(
        "--baseline-establishment",
        action="store_true",
        help="Mark this run explicitly as initial baseline establishment rather than regression pass.",
    )
    run_p.add_argument("--epub", type=Path, default=None)
    run_p.add_argument("--second-epub", type=Path, default=None)
    run_p.add_argument("--epubcheck-jar", type=Path, default=None)
    run_p.add_argument("--out-json", type=Path, default=None)
    run_p.add_argument(
        "--out-baseline-manifest",
        type=Path,
        default=None,
        help="Write a versioned BenchmarkBaselineManifest JSON file for CI regression tracking.",
    )
    run_p.add_argument(
        "--baseline-branch",
        default="main",
        help="Git branch label stored in the exported baseline manifest.",
    )
    run_p.add_argument("--out-md", type=Path, default=None)
    run_p.add_argument("--history", type=Path, default=None)
    run_p.add_argument("--json", action="store_true")
    run_p.set_defaults(func=_cmd_benchmark_v2_run)

    cmp_p = subparsers.add_parser(
        "benchmark-v2-compare",
        help="Compare two Benchmark 2.0 JSON reports or baseline manifests with strict comparability checks.",
    )
    cmp_p.add_argument("baseline", type=Path)
    cmp_p.add_argument("current", type=Path)
    cmp_p.add_argument("--out", type=Path, default=None)
    cmp_p.add_argument("--json", action="store_true")
    cmp_p.add_argument("--fail-on-regression", action="store_true")
    cmp_p.add_argument("--fail-on-incomparable", action="store_true")
    cmp_p.add_argument(
        "--require-manifest",
        action="store_true",
        help="Require baseline to be a valid BenchmarkBaselineManifest JSON (reject raw reports).",
    )
    cmp_p.add_argument(
        "--expected-branch",
        default=None,
        help="Require baseline manifest branch to match (e.g. main).",
    )
    cmp_p.add_argument(
        "--expected-commit",
        default=None,
        help="Require baseline manifest and embedded report git_commit_sha to match.",
    )
    cmp_p.add_argument(
        "--expected-level",
        choices=("level1_ci", "level2_hardware", "level3_quality"),
        default=None,
        help="Require baseline manifest report level to match.",
    )
    cmp_p.add_argument(
        "--expected-schema-version",
        type=int,
        default=None,
        help="Require baseline manifest benchmark_schema_version to match.",
    )
    cmp_p.add_argument(
        "--allow-missing-baseline",
        action="store_true",
        help=(
            "Manual/local opt-in only: emit baseline_not_established and exit 0 instead of "
            "failing closed when baseline is missing (forbidden in PR CI gates)."
        ),
    )
    cmp_p.set_defaults(func=_cmd_benchmark_v2_compare)

    ds_p = subparsers.add_parser(
        "benchmark-v2-dataset",
        help="Validate a Benchmark 2.0 dataset manifest or scaffold a new human-verified sample.",
    )
    ds_p.add_argument("--validate", type=Path, default=None)
    ds_p.add_argument("--init-sample", default=None)
    ds_p.add_argument("--source", type=Path, default=None)
    ds_p.add_argument("--out-dir", type=Path, default=None)
    ds_p.add_argument("--page-range", default="1-1")
    ds_p.add_argument("--document-type", default="modern-novel")
    ds_p.add_argument("--language", default="zh")
    ds_p.add_argument("--direction", default="horizontal-lr")
    ds_p.add_argument("--notes", default="")
    ds_p.set_defaults(func=_cmd_benchmark_v2_dataset)
