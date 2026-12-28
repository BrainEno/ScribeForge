"""Argument parser construction for the ScribeForge CLI."""

from __future__ import annotations

import argparse
from pathlib import Path

from scribeforge import report_comparison
from scribeforge.domain.export_normalization import NormalizationPolicy
from scribeforge.domain.jobs import JobStage
from scribeforge.domain.publishing_themes import list_publishing_themes
from scribeforge.observability import (
    DEFAULT_LOG_FORMAT,
    DEFAULT_LOG_LEVEL,
    LOG_FORMATS,
    LOG_LEVELS,
)
from scribeforge.storage.evidence_search import ACTORS as SEARCH_ACTORS
from scribeforge.storage.evidence_search import SOURCES
from scribeforge.storage.ocr_evidence import SECTIONS
from scribeforge.storage.review_history import ACTORS

from ._common import (
    _add_include_page_furniture_argument,
    _add_repair_arguments,
    _add_vlm_arguments,
    _add_worker_timeout_argument,
    _positive_seconds,
)


def _register_runtime_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    location_check = subparsers.add_parser(
        "runtime-location-check", help="Check a candidate runtime location without installing."
    )
    location_check.add_argument("--runtime-root", type=Path)

    setup = subparsers.add_parser("setup", help="Configure private OCR runtimes and models.")
    setup.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Private runtime directory (default: the per-user ScribeForge runtime folder).",
    )
    setup.add_argument(
        "--json",
        action="store_true",
        help="Stream versioned JSON progress events for a native desktop client.",
    )
    setup.add_argument(
        "--backend",
        choices=("mineru", "paddleocr", "paddleocr-vl", "surya"),
        default=None,
        help=(
            "Repair only this OCR backend (requires --json); the optional "
            "technology-route backends paddleocr-vl and surya are accepted by name."
        ),
    )
    setup.add_argument(
        "--cancelable",
        action="store_true",
        help="Read versioned JSON cancellation messages on stdin during setup.",
    )
    setup.add_argument(
        "--step-timeout",
        type=_positive_seconds,
        default=None,
        metavar="SECONDS",
        help=(
            "Override the overall deadline for each setup step. By default, "
            "package installation, model downloads and health checks use "
            "separate runtime-plan deadlines."
        ),
    )

    runtime_status = subparsers.add_parser(
        "runtime-status",
        help="Inspect managed OCR runtimes, models and hardware without modifying them.",
    )
    runtime_status.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Private runtime directory (default: the per-user ScribeForge runtime folder).",
    )
    runtime_status.add_argument(
        "--json", action="store_true", help="Emit a stable JSON status report."
    )

    runtime_check = subparsers.add_parser(
        "runtime-check", help="Run an explicit synthetic OCR check without installing models."
    )
    runtime_check.add_argument("--runtime-root", type=Path, default=None)
    runtime_check.add_argument("--cancelable", action="store_true")

    runtime_clean = subparsers.add_parser(
        "runtime-clean",
        help=(
            "Free disk space by removing disposable runtime artifacts "
            "(staging/previous environments, optionally cache and models)."
        ),
    )
    runtime_clean.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Private runtime directory (default: the per-user ScribeForge runtime folder).",
    )
    runtime_clean.add_argument(
        "--cache",
        action="store_true",
        help="Also remove the download cache (models are kept).",
    )
    runtime_clean.add_argument(
        "--models",
        action="store_true",
        help="Also remove downloaded models (they will be re-downloaded on next setup).",
    )
    runtime_clean.add_argument(
        "--json", action="store_true", help="Emit a stable JSON cleanup report."
    )

    discover = subparsers.add_parser(
        "runtime-discover-models",
        help=(
            "Find OCR models that are already downloaded on this machine so a "
            "fresh install can reuse them instead of downloading again."
        ),
    )
    discover.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Runtime directory to inspect first (default: the per-user ScribeForge runtime).",
    )
    discover.add_argument(
        "--search-root",
        type=Path,
        action="append",
        default=[],
        help="Extra directory to scan (repeatable). Read-only, bounded depth.",
    )
    discover.add_argument(
        "--no-default-roots",
        action="store_true",
        help="Only scan --runtime-root and --search-root, not per-user application folders.",
    )
    discover.add_argument(
        "--max-depth",
        type=int,
        default=3,
        help="How many directory levels to descend below each search root (default: 3).",
    )
    discover.add_argument(
        "--json",
        action="store_true",
        help="Emit a stable schema-v1 JSON report (used by the desktop client).",
    )

    vlm_check = subparsers.add_parser(
        "vlm-check",
        help="Test a configured VLM endpoint with an explicit image without writing project data.",
    )
    vlm_check.add_argument(
        "--image",
        type=Path,
        required=True,
        help="Image/crop to send for one diagnostic transcription.",
    )
    vlm_check.add_argument(
        "--json", action="store_true", help="Emit a machine-readable diagnostic result."
    )
    _add_vlm_arguments(vlm_check)

    from scribeforge.cli._runtime import register_runtime_advisor_parsers

    register_runtime_advisor_parsers(subparsers)


