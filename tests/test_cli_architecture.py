"""Architectural and contract tests for the modularized ScribeForge CLI package (issue #281)."""

from __future__ import annotations

import argparse
import math
from datetime import timezone
from pathlib import Path

import pytest

from scribeforge import cli
from scribeforge.cli._common import (
    StoreLayout,
    _positive_seconds,
    default_store_dir,
)
from scribeforge.cli._review import _parse_modified

CLI_PACKAGE_DIR = Path(cli.__file__).resolve().parent

EXPECTED_CLI_MODULES = {
    "__init__.py",
    "_benchmark.py",
    "_benchmark_v2.py",
    "_common.py",
    "_export.py",
    "_format.py",
    "_parser.py",
    "_pipeline.py",
    "_project.py",
    "_review.py",
    "_runtime.py",
}

EXPECTED_SUBCOMMANDS = {
    "themes-list",
    "preflight-book",
    "layout-analyze",
    "scan-audit",
    "runtime-location-check",
    "process",
    "setup",
    "runtime-status",
    "runtime-check",
    "runtime-clean",
    "runtime-discover-models",
    "runtime-advisor",
    "runtime-mirrors",
    "vlm-check",
    "status",
    "diagnose-book",
    "layout-preview",
    "job-history",
    "report",
    "events",
    "structure",
    "relink-source",
    "audit",
    "rehash-pages",
    "backup",
    "verify-backup",
    "restore",
    "repair",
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
    "review",
    "evidence-search",
    "ocr-evidence",
    "review-history",
    "mcp-server",
    "adjudication-audit",
    "resolve",
    "textless-preview",
    "confirm",
    "confirm-figure",
    "compare-processing-reports",
    "verify-export",
    "export-readiness",
    "export",
    "share",
    "proofread",
    "archive",
    "ignore-regions",
    "export-candidates",
    "benchmark",
    "alignment-eval",
    "benchmark-compare",
    "benchmark-trend",
    "benchmark-v2-dataset",
    "benchmark-v2-run",
    "benchmark-v2-compare",
}


def test_cli_package_is_decomposed_into_domain_modules() -> None:
    actual_modules = {p.name for p in CLI_PACKAGE_DIR.glob("*.py")}
    assert EXPECTED_CLI_MODULES.issubset(actual_modules)


def test_cli_modules_respect_size_boundaries() -> None:
    init_lines = len((CLI_PACKAGE_DIR / "__init__.py").read_text(encoding="utf-8").splitlines())
    assert init_lines <= 500, f"cli/__init__.py grew too large ({init_lines} lines)"

    for path in sorted(CLI_PACKAGE_DIR.glob("*.py")):
        line_count = len(path.read_text(encoding="utf-8").splitlines())
        assert line_count <= 1050, f"{path.name} exceeded modular size ceiling ({line_count} lines)"


def test_build_parser_registers_all_expected_subcommands() -> None:
    parser = cli.build_parser()
    subparser_actions = [
        action for action in parser._actions if isinstance(action, argparse._SubParsersAction)
    ]
    assert len(subparser_actions) == 1
    registered = set(subparser_actions[0].choices.keys())
    assert EXPECTED_SUBCOMMANDS == registered


def test_cli_public_reexports_remain_accessible() -> None:
    required_symbols = (
        "EXIT_OK",
        "EXIT_PARTIAL",
        "EXIT_FATAL",
        "EXIT_CANCELLED",
        "Engines",
        "StoreLayout",
        "build_parser",
        "default_store_dir",
        "default_engine_factory",
        "default_benchmark_engine_factory",
        "run",
        "main",
        "process_book",
        "repair_book",
        "progress",
        "assemble_verified_content",
        "open_page_source",
        "worker_source_root",
        "OpenAICompatibleVLMReviewer",
        "_ensure_project",
        "_start_cancel_control",
        "_worker_script",
    )
    for symbol in required_symbols:
        assert hasattr(cli, symbol), f"scribeforge.cli missing expected symbol {symbol!r}"


def test_store_layout_and_default_store_dir(tmp_path: Path) -> None:
    book = tmp_path / "sample_book.pdf"
    store_dir = default_store_dir(book)
    assert store_dir == tmp_path / "sample_book.scribeforge"

    layout = StoreLayout(store_dir)
    assert layout.db_path == store_dir / "project.sqlite3"
    assert layout.assets_dir == store_dir / "assets"
    assert layout.crops_dir == store_dir / "crops"


@pytest.mark.parametrize("raw", ["0", "-5", "nan", "inf", "-inf", "abc", ""])
def test_positive_seconds_rejects_invalid_values(raw: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        _positive_seconds(raw)


def test_positive_seconds_accepts_finite_positive_numbers() -> None:
    assert math.isclose(_positive_seconds("12.5"), 12.5)
    assert math.isclose(_positive_seconds("0.001"), 0.001)


def test_parse_modified_handles_utc_and_naive_timestamps() -> None:
    utc_dt = _parse_modified("2026-12-23T02:00:00Z")
    assert utc_dt.tzinfo == timezone.utc
    assert utc_dt.year == 2026 and utc_dt.month == 12 and utc_dt.day == 23

    naive_dt = _parse_modified("2026-12-23T02:00:00")
    assert naive_dt.tzinfo == timezone.utc

    with pytest.raises(ValueError, match="invalid ISO 8601 timestamp"):
        _parse_modified("not-a-timestamp")
