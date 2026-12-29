"""Regression tests for Windows CPU OpenBLAS memory guard and OOM serial retry (issue #326)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from scribeforge.adapters.subprocess_ocr import SubprocessOCREngine
from scribeforge.domain.ocr import BoundingBox, OCRLine, OCRToken, PageDirection, PageOCRResult
from scribeforge.domain.scheduling import (
    DEFAULT_CPU_PAGE_RAM_MIB,
    is_memory_allocation_error,
    resolve_blas_thread_limits,
    resolve_cpu_memory_budget_mib,
    resolve_cpu_safe_workers,
)
from scribeforge.pipeline.events import EventLog
from scribeforge.pipeline.orchestrator import process_book
from scribeforge.runtime.gpu_advisor import HardwareSnapshot, recommend_acceleration
from scribeforge.storage.sqlite import SQLiteStore


def test_is_memory_allocation_error_classification() -> None:
    assert is_memory_allocation_error(
        "OpenBLAS error: Memory allocation still failed after 10 retries"
    )
    assert is_memory_allocation_error("Unable to allocate 35.3 MiB for an array with shape (1,)")
    assert is_memory_allocation_error("MemoryError")
    assert is_memory_allocation_error("std::bad_alloc")
    assert is_memory_allocation_error("OSError: [Errno 12] Cannot allocate memory")
    assert is_memory_allocation_error("RuntimeError: out of memory")

    assert not is_memory_allocation_error("")
    assert not is_memory_allocation_error("timeout after 60 seconds")
    assert not is_memory_allocation_error("ValueError: invalid JSON payload")


def test_resolve_cpu_memory_budget_and_safe_workers() -> None:
    assert resolve_cpu_memory_budget_mib(None) is None
    assert resolve_cpu_memory_budget_mib(2048) == 1024
    assert resolve_cpu_memory_budget_mib(16384) == 14336
    with pytest.raises(ValueError, match="available_ram_mib"):
        resolve_cpu_memory_budget_mib(0)

    # Windows 16-core / 24 GB machine (Issue #326 profile): capped at 2
    assert resolve_cpu_safe_workers(8, available_ram_mib=18000, os_name="windows") == 2
    # Windows low RAM: capped at 1
    assert resolve_cpu_safe_workers(8, available_ram_mib=5000, os_name="windows") == 1
    # POSIX scales by budget // 4096
    assert resolve_cpu_safe_workers(8, available_ram_mib=18432, os_name="linux") == 4
    # Unknown RAM on Windows still caps at 2
    assert resolve_cpu_safe_workers(8, available_ram_mib=None, os_name="windows") == 2


def test_resolve_blas_thread_limits() -> None:
    win_multi = resolve_blas_thread_limits(
        cpu_cores=16, workers=2, available_ram_mib=18000, os_name="windows"
    )
    assert win_multi["OPENBLAS_NUM_THREADS"] == "1"
    assert win_multi["OMP_NUM_THREADS"] == "2"

    low_ram = resolve_blas_thread_limits(
        cpu_cores=16, workers=1, available_ram_mib=4096, os_name="linux"
    )
    assert low_ram["OPENBLAS_NUM_THREADS"] == "1"
    assert low_ram["OMP_NUM_THREADS"] == "1"

    linux_ok = resolve_blas_thread_limits(
        cpu_cores=16, workers=2, available_ram_mib=32768, os_name="linux"
    )
    assert linux_ok["OPENBLAS_NUM_THREADS"] == "8"
    assert linux_ok["OMP_NUM_THREADS"] == "8"


def test_subprocess_ocr_engine_injects_and_overrides_blas_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENBLAS_NUM_THREADS", raising=False)
    monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    engine = SubprocessOCREngine("mineru", ["python", "-V"], environment=None)
    env = engine._build_process_env()
    assert "OPENBLAS_NUM_THREADS" in env
    assert "OMP_NUM_THREADS" in env

    # User-supplied env var is respected when no OOM override is active
    monkeypatch.setenv("OPENBLAS_NUM_THREADS", "3")
    env_custom = engine._build_process_env()
    assert env_custom["OPENBLAS_NUM_THREADS"] == "3"

    # Explicit OOM retry override tightens to "1"
    engine.set_thread_limit_override(1)
    env_override = engine._build_process_env()
    assert env_override["OPENBLAS_NUM_THREADS"] == "1"
    assert env_override["OMP_NUM_THREADS"] == "1"

    engine.set_thread_limit_override(None)
    with pytest.raises(ValueError, match="threads"):
        engine.set_thread_limit_override(0)


class _FlakyOOMEngine:
    """Fails page 1 once with an OpenBLAS allocation error, then succeeds on retry."""

    def __init__(self, name: str, *, fail_page: int | None = None) -> None:
        self.name = name
        self.version = "test-1.0"
        self.fail_page = fail_page
        self.failed_once = False
        self.close_calls = 0
        self.overrides: list[int | None] = []

    def close(self) -> None:
        self.close_calls += 1

    def set_thread_limit_override(self, threads: int | None) -> None:
        self.overrides.append(threads)

    def analyze_page(self, image_path: str, page_index: int) -> PageOCRResult:
        if self.fail_page == page_index and not self.failed_once:
            self.failed_once = True
            raise RuntimeError("OpenBLAS error: Memory allocation still failed after 10 retries")
        return PageOCRResult(
            engine=self.name,
            engine_version=self.version,
            page_index=page_index,
            direction=PageDirection.HORIZONTAL_LR,
            lines=(
                OCRLine(
                    text=f"page {page_index}",
                    box=BoundingBox(0.1, 0.1, 0.8, 0.2),
                    tokens=(
                        OCRToken(
                            text=f"page {page_index}",
                            confidence=0.99,
                            box=BoundingBox(0.1, 0.1, 0.8, 0.2),
                        ),
                    ),
                ),
            ),
        )


def test_orchestrator_retries_oom_pages_serially_with_single_blas_thread(
    tmp_path: Path,
) -> None:
    from PIL import Image

    db_path = tmp_path / "project.sqlite3"
    store = SQLiteStore(db_path)
    store.initialize()
    project_id = store.create_project("oom-retry-test", "book.pdf", "source-hash")
    for idx in range(3):
        img = tmp_path / f"p{idx}.png"
        Image.new("RGB", (100, 150), "white").save(img)
        store.add_page(project_id, idx, str(img), 100, 150)

    events_file = tmp_path / "events.jsonl"
    event_log = EventLog(events_file)
    primary = _FlakyOOMEngine("mineru", fail_page=1)
    secondary = _FlakyOOMEngine("paddleocr")
    try:
        outcome = process_book(
            store,
            project_id,
            primary_engine=primary,
            secondary_engine=secondary,
            crops_dir=tmp_path / "crops",
            max_workers=2,
            event_log=event_log,
        )
    finally:
        event_log.close()

    assert len(outcome.failed_pages) == 0
    assert [p.page_index for p in outcome.pages] == [0, 1, 2]
    assert primary.close_calls == 1
    assert secondary.close_calls == 1
    assert primary.overrides == [1, None]
    assert secondary.overrides == [1, None]
    events_text = events_file.read_text(encoding="utf-8")
    assert '"oom_serial_retry"' in events_text


def test_gpu_advisor_cpu_fallback_reports_memory_guard_fields() -> None:
    snapshot = HardwareSnapshot(
        os_name="windows",
        arch="x86_64",
        cpu_cores=16,
        ram_mb=24268,
        free_disk_mb=50000,
        gpus=(),
        available_ram_mb=6144,
    )
    rec = recommend_acceleration(snapshot)
    assert rec.backend_mode == "cpu"
    assert rec.estimated_worker_ram_mb == DEFAULT_CPU_PAGE_RAM_MIB
    assert rec.available_ram_mb == 6144
    assert rec.worker_concurrency == 1
    assert rec.blas_threads_per_worker == 1
    assert any("OpenBLAS OOM" in w for w in rec.warnings_zh)
    payload: dict[str, Any] = rec.to_dict()
    assert payload["estimated_worker_ram_mb"] == DEFAULT_CPU_PAGE_RAM_MIB
    assert payload["available_ram_mb"] == 6144
    assert payload["blas_threads_per_worker"] == 1