def _register_pipeline_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    process = subparsers.add_parser(
        "process", help="Import a scanned book and run the pipeline over every page."
    )
    process.add_argument("book", type=Path, help="Scanned PDF or page image to process.")
    process.add_argument(
        "--store",
        type=Path,
        default=None,
        help="Project store directory (default: <book>.scribeforge beside the book).",
    )
    process.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Managed runtime root (default: the per-user ScribeForge runtime folder).",
    )
    process.add_argument(
        "--no-preprocess",
        action="store_true",
        help=(
            "Skip the preprocessing stage and send the raw scans to the OCR engines. "
            "Use this for clean born-digital renders where deskewing only adds work."
        ),
    )
    process.add_argument(
        "--preprocess-preset",
        choices=("default", "old-book", "passthrough"),
        default="default",
        help=(
            "Preprocessing preset: 'default' (deskew/deshadow/contrast), "
            "'old-book' (adds adaptive low-DPI upscaling and stroke sharpening for aged scans), "
            "or 'passthrough' (no transforms, lossless copy only)."
        ),
    )
    process.add_argument(
        "--preprocess-binarize",
        action="store_true",
        help=(
            "Threshold pages to black and white after denoising. Off by default: "
            "binarization discards the greyscale evidence reviewers rely on."
        ),
    )
    process.add_argument(
        "--preprocess-max-skew",
        type=float,
        default=None,
        help="Maximum deskew correction in degrees (default: 8).",
    )
    _add_worker_timeout_argument(process)
    process.add_argument(
        "--workers",
        type=int,
        default=0,
        help=(
            "Pages processed concurrently (default: 0 = half the CPU cores, "
            "1 = serial). Pages are independent and the OCR engines are "
            "subprocesses, so page-level parallelism scales with I/O."
        ),
    )
    process.add_argument(
        "--page-index",
        type=int,
        action="append",
        default=None,
        help=(
            "Process only this zero-based physical page index; repeat for multiple pages. "
            "Requires an existing fully imported project; succeeded stages remain unchanged."
        ),
    )
    process.add_argument(
        "--events-file",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Write structured JSONL pipeline events (book_started, page_started, "
            "page_finished, page_failed, book_finished/aborted) to this file."
        ),
    )
    process.add_argument(
        "--gpu-memory-mib",
        type=int,
        default=None,
        help=(
            "Total GPU memory budget in MiB for page-level parallelism "
            "(default: unlimited, sized by --workers only). Each in-flight page "
            "costs the sum of its engines' declared VRAM (or a conservative "
            "default); the worker count is capped so the pages fit the budget."
        ),
    )
    process.add_argument(
        "--cancelable",
        action="store_true",
        help="Read versioned JSON control messages on stdin for desktop cancellation.",
    )
    process.add_argument(
        "--reencode-format",
        type=str,
        default=None,
        choices=["jpeg", "png"],
        help=(
            "Re-encode every page raster before storing it (lossy for JPEG). "
            "Stores the re-encode parameters with the page asset so the audit "
            "always compares against what is on disk. Off by default: page "
            "rasters are kept byte-for-byte from the source render."
        ),
    )
    process.add_argument(
        "--reencode-quality",
        type=int,
        default=None,
        help="JPEG quality 1-100 when --reencode-format is jpeg (default: encoder default).",
    )
    _add_repair_arguments(process)
    _add_vlm_arguments(process)

    status = subparsers.add_parser(
        "status", help="Show the persisted processing jobs of a project store."
    )
    status.add_argument("--store", type=Path, required=True, help="Project store directory.")
    status.add_argument(
        "--json", action="store_true", help="Emit a stable JSON summary for desktop clients."
    )

    diagnosis = subparsers.add_parser(
        "diagnose-book", help="Compare source pages, project progress, and EPUB page markers."
    )
    diagnosis.add_argument("--store", type=Path, required=True)
    diagnosis.add_argument("--source", type=Path, required=True)
    diagnosis.add_argument("--epub", type=Path, required=True)

    layout_preview = subparsers.add_parser(
        "layout-preview", help="Create an unverified preview of an original-frame OCR region."
    )
    layout_preview.add_argument("--store", type=Path, required=True)
    layout_preview.add_argument("--project", type=int, required=True, help="Project ID.")
    layout_preview.add_argument(
        "--page", type=int, required=True, help="Zero-based physical page index."
    )
    layout_preview.add_argument(
        "--run", type=int, required=True, help="Latest verification OCR run ID."
    )
    layout_preview.add_argument(
        "--block", type=int, required=True, help="Zero-based OCR block index."
    )
    layout_preview.add_argument(
        "--out", type=Path, required=True, help="New PNG preview path; never overwritten."
    )

    layout_preview.add_argument(
        "--context-out",
        type=Path,
        help="Optional new PNG path for a reduced original-page overview.",
    )

    job_history = subparsers.add_parser(
        "job-history", help="Inspect recorded failed and interrupted attempts (read-only)."
    )
    job_history.add_argument("--store", type=Path, required=True)
    job_history.add_argument("--project-id", type=int, default=None)
    job_history.add_argument(
        "--page-index", type=int, default=None, help="Zero-based physical page index."
    )
    job_history.add_argument("--stage", choices=[stage.value for stage in JobStage], default=None)
    job_history.add_argument(
        "--before", type=int, default=None, help="Exclusive history ID cursor."
    )
    job_history.add_argument("--limit", type=int, default=25)

    processing_report = subparsers.add_parser(
        "report",
        help="Render processing timing, risk and review evidence from a project store.",
    )
    processing_report.add_argument(
        "--store", type=Path, required=True, help="Project store directory."
    )
    processing_report.add_argument(
        "--project",
        type=int,
        default=None,
        help="Project ID (required only when the store contains multiple projects).",
    )
    processing_report.add_argument(
        "--json", action="store_true", help="Emit stable schema-v1 JSON instead of Markdown."
    )
    processing_report.add_argument(
        "--events",
        type=Path,
        default=None,
        metavar="PATH",
        help="Optional JSONL event log from 'process --events-file'; its summary is appended.",
    )
    processing_report.add_argument(
        "--compare",
        type=Path,
        default=None,
        metavar="OLD_JSON",
        help=(
            "Compare the current report against a previously exported schema-v1 "
            "JSON report and render the field-level deltas instead."
        ),
    )
    processing_report.add_argument(
        "--top",
        type=int,
        default=10,
        metavar="N",
        help="How many slowest pages to list in the report (default: 10).",
    )

    events = subparsers.add_parser(
        "events",
        help="Analyze a JSONL pipeline event log (from 'process --events-file') into a bottleneck report.",
    )
    events.add_argument("file", type=Path, help="Event log JSONL file to analyze.")
    events.add_argument("--json", action="store_true", help="Emit stable JSON instead of Markdown.")
    events.add_argument(
        "--top",
        type=int,
        default=10,
        help="How many slowest pages to list (default: 10).",
    )
    events.add_argument(
        "--estimate-remaining",
        type=int,
        default=None,
        metavar="PAGES",
        help=(
            "Estimate remaining wall seconds for PAGES unprocessed pages, using "
            "the trace's observed mean page time and the run's worker count."
        ),
    )
    events.add_argument(
        "--plan",
        action="store_true",
        help="Also print a simulated wave schedule for the book's declared page count.",
    )

    structure = subparsers.add_parser(
        "structure",
        help="Derive page roles, printed page numbers and chapters from stored OCR evidence.",
    )
    structure.add_argument("--store", type=Path, required=True, help="Project store directory.")
    structure.add_argument(
        "--engine",
        default="primary",
        help="Engine whose stored run supplies the evidence (default: primary).",
    )
    structure.add_argument(
        "--json", action="store_true", help="Emit a machine-readable structure report."
    )

    repair = subparsers.add_parser(
        "repair",
        help="Re-read the disputed lines of an existing store and accept what agrees.",
    )
    repair.add_argument("--store", type=Path, required=True, help="Project store directory.")
    repair.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Managed runtime root (default: the per-user ScribeForge runtime folder).",
    )
    _add_repair_arguments(repair)
    _add_worker_timeout_argument(repair)
    _add_vlm_arguments(repair)
    _add_include_page_furniture_argument(repair)
    repair.add_argument("--json", action="store_true", help="Emit a JSON repair report.")

    comparison = subparsers.add_parser(
        "compare-processing-reports", help="Compare two saved processing report JSON files."
    )
    comparison.add_argument("--baseline", type=Path, required=True)
    comparison.add_argument("--candidate", type=Path, required=True)
    comparison.add_argument("--filter", choices=report_comparison.FILTERS, default="changed")
    comparison.add_argument("--order", choices=report_comparison.ORDERS, default="page")
    comparison.add_argument("--offset", type=int, default=0)
    comparison.add_argument("--limit", type=int, default=30)
    comparison.add_argument("--baseline-sha256")
    comparison.add_argument("--candidate-sha256")
    comparison.add_argument("--allow-unmatched", action="store_true")


