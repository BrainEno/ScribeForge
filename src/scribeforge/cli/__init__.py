"""Command-line interface package for ScribeForge.

The CLI is organized into domain-focused submodules:
- ``_common``: shared types, exit codes, store/project helpers, and engine factories
- ``_parser``: argparse subcommand definitions
- ``_pipeline``: processing, structure, repair, diagnosis, status, and reports
- ``_project``: source relinking, integrity audit, rehashing, and backup/restore
- ``_review``: human review queue, evidence search, resolution, and confirmations
- ``_export``: verified EPUB/DOCX export, readiness checks, and candidate previews
- ``_benchmark``: benchmark execution, comparison, trend gating, and oracle ceiling
- ``_runtime``: runtime setup, health checks, model discovery, and VLM checks
- ``_format``: human-readable and JSON progress/summary formatters
"""

from __future__ import annotations

import argparse
import json
import platform
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import TextIO, cast

from scribeforge.adapters.openai_compatible_vlm import OpenAICompatibleVLMReviewer
from scribeforge.adapters.runtime_workers import worker_source_root
from scribeforge.adapters.sources import open_page_source
from scribeforge.benchmark.manifest import load_manifest
from scribeforge.domain.cancellation import CancellationToken, cancellation_scope
from scribeforge.domain.ocr import OCREngine
from scribeforge.observability import configure_logging, get_logger
from scribeforge.pipeline.assembly import assemble_verified_content
from scribeforge.pipeline.orchestrator import process_book
from scribeforge.pipeline.rounds import progress, repair_book
from scribeforge.runtime.paths import default_runtime_root, runtime_root_for_store

from ._benchmark import (
    _alignment_eval,
    _benchmark,
    _benchmark_compare,
    _benchmark_trend,
)
from ._common import (
    _BENCHMARK_BACKENDS,
    EXIT_CANCELLED,
    EXIT_FATAL,
    EXIT_OK,
    EXIT_PARTIAL,
    BenchmarkEngineFactory,
    EngineFactory,
    Engines,
    StoreLayout,
    _configured_vlm_reviewer,
    _ensure_project,
    _start_cancel_control,
    _worker_script,
    default_benchmark_engine_factory,
    default_engine_factory,
    default_store_dir,
)
from ._export import (
    _export,
    _export_candidates,
    _export_readiness,
    _verify_export,
)
from ._format import _rounds_json
from ._parser import build_parser
from ._pipeline import (
    _compare_processing_reports,
    _confirm_figure,
    _diagnose_book,
    _events_report,
    _job_history,
    _layout_preview,
    _process,
    _processing_report,
    _repair,
    _status,
    _structure,
)
from ._project import (
    _audit_project,
    _backup_project,
    _rehash_pages,
    _relink_source,
    _restore_project_backup,
    _verify_project_backup,
)
from ._review import (
    _confirm,
    _evidence_search,
    _ocr_evidence,
    _resolve,
    _review,
    _review_history,
    _textless_preview,
)
from ._runtime import (
    _runtime_advisor,
    _runtime_check,
    _runtime_clean,
    _runtime_discover_models,
    _runtime_mirrors,
    _runtime_status,
    _setup,
    _vlm_check,
)

__all__ = [
    "EXIT_CANCELLED",
    "EXIT_FATAL",
    "EXIT_OK",
    "EXIT_PARTIAL",
    "_BENCHMARK_BACKENDS",
    "BenchmarkEngineFactory",
    "EngineFactory",
    "Engines",
    "OpenAICompatibleVLMReviewer",
    "StoreLayout",
    "_ensure_project",
    "_rounds_json",
    "_start_cancel_control",
    "_worker_script",
    "assemble_verified_content",
    "build_parser",
    "default_benchmark_engine_factory",
    "default_engine_factory",
    "default_store_dir",
    "main",
    "open_page_source",
    "process_book",
    "progress",
    "repair_book",
    "run",
    "worker_source_root",
]


