"""Shared CLI types, exit codes, store helpers, and engine factories."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Thread

from scribeforge.adapters.runtime_workers import build_runtime_engine
from scribeforge.adapters.subprocess_ocr import (
    DEFAULT_VLM_TIMEOUT_SECONDS,
    DEFAULT_WORKER_TIMEOUT_SECONDS,
)
from scribeforge.domain.cancellation import CancellationToken
from scribeforge.domain.ocr import OCREngine
from scribeforge.domain.preprocess import (
    PreprocessOperation,
    PreprocessSettings,
    default_settings,
    old_book_settings,
    passthrough_settings,
)
from scribeforge.domain.vlm import VLMReviewer
from scribeforge.pipeline.rounds import RepairSettings
from scribeforge.runtime.manager import RuntimeManager
from scribeforge.runtime.models import RuntimeLayout
from scribeforge.storage.sqlite import SQLiteStore

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_FATAL = 2
EXIT_CANCELLED = 130
_CANCEL_CONTROL_SCHEMA_VERSION = 1

_PIPELINE_BACKENDS = ("mineru", "paddleocr")
_BENCHMARK_BACKENDS = {
    "mineru": "mineru_worker.py",
    "paddleocr": "paddle_worker.py",
    "paddleocr-vl": "paddle_vl_worker.py",
    "surya": "surya_worker.py",
}
import scribeforge.cli as _cli


def _positive_seconds(value: str) -> float:
    try:
        seconds = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number of seconds") from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise argparse.ArgumentTypeError("must be finite and greater than zero")
    return seconds


def _add_include_page_furniture_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--include-page-furniture",
        action="store_true",
        help="Include detected headers, footers and folios in review, repair, and verified export.",
    )


def _add_worker_timeout_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--worker-timeout",
        type=_positive_seconds,
        default=DEFAULT_WORKER_TIMEOUT_SECONDS,
        metavar="SECONDS",
        help=(
            "Maximum runtime for one OCR page worker (default: "
            f"{DEFAULT_WORKER_TIMEOUT_SECONDS:g} seconds)."
        ),
    )


def _start_cancel_control(token: CancellationToken) -> None:
    """Listen for versioned JSON control lines on stdin without blocking the CLI."""

    def listen() -> None:
        for line in sys.stdin:
            try:
                message = json.loads(line)
            except (TypeError, json.JSONDecodeError):
                continue
            if (
                isinstance(message, dict)
                and message.get("schema_version") == _CANCEL_CONTROL_SCHEMA_VERSION
                and message.get("type") == "cancel"
            ):
                token.cancel()
                return

    Thread(target=listen, name="scribeforge-cancel-control", daemon=True).start()


@dataclass(frozen=True, slots=True)
class Engines:
    """The OCR engines and optional adjudicator the pipeline runs with."""

    primary: OCREngine
    secondary: OCREngine
    reviewer: VLMReviewer | None = None


EngineFactory = Callable[[Path], Engines]
BenchmarkEngineFactory = Callable[[Path, Sequence[str]], tuple[OCREngine, ...]]


def _add_repair_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repair-rounds",
        type=int,
        default=0,
        help=(
            "Re-read disputed lines after the first pass, up to N rounds "
            "(0 disables repair; 2 is a good default)."
        ),
    )
    parser.add_argument(
        "--repair-max-pairs",
        type=int,
        default=40,
        help="Maximum disputed pairs to re-read per round (default: 40).",
    )


def _repair_settings(args: argparse.Namespace) -> RepairSettings | None:
    rounds = getattr(args, "repair_rounds", 0)
    if not rounds:
        return None
    return RepairSettings(
        max_rounds=rounds,
        max_pairs_per_round=getattr(args, "repair_max_pairs", 40),
    )


def _add_vlm_arguments(
    parser: argparse.ArgumentParser, *, include_vlm_switch: bool = False
) -> None:
    parser.add_argument(
        "--vlm-endpoint",
        help="OpenAI-compatible vision chat base URL (loopback only by default).",
    )
    parser.add_argument("--vlm-model", help="Vision model identifier served by the endpoint.")
    parser.add_argument(
        "--vlm-api-key-env",
        help="Optional environment variable containing the endpoint bearer token; never pass secrets as CLI values.",
    )
    parser.add_argument(
        "--vlm-timeout",
        type=float,
        default=DEFAULT_VLM_TIMEOUT_SECONDS,
        help=f"VLM request timeout in seconds (default: {DEFAULT_VLM_TIMEOUT_SECONDS:g}).",
    )
    parser.add_argument(
        "--allow-remote-vlm",
        action="store_true",
        help="Explicitly allow sending review-crop images to a non-loopback VLM endpoint.",
    )
    if include_vlm_switch:
        parser.add_argument(
            "--include-vlm",
            action="store_true",
            help="Also score variant D using the configured VLM endpoint (requires --include-pipeline).",
        )


def _configured_vlm_reviewer(
    args: argparse.Namespace, *, benchmark: bool = False
) -> VLMReviewer | None:
    endpoint = getattr(args, "vlm_endpoint", None)
    model = getattr(args, "vlm_model", None)
    api_key_env = getattr(args, "vlm_api_key_env", None)
    allow_remote = bool(getattr(args, "allow_remote_vlm", False))

    if benchmark:
        include_vlm = bool(getattr(args, "include_vlm", False))
        include_pipeline = bool(getattr(args, "include_pipeline", False))
        if include_vlm and not include_pipeline:
            raise ValueError("--include-vlm requires --include-pipeline")
        if not include_vlm:
            if endpoint or model or api_key_env is not None or allow_remote:
                raise ValueError(
                    "VLM endpoint options require --include-vlm for the benchmark command"
                )
            return None
        if not endpoint:
            raise ValueError("--vlm-endpoint is required with --include-vlm")
    elif not endpoint and not model:
        if api_key_env is not None or allow_remote:
            raise ValueError("--vlm-api-key-env/--allow-remote-vlm require --vlm-endpoint")
        return None

    if not endpoint:
        raise ValueError("--vlm-endpoint is required when --vlm-model is set")
    if not model:
        raise ValueError("--vlm-model is required when --vlm-endpoint is set")
    if not model.strip():
        raise ValueError("--vlm-model must not be empty")

    api_key = None
    if api_key_env is not None:
        if not api_key_env.strip():
            raise ValueError("--vlm-api-key-env must name an environment variable")
        if api_key_env not in os.environ:
            raise ValueError(f"VLM API key environment variable is not set: {api_key_env}")
        api_key = os.environ[api_key_env]
        if not api_key.strip():
            raise ValueError(f"VLM API key environment variable is empty: {api_key_env}")

    return _cli.OpenAICompatibleVLMReviewer(
        endpoint=endpoint,
        model=model,
        api_key=api_key,
        timeout_seconds=args.vlm_timeout,
        allow_remote=allow_remote,
    )


@dataclass(frozen=True, slots=True)
class StoreLayout:
    """On-disk layout of a single-book project store."""

    root: Path

    @property
    def db_path(self) -> Path:
        return self.root / "project.sqlite3"

    @property
    def assets_dir(self) -> Path:
        return self.root / "assets"

    @property
    def crops_dir(self) -> Path:
        return self.root / "crops"


def default_store_dir(book: Path) -> Path:
    return book.parent / f"{book.stem}.scribeforge"


def _preprocess_settings(args: argparse.Namespace) -> PreprocessSettings | None:
    """Translate the CLI preprocessing flags into a plan.

    Returns ``None`` when the operator disabled the stage, which keeps the raw
    scan path byte-for-byte identical to earlier versions.
    """

    if getattr(args, "no_preprocess", False):
        return None
    preset = getattr(args, "preprocess_preset", "default") or "default"
    if preset == "old-book":
        base = old_book_settings()
    elif preset == "passthrough":
        base = passthrough_settings()
    else:
        base = default_settings()
    operations = list(base.operations)
    if (
        getattr(args, "preprocess_binarize", False)
        and PreprocessOperation.BINARIZE not in operations
    ):
        operations.append(PreprocessOperation.BINARIZE)
    max_skew = getattr(args, "preprocess_max_skew", None)
    return PreprocessSettings(
        operations=tuple(operations),
        adapt_to_page=base.adapt_to_page,
        max_skew_degrees=(base.max_skew_degrees if max_skew is None else max_skew),
        contrast_cutoff=base.contrast_cutoff,
        denoise_size=base.denoise_size,
        border_threshold=base.border_threshold,
        min_short_edge=base.min_short_edge,
        sharpen_percent=base.sharpen_percent,
    )


def _open_store(root: Path) -> SQLiteStore | None:
    layout = StoreLayout(root)
    if not layout.db_path.exists():
        return None
    store = SQLiteStore(layout.db_path)
    store.initialize()
    return store


def _render_text(text: str | None) -> str:
    return "none" if text is None else f'"{text}"'


def _ensure_project(store: SQLiteStore, book: Path) -> int:
    source_path = book.resolve()
    source_sha256 = _file_sha256(source_path)
    existing = store.list_projects()
    if not existing:
        return store.create_project(book.stem, str(source_path), source_sha256)
    if len(existing) != 1:
        raise ValueError(
            "project store contains multiple projects, but processing requires a dedicated "
            "single-project store; select the correct project store or create a new one"
        )

    project = existing[0]
    recorded_path = Path(project.source_uri).resolve()
    path_matches = recorded_path == source_path
    hash_matches = project.source_sha256 == source_sha256
    if not path_matches or not hash_matches:
        mismatch: list[str] = []
        if not path_matches:
            mismatch.append("source path differs")
        if not hash_matches:
            mismatch.append("source SHA-256 differs")
        raise ValueError(
            "source mismatch for existing project store ("
            + " and ".join(mismatch)
            + f"). Recorded source: {project.source_uri}; requested source: {source_path}. "
            "Use the original source PDF or choose a new --store directory. "
            "Existing processing evidence was not modified."
        )
    return project.id


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def default_engine_factory(
    runtime_root: Path,
    *,
    worker_timeout_seconds: float = DEFAULT_WORKER_TIMEOUT_SECONDS,
) -> Engines:
    """Build OCR engines bound to application-managed backend runtimes.

    The backends must already be installed; a missing runtime fails fast with a
    ``BackendNotReadyError`` rather than silently degrading evidence. A VLM
    adjudicator is not wired yet, so the review stage is left for a later run.
    """

    layout = RuntimeLayout(root=runtime_root)
    manager = RuntimeManager(runtime_root)
    os_name = platform.system().lower()

    def status(backend: str) -> str:
        return manager.status(backend).state

    persistent_workers = os.environ.get("SCRIBEFORGE_DISABLE_PERSISTENT_WORKERS", "").strip() != "1"
    primary = build_runtime_engine(
        layout,
        "mineru",
        _worker_script("mineru_worker.py"),
        os_name,
        name="mineru",
        status=status,
        timeout_seconds=worker_timeout_seconds,
        vram_mib=2048,
        persistent=persistent_workers,
    )
    secondary = build_runtime_engine(
        layout,
        "paddleocr",
        _worker_script("paddle_worker.py"),
        os_name,
        name="paddleocr",
        status=status,
        timeout_seconds=worker_timeout_seconds,
        vram_mib=1536,
        persistent=persistent_workers,
    )
    return Engines(primary=primary, secondary=secondary, reviewer=None)


def default_benchmark_engine_factory(
    runtime_root: Path,
    backends: Sequence[str],
    *,
    worker_timeout_seconds: float = DEFAULT_WORKER_TIMEOUT_SECONDS,
) -> tuple[OCREngine, ...]:
    """Build only the requested benchmark backends from managed runtimes.

    Benchmarking MinerU alone must not require a PaddleOCR install, so this
    factory never constructs a backend that was not asked for.
    """

    unknown = [backend for backend in backends if backend not in _BENCHMARK_BACKENDS]
    if unknown:
        raise ValueError(f"unknown benchmark engine: {unknown[0]}")

    layout = RuntimeLayout(root=runtime_root)
    manager = RuntimeManager(runtime_root)
    os_name = platform.system().lower()

    def status(backend: str) -> str:
        return manager.status(backend).state

    return tuple(
        build_runtime_engine(
            layout,
            backend,
            _worker_script(_BENCHMARK_BACKENDS[backend]),
            os_name,
            name=backend,
            status=status,
            timeout_seconds=worker_timeout_seconds,
        )
        for backend in backends
    )


def _worker_script(name: str) -> Path:
    return _cli.worker_source_root() / "scribeforge" / "workers" / name