def _register_project_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    relink = subparsers.add_parser(
        "relink-source",
        help="Update a project source path only when its SHA-256 matches.",
    )
    relink.add_argument("--store", type=Path, required=True, help="Project store directory.")
    relink.add_argument(
        "--source", type=Path, required=True, help="Moved source PDF or page image."
    )

    audit = subparsers.add_parser(
        "audit",
        help="Check project database integrity and referenced source assets without repairing them.",
    )
    audit.add_argument("--store", type=Path, required=True, help="Project store directory.")
    audit.add_argument("--json", action="store_true", help="Emit a stable JSON audit report.")

    rehash_pages = subparsers.add_parser(
        "rehash-pages",
        help="Record page asset digests for pages that were imported before schema v11.",
    )
    rehash_pages.add_argument("--store", type=Path, required=True, help="Project store directory.")
    rehash_pages.add_argument("--json", action="store_true", help="Emit a JSON rehash report.")

    backup = subparsers.add_parser(
        "backup",
        help="Create a verified, self-contained archive of a project store.",
    )
    backup.add_argument("--store", type=Path, required=True, help="Project store directory.")
    backup.add_argument("--out", type=Path, required=True, help="Destination ZIP archive.")
    backup.add_argument(
        "--overwrite", action="store_true", help="Replace an existing archive atomically."
    )
    backup.add_argument("--json", action="store_true", help="Emit a JSON backup report.")

    verify_backup = subparsers.add_parser(
        "verify-backup", help="Verify archive, SQLite, and recorded evidence in a temporary store."
    )
    verify_backup.add_argument("--backup", type=Path, required=True, help="Backup ZIP archive.")
    verify_backup.add_argument(
        "--json", action="store_true", help="Emit a JSON verification report."
    )

    restore = subparsers.add_parser(
        "restore", help="Restore a verified backup into a new project directory."
    )
    restore.add_argument("--backup", type=Path, required=True, help="Backup ZIP archive.")
    restore.add_argument("--to", type=Path, required=True, help="New destination directory.")
    restore.add_argument("--json", action="store_true", help="Emit a JSON restore report.")