def run(
    argv: Sequence[str],
    *,
    engine_factory: EngineFactory | None = None,
    benchmark_engine_factory: BenchmarkEngineFactory | None = None,
    stdout: TextIO | None = None,
) -> int:
    from scribeforge.utf8_stdio import configure_utf8_stdio

    configure_utf8_stdio()
    """Execute a CLI invocation; injectable for deterministic tests."""

    args = build_parser().parse_args(list(argv))
    out = sys.stdout if stdout is None else stdout
    from scribeforge.runtime.location import (
        LocationError,
        RuntimeLocation,
        location_report,
        model_location_scope,
    )

    check = args.command == "runtime-location-check"
    explicit = args.location_profile or args.model_location is not None
    location_commands = {
        "setup",
        "runtime-status",
        "runtime-check",
        "runtime-clean",
        "process",
        "repair",
        "benchmark",
    }
    if check or explicit or args.command in location_commands:
        root = getattr(args, "runtime_root", None)
        if root is None:
            store = getattr(args, "store", None)
            root = (
                runtime_root_for_store(store)
                if args.command in {"process", "repair"} and store is not None and not explicit
                else default_runtime_root()
            )
        try:
            if check:
                report = location_report(root, args.model_location, platform.system().lower())
                print(json.dumps(report, ensure_ascii=True), file=out)
                return EXIT_OK
            location = (
                RuntimeLocation.resolve(root, args.model_location)
                if explicit
                else RuntimeLocation.from_bound_root(root)
            )
            if location is not None:
                if args.command not in location_commands:
                    raise LocationError(
                        "unsupported_command", "This command does not use a runtime location."
                    )
                args.location_profile = True
                args.runtime_root = location.root
                with model_location_scope(location.models):
                    if args.command == "setup":
                        if not args.json:
                            raise LocationError(
                                "json_required", "Location-aware setup requires --json."
                            )
                        location.check_paths()
                        with location.configuration_lock():
                            if args.backend is None:
                                report = location_report(
                                    location.root, location.models, platform.system().lower()
                                )
                                disk = cast(dict[str, object], report["disk"])
                                if disk["sufficient"] is not True:
                                    raise LocationError("disk_space", str(disk["advice"]))
                            location.claim()
                            return _dispatch(args, out, engine_factory, benchmark_engine_factory)
                    if args.command == "runtime-clean":
                        location.check_binding()
                        if args.models and location.models is not None:
                            raise LocationError(
                                "external_models",
                                "External model directories are not managed by cleanup.",
                            )
                        with location.configuration_lock():
                            return _dispatch(args, out, engine_factory, benchmark_engine_factory)
                    location.check_paths()
                    return _dispatch(args, out, engine_factory, benchmark_engine_factory)
        except (OSError, LocationError) as exc:
            if check:
                failure = {
                    "schema_version": 1,
                    "ok": False,
                    "code": exc.code if isinstance(exc, LocationError) else "io_error",
                    "message": str(exc),
                }
                print(json.dumps(failure, ensure_ascii=True), file=out)
            else:
                print(f"error: runtime location: {exc}", file=sys.stderr)
            return EXIT_FATAL
    return _dispatch(args, out, engine_factory, benchmark_engine_factory)