def _register_review_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    review = subparsers.add_parser(
        "review", help="List the page pairs that still need a human decision."
    )
    review.add_argument("--store", type=Path, required=True, help="Project store directory.")
    _add_include_page_furniture_argument(review)
    review.add_argument(
        "--json", action="store_true", help="Emit schema-versioned review evidence as JSON."
    )

    search = subparsers.add_parser(
        "evidence-search", help="Search saved OCR or decisions literally."
    )
    search.add_argument("--store", type=Path, required=True)
    search.add_argument("--project-id", type=int, required=True)
    search.add_argument("--source", choices=SOURCES, required=True)
    search.add_argument("--term", required=True)
    search.add_argument("--page-start", type=int, help="First physical page index (zero-based).")
    search.add_argument("--page-end", type=int, help="Last physical page index (inclusive).")
    search.add_argument("--actor", choices=SEARCH_ACTORS)
    search.add_argument("--snapshot-id", type=int)
    search.add_argument("--before-id", type=int)
    search.add_argument(
        "--record-id", type=int, help="Read a longer excerpt for a matching record."
    )
    search.add_argument("--limit", type=int, default=20)

    evidence = subparsers.add_parser("ocr-evidence", help="Browse saved OCR evidence as JSON.")
    evidence.add_argument("--store", type=Path, required=True)
    evidence.add_argument("--project-id", type=int, required=True)
    evidence.add_argument("--section", choices=SECTIONS, required=True)
    evidence.add_argument("--page", type=int, help="Zero-based physical page index.")
    evidence.add_argument("--run", type=int, help="OCR run for lines, verification run for pairs.")
    evidence.add_argument("--after", type=int, default=-1)
    evidence.add_argument("--limit", type=int, default=25)

    history = subparsers.add_parser("review-history", help="Read the append-only decision history.")
    history.add_argument("--store", type=Path, required=True)
    history.add_argument("--project-id", type=int, required=True)
    history.add_argument("--page", type=int, help="Zero-based physical page index.")
    history.add_argument("--pair", type=int, help="Zero-based aligned-pair index; requires --page.")
    history.add_argument("--actor", choices=ACTORS)
    history.add_argument("--snapshot-id", type=int, help="Upper bound from the first response.")
    history.add_argument("--before-id", type=int, help="Exclusive cursor from the prior page.")
    history.add_argument("--decision-id", type=int, help="Load a single record with extended text.")
    history.add_argument("--limit", type=int, default=30)

    resolve = subparsers.add_parser("resolve", help="Record a human decision for one page pair.")
    resolve.add_argument("--store", type=Path, required=True, help="Project store directory.")
    resolve.add_argument(
        "--project-id", type=int, default=None, help="Project ID (defaults to the first project)."
    )
    resolve.add_argument("--page", type=int, required=True, help="Zero-based page index.")
    resolve.add_argument("--pair", type=int, required=True, help="Zero-based aligned-pair index.")
    resolve.add_argument(
        "--text", required=True, help="Literal text the reviewer accepted for the pair."
    )

    resolve.add_argument(
        "--review-token",
        help="Verification and VLM version from review JSON; refuses stale evidence.",
    )

    textless = subparsers.add_parser(
        "textless-preview", help="Get checked raster and confirmation history."
    )
    textless.add_argument("--store", type=Path, required=True)
    textless.add_argument("--project-id", type=int, required=True)
    textless.add_argument("--page", type=int, required=True)

    confirm = subparsers.add_parser(
        "confirm",
        help="Record that a page carries no text (a blank leaf or a plate).",
    )
    confirm.add_argument("--store", type=Path, required=True, help="Project store directory.")
    confirm.add_argument("--project-id", type=int, help="Required with an evidence token.")
    confirm.add_argument("--confirmation-token", help="Bind the decision to a textless preview.")
    confirm.add_argument(
        "--json", action="store_true", help="Return a structured confirmation receipt."
    )
    confirm.add_argument("--page", type=int, required=True, help="Zero-based page index.")
    confirm.add_argument(
        "--kind",
        choices=("blank", "non_text"),
        default="blank",
        help="blank = empty leaf; non_text = image/plate with no text to read.",
    )
    confirm.add_argument(
        "--reason",
        required=True,
        help="Why this page has no text; recorded in the audit trail.",
    )

    confirm_figure = subparsers.add_parser(
        "confirm-figure",
        help="Confirm one reviewed original-frame crop as an inline EPUB figure.",
    )
    confirm_figure.add_argument("--store", type=Path, required=True)
    confirm_figure.add_argument("--project-id", type=int, required=True)
    confirm_figure.add_argument("--page", type=int, required=True, help="Zero-based page index.")
    confirm_figure.add_argument(
        "--run", type=int, required=True, help="Latest verification OCR run."
    )
    confirm_figure.add_argument("--block", type=int, required=True, help="OCR block index.")
    confirm_figure.add_argument(
        "--crop",
        type=Path,
        required=True,
        help="PNG previously produced by layout-preview for this observation.",
    )
    confirm_figure.add_argument(
        "--confirmation-token",
        required=True,
        help="confirmation_token from the layout-preview JSON.",
    )
    confirm_figure.add_argument(
        "--anchor-pair",
        type=int,
        required=True,
        help="Aligned pair index before which the figure reads; pair count = end of page.",
    )
    confirm_figure.add_argument("--caption", default="", help="Optional explicit figure caption.")
    confirm_figure.add_argument(
        "--reason", required=True, help="Why this crop is the illustration."
    )
    confirm_figure.add_argument("--json", action="store_true", help="Structured receipt.")

    mcp_server = subparsers.add_parser(
        "mcp-server",
        help="Run the MCP (Model Context Protocol) stdio proofreading server for local AI agents.",
    )
    mcp_server.add_argument("--store", type=Path, required=True, help="Project store directory.")
    mcp_server.add_argument(
        "--project-id",
        type=int,
        default=None,
        help="Project ID (defaults to the first project in the store).",
    )
    mcp_server.add_argument(
        "--print-opencode-config",
        action="store_true",
        help="Print a ready-to-paste OpenCode opencode.json MCP snippet and exit.",
    )
    from scribeforge.cli._review import register_adjudication_audit_parser

    register_adjudication_audit_parser(subparsers)


def _register_export_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    verify_export = subparsers.add_parser(
        "verify-export", help="Check the bytes of an EPUB or DOCX against local export sidecars."
    )
    verify_export.add_argument("--file", type=Path, required=True)
    verify_export.add_argument(
        "--source-sha256", help="Compare to the expected source document digest."
    )

    readiness = subparsers.add_parser(
        "export-readiness", help="Assess trusted export content without writing any output files."
    )
    readiness.add_argument("--store", type=Path, required=True)
    _add_include_page_furniture_argument(readiness)
    readiness.add_argument("--strict-acceptance", action="store_true")
    readiness.add_argument(
        "--page", type=int, help="Limit issue preview to this physical page index."
    )
    readiness.add_argument(
        "--limit", type=int, default=120, help="Maximum number of returned issues."
    )

    export = subparsers.add_parser(
        "export",
        help="Write the verified text of a project to EPUB 3, HTML5, Markdown, MOBI, FB2, or DOCX.",
    )
    export.add_argument("--store", type=Path, required=True, help="Project store directory.")
    _add_include_page_furniture_argument(export)
    export.add_argument(
        "--out",
        type=Path,
        required=True,
        help="Destination .epub, .html, .md, .mobi, .fb2, or .docx file.",
    )
    export.add_argument(
        "--theme",
        choices=("default", *(theme.theme_id for theme in list_publishing_themes())),
        default="default",
        help=(
            "Typography theme for EPUB 3 and HTML5 exports (default: canonical book stylesheet)."
        ),
    )
    export.add_argument("--language", default="und", help="BCP 47 language tag (default: und).")
    export.add_argument(
        "--title", default=None, help="Override the book title (default: project title)."
    )
    export.add_argument("--author", default=None, help="Book author metadata.")
    export.add_argument(
        "--modified",
        default=None,
        help=(
            "ISO 8601 export timestamp for reproducible builds "
            "(default: now; naive values are treated as timezone.utc)."
        ),
    )
    export.add_argument(
        "--strict-acceptance",
        action="store_true",
        help=(
            "Refuse to export while any accepted pair still needs a spot check "
            "(low confidence, unrepresentable characters, or risk above the ceiling)."
        ),
    )
    export.add_argument(
        "--layout",
        choices=("auto", "chapter", "page"),
        default="auto",
        help=(
            "EPUB document layout: chapter documents with page-break markers "
            "(auto = when the book has a chapter tree), or one document per "
            "scanned page (page = facsimile). Applies to EPUB, MOBI, HTML5, Markdown, FB2, and DOCX."
        ),
    )
    export.add_argument(
        "--normalization",
        choices=tuple(policy.value for policy in NormalizationPolicy),
        default=NormalizationPolicy.PRESERVE.value,
        help=(
            "Export-only text derivation (default: preserve). canonical_variants "
            "uses the explicit variant table; simplified uses OpenCC t2s. Accepted "
            "OCR decisions are never modified; a JSON change report is always written."
        ),
    )
    export.add_argument("--json", action="store_true", help="Emit a JSON export report.")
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

    share = subparsers.add_parser(
        "share",
        help="Serve exported book file(s) over local Wi-Fi with QR code and OPDS 1.2 feed.",
    )
    share.add_argument(
        "--file",
        type=Path,
        action="append",
        required=True,
        help="Exported book file to share (repeatable).",
    )
    share.add_argument("--title", default=None, help="Display title for the shared book.")
    share.add_argument("--author", default="", help="Optional author metadata for OPDS feed.")
    share.add_argument("--language", default="zh-CN", help="BCP 47 language tag (default: zh-CN).")
    share.add_argument(
        "--host",
        default=None,
        help="Advertised LAN host/IP (default: auto-detected local LAN IP).",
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
        "--once",
        action="store_true",
        help="Print session info and exit immediately after verifying startup (useful for smoke tests).",
    )
    share.add_argument("--json", action="store_true", help="Emit machine-readable JSON handshake.")

    candidates = subparsers.add_parser(
        "export-candidates",
        help="Export unverified raw OCR candidates for side-by-side EPUB comparison.",
    )
    candidates.add_argument("--store", type=Path, required=True, help="Project store directory.")
    candidates.add_argument(
        "--out-dir", type=Path, required=True, help="Directory for candidate EPUBs and manifest."
    )
    candidates.add_argument(
        "--project-id",
        type=int,
        default=None,
        help="Project ID (required when store has multiple projects).",
    )
    candidates.add_argument(
        "--engine",
        action="append",
        default=[],
        metavar="NAME",
        help="OCR engine name, repeatable (default: mineru and paddleocr).",
    )
    candidates.add_argument("--language", default="und", help="BCP 47 language tag (default: und).")