def _dispatch(
    args: argparse.Namespace,
    out: TextIO,
    engine_factory: EngineFactory | None,
    benchmark_engine_factory: BenchmarkEngineFactory | None,
) -> int:
    configure_logging(args.log_level, args.log_file, log_format=args.log_format)
    cli_log = get_logger("cli")
    cli_log.info("command=%s log_level=%s", args.command, args.log_level)
    if args.command == "setup":
        setup_token = CancellationToken()
        if args.cancelable:
            _start_cancel_control(setup_token)
        with cancellation_scope(setup_token):
            return _setup(args, out)
    if args.command == "runtime-check":
        token = CancellationToken()
        if args.cancelable:
            _start_cancel_control(token)
        with cancellation_scope(token):
            return _runtime_check(args, out)
    if args.command == "runtime-status":
        return _runtime_status(args, out)
    if args.command == "runtime-clean":
        return _runtime_clean(args, out)
    if args.command == "runtime-discover-models":
        return _runtime_discover_models(args, out)
    if args.command == "runtime-advisor":
        return _runtime_advisor(args, out)
    if args.command == "runtime-mirrors":
        return _runtime_mirrors(args, out)
    if args.command == "vlm-check":
        return _vlm_check(args, out)
    if args.command == "status":
        return _status(args, out)
    if args.command == "diagnose-book":
        return _diagnose_book(args, out)
    if args.command == "layout-preview":
        return _layout_preview(args, out)
    if args.command == "confirm-figure":
        return _confirm_figure(args, out)
    if args.command == "job-history":
        return _job_history(args, out)
    if args.command == "report":
        return _processing_report(args, out)
    if args.command == "events":
        return _events_report(args, out)
    if args.command == "structure":
        return _structure(args, out)
    if args.command == "relink-source":
        return _relink_source(args, out)
    if args.command == "audit":
        return _audit_project(args, out)
    if args.command == "rehash-pages":
        return _rehash_pages(args, out)
    if args.command == "backup":
        return _backup_project(args, out)
    if args.command == "verify-backup":
        return _verify_project_backup(args, out)
    if args.command == "restore":
        return _restore_project_backup(args, out)
    if args.command == "review":
        return _review(args, out)
    if args.command == "evidence-search":
        return _evidence_search(args, out)
    if args.command == "ocr-evidence":
        return _ocr_evidence(args, out)
    if args.command == "review-history":
        return _review_history(args, out)
    if args.command == "resolve":
        return _resolve(args, out)
    if args.command == "textless-preview":
        return _textless_preview(args, out)
    if args.command == "confirm":
        return _confirm(args, out)
    if args.command == "compare-processing-reports":
        return _compare_processing_reports(args, out)
    if args.command == "verify-export":
        return _verify_export(args, out)
    if args.command == "export-readiness":
        return _export_readiness(args, out)
    if args.command == "export":
        return _export(args, out)
    if args.command == "export-candidates":
        return _export_candidates(args, out)
    if args.command == "benchmark":
        if getattr(args, "annotation_status", False):
            from scribeforge.benchmark.annotation import (
                annotation_status,
                annotation_status_json,
                render_annotation_status,
            )

            manifest = load_manifest(args.manifest)
            root = args.root if args.root is not None else args.manifest.parent
            status = annotation_status(root)
            if getattr(args, "quality_json", False):
                args.out.write_text(annotation_status_json(status), encoding="utf-8")
            else:
                args.out.write_text(render_annotation_status(status), encoding="utf-8")
            print(
                f"annotation status: {'COMPLETE' if status.annotation_complete else 'INCOMPLETE'} "
                f"({status.case_count} case(s), {len(status.empty_ground_truths)} empty ground truth(s)) "
                f"-> {args.out}",
                file=out,
            )
            return 2 if not status.annotation_complete else 0
        if getattr(args, "check_only", False):
            from scribeforge.benchmark.quality_gate import (
                QualityGateSettings,
                check_corpus_quality,
                quality_gate_json,
                render_quality_report,
            )

            manifest = load_manifest(args.manifest)
            settings = QualityGateSettings(check_images=True)
            root = args.root if args.root is not None else args.manifest.parent
            issues = check_corpus_quality(manifest, settings=settings, root=root)
            if getattr(args, "quality_json", False):
                args.out.write_text(quality_gate_json(manifest, issues), encoding="utf-8")
            else:
                args.out.write_text(render_quality_report(manifest, issues), encoding="utf-8")
            errors = sum(1 for issue in issues if issue.severity == "error")
            print(
                f"quality gate: {'FAIL' if errors else 'PASS'} "
                f"({len(issues)} issue(s), {errors} error(s)) -> {args.out}",
                file=out,
            )
            return 2 if errors else 0
        if benchmark_engine_factory is None:

            def build_default_benchmark_factory(
                root: Path, backends: Sequence[str]
            ) -> tuple[OCREngine, ...]:
                return default_benchmark_engine_factory(
                    root,
                    backends,
                    worker_timeout_seconds=args.worker_timeout,
                )

            benchmark_factory: BenchmarkEngineFactory = build_default_benchmark_factory
        else:
            benchmark_factory = benchmark_engine_factory
        return _benchmark(args, out, benchmark_factory)
    if args.command == "alignment-eval":
        return _alignment_eval(args, out)
    if args.command == "benchmark-compare":
        return _benchmark_compare(args, out)
    if args.command == "benchmark-trend":
        return _benchmark_trend(args, out)
    if args.command == "mcp-server":
        from scribeforge.mcp_server import ScribeForgeProofreadMCPServer, opencode_mcp_config

        if getattr(args, "print_opencode_config", False):
            print(
                json.dumps(opencode_mcp_config(args.store.resolve()), ensure_ascii=False, indent=2),
                file=out,
            )
            return 0
        server = ScribeForgeProofreadMCPServer(args.store, project_id=args.project_id)
        return server.serve_stdio(stdout=out)
    if args.command == "adjudication-audit":
        from scribeforge.mcp_server import ScribeForgeProofreadMCPServer

        server = ScribeForgeProofreadMCPServer(args.store, project_id=args.project_id)
        if args.action == "scorecard":
            res = server.call_tool("scribeforge_adjudication_scorecard", {})
        elif args.action == "spot-check":
            res = server.call_tool(
                "scribeforge_spot_check_sample",
                {"strategy": args.strategy, "sample_size": args.sample_size},
            )
        else:
            res = server.call_tool(
                "scribeforge_rollback_agent_batch",
                {
                    "batch_id": args.batch_id,
                    "rule_key": args.rule_key,
                    "reason": args.reason or "desktop user rollback",
                    "dry_run": bool(args.dry_run),
                },
            )
        print(res["content"][0]["text"], file=out)
        return 0 if not res.get("isError") else EXIT_FATAL
    if args.command in (
        "scan-audit",
        "layout-analyze",
        "preflight-book",
        "themes-list",
        "commercial-pipeline",
        "project-studio-snapshot",
        "apply-proofing-decision",
        "scan-restore-preview",
        "scan-calibrate",
        "book-continuity",
        "glossary-manage",
        "commercial-export",
        "commercial-dashboard",
        "batch-ops",
        "benchmark-v2-run",
        "benchmark-v2-compare",
        "benchmark-v2-dataset",
    ):
        handler = getattr(args, "func", None)
        if not callable(handler):
            print(f"error: subcommand {args.command!r} has no registered handler", file=sys.stderr)
            return EXIT_FATAL
        return int(handler(args))
    try:
        reviewer = _configured_vlm_reviewer(args)
    except ValueError as exc:
        print(f"error: VLM configuration: {exc}", file=sys.stderr)
        return EXIT_FATAL

    uses_default_engine_factory = engine_factory is None
    if engine_factory is None:

        def build_default_engine_factory(runtime_root: Path) -> Engines:
            return default_engine_factory(
                runtime_root,
                worker_timeout_seconds=args.worker_timeout,
            )

        factory: EngineFactory = build_default_engine_factory
    else:
        factory = engine_factory
    if reviewer is not None:
        original_factory = factory

        def configured_factory(runtime_root: Path) -> Engines:
            return replace(original_factory(runtime_root), reviewer=reviewer)

        factory = configured_factory

    token = CancellationToken()
    if args.command == "process" and args.cancelable:
        _start_cancel_control(token)
    with cancellation_scope(token):
        if args.command == "repair":
            return _repair(args, out, factory)
        return _process(
            args,
            out,
            factory,
            uses_default_engine_factory=uses_default_engine_factory,
        )


def main(argv: Sequence[str] | None = None) -> int:
    from scribeforge.utf8_stdio import configure_utf8_stdio

    configure_utf8_stdio()
    return run(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    raise SystemExit(main())