def _register_benchmark_parsers(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    benchmark = subparsers.add_parser(
        "benchmark", help="Score OCR engines against a benchmark corpus manifest."
    )
    benchmark.add_argument(
        "--manifest", type=Path, required=True, help="Benchmark manifest JSON file."
    )
    benchmark.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Corpus root (default: the manifest directory).",
    )
    benchmark.add_argument("--out", type=Path, required=True, help="Destination Markdown report.")
    benchmark.add_argument(
        "--runtime-root",
        type=Path,
        default=None,
        help="Managed runtime root (default: <root>/runtime).",
    )
    _add_worker_timeout_argument(benchmark)
    benchmark.add_argument(
        "--engine",
        action="append",
        default=[],
        metavar="NAME",
        help="Backend to score, repeatable (default: mineru and paddleocr).",
    )
    benchmark.add_argument(
        "--include-pipeline",
        action="store_true",
        help="Also score variant C through alignment, risk assessment and conservative decisions.",
    )
    benchmark.add_argument(
        "--oracle-ceiling",
        action="store_true",
        help=(
            "Score the pipeline against replayed ground truth instead of engines: "
            "measures the pipeline's own text loss (a ceiling, not OCR accuracy)."
        ),
    )
    _add_vlm_arguments(benchmark, include_vlm_switch=True)
    benchmark.add_argument(
        "--check-only",
        action="store_true",
        help=(
            "Do not score any engine: only run the corpus quality gate (#62/#68) "
            "over the manifest and write its report to --out. Exits non-zero when "
            "the corpus has blocking issues."
        ),
    )
    benchmark.add_argument(
        "--quality-json",
        action="store_true",
        help="With --check-only, emit the gate result as JSON instead of Markdown.",
    )
    benchmark.add_argument(
        "--annotation-status",
        action="store_true",
        help=(
            "Do not score any engine: write a corpus annotation-status report "
            "(per-language/direction coverage, empty ground truths, gate verdict) "
            "to --out. Exits 2 while annotations are incomplete."
        ),
    )
    benchmark.add_argument(
        "--report-json",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Additionally write the scored run as schema-v1 JSON (with mandatory "
            "per-language strata and vertical reading-order rates) to PATH."
        ),
    )
    benchmark.add_argument(
        "--history",
        type=Path,
        default=None,
        metavar="PATH",
        help=(
            "Append this scored run as one schema-v1 JSON line to a JSONL history "
            "file for 'benchmark-trend' (#62/#68/#90)."
        ),
    )

    alignment_eval = subparsers.add_parser(
        "alignment-eval",
        help=(
            "Evaluate line alignment on hand-labelled layout fixtures and report "
            "match accuracy, reading-order errors and review-queue counts (#79)."
        ),
    )
    alignment_eval.add_argument(
        "--fixtures",
        type=Path,
        required=True,
        help="Hand-labelled alignment fixture JSON (see tests/fixtures/alignment_groundtruth.json).",
    )
    alignment_eval.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Destination Markdown report (default: print to stdout).",
    )
    alignment_eval.add_argument(
        "--json",
        action="store_true",
        help="Print the evaluation as JSON instead of Markdown.",
    )

    benchmark_compare = subparsers.add_parser(
        "benchmark-compare",
        help=(
            "Compare two schema-v1 benchmark JSON reports (from 'benchmark "
            "--report-json') and render a regression report (#62/#68/#90)."
        ),
    )
    benchmark_compare.add_argument(
        "baseline", type=Path, help="Baseline benchmark report JSON file."
    )
    benchmark_compare.add_argument("current", type=Path, help="Current benchmark report JSON file.")
    benchmark_compare.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Destination file (default: stdout). Markdown unless --json is given.",
    )
    benchmark_compare.add_argument(
        "--json",
        action="store_true",
        help="Emit the comparison as schema-v1 JSON instead of Markdown.",
    )
    benchmark_compare.add_argument(
        "--fail-on-regression",
        action="store_true",
        help="Exit 3 when a gated metric (CER/WER/reading-order rate) regresses beyond its threshold.",
    )
    benchmark_compare.add_argument(
        "--cer-pp",
        type=float,
        default=0.5,
        help="Allowed CER regression in percentage points (default: 0.5).",
    )
    benchmark_compare.add_argument(
        "--wer-pp",
        type=float,
        default=1.0,
        help="Allowed WER regression in percentage points (default: 1.0).",
    )
    benchmark_compare.add_argument(
        "--ro-pp",
        type=float,
        default=1.0,
        help="Allowed reading-order error-rate regression in percentage points (default: 1.0).",
    )

    benchmark_trend = subparsers.add_parser(
        "benchmark-trend",
        help=(
            "Render per-engine metric trends over a 'benchmark --history' JSONL "
            "file, with an optional degradation gate (#62/#68/#90)."
        ),
    )
    benchmark_trend.add_argument(
        "history", type=Path, help="JSONL history file written by 'benchmark --history'."
    )
    benchmark_trend.add_argument(
        "--engine",
        action="append",
        default=[],
        metavar="NAME",
        help="Engine to analyze, repeatable (default: every engine in the history).",
    )
    benchmark_trend.add_argument(
        "--metric",
        action="append",
        default=[],
        metavar="NAME",
        help=(
            "Metric to analyze, repeatable (default: mean_cer, mean_wer, reading_order_error_rate)."
        ),
    )
    benchmark_trend.add_argument(
        "--scope",
        default="aggregate",
        help=(
            "Series scope: aggregate, language:<code>, direction:<dir>, "
            "case:<id> or vertical_reading_order (default: aggregate)."
        ),
    )
    benchmark_trend.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Destination file (default: stdout). Markdown unless --json is given.",
    )
    benchmark_trend.add_argument(
        "--json",
        action="store_true",
        help="Emit the trend as schema-v1 JSON instead of Markdown.",
    )
    benchmark_trend.add_argument(
        "--fail-on-trend",
        action="store_true",
        help="Exit 3 when a metric's last --window deltas are all adverse beyond --max-adverse-pp.",
    )
    benchmark_trend.add_argument(
        "--window",
        type=int,
        default=3,
        help="Consecutive adverse deltas required for a degrading verdict (default: 3).",
    )
    benchmark_trend.add_argument(
        "--max-adverse-pp",
        type=float,
        default=1.0,
        help="Allowed adverse change over the window in percentage points (default: 1.0).",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scribeforge",
        description="Evidence-grade transcription of scanned books.",
    )
    parser.add_argument(
        "--log-level",
        choices=sorted(LOG_LEVELS),
        default=DEFAULT_LOG_LEVEL,
        help=f"Logging verbosity (default: {DEFAULT_LOG_LEVEL}).",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="Also write logs to this rotating file; home-directory paths are redacted.",
    )
    parser.add_argument(
        "--log-format",
        choices=sorted(LOG_FORMATS),
        default=DEFAULT_LOG_FORMAT,
        help=(
            "Log line format: 'text' (default) or 'json' (one JSON object per line "
            "with ts/level/logger/run/message; issue #69)."
        ),
    )
    parser.add_argument("--location-profile", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument(
        "--model-location", type=Path, help="Reuse an existing managed model layout."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    _register_runtime_parsers(subparsers)
    _register_pipeline_parsers(subparsers)
    _register_project_parsers(subparsers)
    _register_review_parsers(subparsers)
    _register_export_parsers(subparsers)
    _register_benchmark_parsers(subparsers)
    from scribeforge.cli._analysis import register_analysis_parsers
    from scribeforge.cli._benchmark_v2 import register_benchmark_v2_parsers

    register_analysis_parsers(subparsers)
    register_benchmark_v2_parsers(subparsers)
    return parser
