"""Concurrency scheduling under a GPU memory budget (issue #70).

Page-level parallelism is I/O-bound and scales with CPU cores, but on GPU
hosts every in-flight page keeps its OCR engines resident in VRAM. Running
``cpu_workers`` pages at once can therefore exhaust the card. These helpers
cap the page worker count by a memory budget: each in-flight page costs the
sum of its engines' declared VRAM (or a conservative default), and the worker
count is the largest number of pages that fits, never exceeding the CPU-based
count and never dropping below one.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass

#: Conservative per-page VRAM cost (MiB) used when no engine declares its own
#: footprint. Sized for a typical layout-detection model plus OCR backbone on
#: a single page; real engines should declare ``vram_mib`` instead.
DEFAULT_PAGE_VRAM_MIB = 6144


def engine_vram_mib(engine: object) -> int | None:
    """Return the engine's declared VRAM footprint in MiB, if it declares one."""
    value = getattr(engine, "vram_mib", None)
    if value is None:
        return None
    if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
        raise ValueError(f"engine vram_mib must be a positive int, got {value!r}")
    return value


def per_page_vram_mib(
    engines: tuple[object, ...], *, fallback_mib: int = DEFAULT_PAGE_VRAM_MIB
) -> int:
    """Estimate per-page VRAM without discarding known engine costs.

    The fallback is a whole-page estimate, not a per-unknown-engine allowance.
    It is not a hard upper bound on real model usage; operators must measure
    peak VRAM and leave headroom for other processes.
    """
    if fallback_mib < 1:
        raise ValueError(f"fallback_mib must be >= 1, got {fallback_mib}")
    declared = [engine_vram_mib(engine) for engine in engines]
    known = sum(cost for cost in declared if cost is not None)
    if any(cost is None for cost in declared):
        return max(fallback_mib, known)
    return known


def resolve_page_worker_count(
    cpu_workers: int,
    *,
    memory_budget_mib: int | None,
    per_page_vram_mib: int,
) -> int:
    """Largest page worker count that fits the budget, clamped to [1, cpu_workers].

    ``memory_budget_mib=None`` disables the cap (CPU-bound scheduling only).
    The result is always at least one: a page must be able to run even when the
    budget is smaller than a single page's cost, otherwise the book can never
    be processed at all.
    """
    if cpu_workers < 1:
        raise ValueError(f"cpu_workers must be >= 1, got {cpu_workers}")
    if per_page_vram_mib < 1:
        raise ValueError(f"per_page_vram_mib must be >= 1, got {per_page_vram_mib}")
    if memory_budget_mib is None:
        return cpu_workers
    if memory_budget_mib < 1:
        raise ValueError(f"memory_budget_mib must be >= 1 when set, got {memory_budget_mib}")
    affordable = memory_budget_mib // per_page_vram_mib
    return max(1, min(cpu_workers, affordable))


def format_worker_plan(
    cpu_workers: int,
    *,
    memory_budget_mib: int | None,
    per_page_vram_mib: int,
) -> str:
    """Human-readable summary of how the page worker count was resolved.

    Used by the CLI so a GPU-budget run explains its own concurrency cap.
    """
    workers = resolve_page_worker_count(
        cpu_workers,
        memory_budget_mib=memory_budget_mib,
        per_page_vram_mib=per_page_vram_mib,
    )
    if memory_budget_mib is None:
        return f"page workers: {workers} (CPU-based; no GPU memory budget set)"
    affordable = memory_budget_mib // per_page_vram_mib
    capped = workers < cpu_workers
    reason = (
        f"capped by GPU memory budget ({memory_budget_mib} MiB / "
        f"{per_page_vram_mib} MiB per page = {affordable} affordable)"
        if capped
        else "GPU memory budget not binding"
    )
    return f"page workers: {workers} of {cpu_workers} CPU-based; {reason}"


def resolve_cpu_workers(max_workers: int) -> int:
    """Normalize the requested worker count; 0 means "half the CPU cores"."""
    if max_workers < 0:
        raise ValueError(f"max_workers must be >= 0, got {max_workers}")
    if max_workers == 0:
        return max(1, (os.cpu_count() or 1) // 2)
    return max_workers


def estimate_remaining_seconds(
    observed_page_seconds: Sequence[float],
    *,
    remaining_pages: int,
    workers: int,
) -> float:
    """Estimate remaining wall seconds for ``remaining_pages`` at ``workers``.

    Uses the mean of observed per-page seconds; with no observations the
    estimate is 0.0 — an unknown is never invented as a number. ``workers``
    divides the total, so the serial case (workers=1) is the full mean time.
    """
    if workers < 1:
        raise ValueError(f"workers must be >= 1, got {workers}")
    if remaining_pages < 0:
        raise ValueError(f"remaining_pages must be >= 0, got {remaining_pages}")
    if not observed_page_seconds or remaining_pages == 0:
        return 0.0
    mean = sum(observed_page_seconds) / len(observed_page_seconds)
    return remaining_pages * mean / workers


@dataclass(frozen=True, slots=True)
class SchedulePlan:
    """Simulated batch schedule for a book under a fixed worker count."""

    waves: int
    pages_per_wave: tuple[int, ...]
    estimated_total_seconds: float
    throughput_pages_per_minute: float


def plan_book_schedule(
    observed_page_seconds: Sequence[float],
    *,
    total_pages: int,
    workers: int,
    per_page_seconds: float | None = None,
) -> SchedulePlan:
    """Simulate how ``total_pages`` finish in waves of ``workers`` pages.

    ``per_page_seconds`` overrides the observed mean when the caller knows the
    per-page cost (e.g. from engine VRAM sizing); otherwise the mean of
    ``observed_page_seconds`` is used. With no cost information the plan is
    empty rather than fabricated.
    """
    if workers < 1:
        raise ValueError(f"workers must be >= 1, got {workers}")
    if total_pages < 0:
        raise ValueError(f"total_pages must be >= 0, got {total_pages}")
    if per_page_seconds is not None and per_page_seconds <= 0:
        raise ValueError(f"per_page_seconds must be > 0, got {per_page_seconds}")
    if per_page_seconds is None:
        if not observed_page_seconds:
            return SchedulePlan(0, (), 0.0, 0.0)
        per_page_seconds = sum(observed_page_seconds) / len(observed_page_seconds)
    if total_pages == 0:
        return SchedulePlan(0, (), 0.0, 0.0)
    waves = -(-total_pages // workers)  # ceil division
    pages_per_wave = tuple(min(workers, total_pages - wave * workers) for wave in range(waves))
    total = waves * per_page_seconds
    throughput = (total_pages / (total / 60.0)) if total > 0 else 0.0
    return SchedulePlan(
        waves=waves,
        pages_per_wave=pages_per_wave,
        estimated_total_seconds=round(total, 6),
        throughput_pages_per_minute=round(throughput, 4),
    )


def render_schedule_markdown(plan: SchedulePlan, *, workers: int) -> str:
    """Render a SchedulePlan as a Markdown section for reports."""
    lines = [
        "## Simulated schedule",
        "",
        f"- pages per wave: up to {workers}",
        f"- waves: {plan.waves}",
        f"- estimated total: {plan.estimated_total_seconds:.1f} s",
        f"- throughput: {plan.throughput_pages_per_minute:.2f} pages/min",
        "",
    ]
    if plan.pages_per_wave:
        lines += ["| Wave | Pages |", "| ---: | ---: |"]
        for wave, count in enumerate(plan.pages_per_wave, start=1):
            lines.append(f"| {wave} | {count} |")
        lines.append("")
    return "\n".join(lines)


#: Conservative per-page host RAM cost (MiB) for dual-engine CPU OCR workers
#: (MinerU + PaddleOCR model weights plus OpenBLAS/OMP scratch buffers).
DEFAULT_CPU_PAGE_RAM_MIB = 4096

#: Physical RAM reserved for the OS, desktop UI, and SQLite writes (MiB).
MIN_OS_HEADROOM_MIB = 2048

#: BLAS/OpenMP thread-pool environment variables bounded per OCR subprocess.
BLAS_THREAD_ENV_VARS: tuple[str, ...] = (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
)

_MEMORY_ERROR_MARKERS: tuple[str, ...] = (
    "openblas error: memory allocation",
    "memory allocation still failed",
    "unable to allocate",
    "memoryerror",
    "std::bad_alloc",
    "cannot allocate memory",
    "out of memory",
    "not enough memory",
    "cuda out of memory",
)


def is_memory_allocation_error(message: str) -> bool:
    """Return True when a worker failure message indicates OOM or BLAS allocation failure."""
    if not message:
        return False
    lowered = message.casefold()
    return any(marker in lowered for marker in _MEMORY_ERROR_MARKERS)


def detect_available_ram_mib() -> int | None:
    """Return currently available physical RAM in MiB, or ``None`` if unavailable."""
    import sys

    if sys.platform == "win32":
        try:
            import ctypes

            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            windll = getattr(ctypes, "windll", None)
            if windll is not None and windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return max(256, int(stat.ullAvailPhys) // (1024 * 1024))
        except (OSError, AttributeError, ValueError):
            return None
        return None
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/meminfo", encoding="utf-8") as handle:
                for line in handle:
                    if line.startswith("MemAvailable:"):
                        parts = line.split()
                        if len(parts) >= 2:
                            return max(256, int(parts[1]) // 1024)
        except (OSError, ValueError):
            return None
    return None


def resolve_cpu_memory_budget_mib(
    available_ram_mib: int | None,
    *,
    headroom_mib: int = MIN_OS_HEADROOM_MIB,
) -> int | None:
    """Compute usable RAM budget for CPU OCR workers after reserving OS headroom."""
    if available_ram_mib is None:
        return None
    if available_ram_mib < 1:
        raise ValueError(f"available_ram_mib must be >= 1 when set, got {available_ram_mib}")
    return max(1024, available_ram_mib - max(0, headroom_mib))


def resolve_cpu_safe_workers(
    cpu_workers: int,
    *,
    available_ram_mib: int | None,
    os_name: str | None = None,
    per_page_ram_mib: int = DEFAULT_CPU_PAGE_RAM_MIB,
) -> int:
    """Cap CPU-mode OCR worker count by available physical RAM and OS stability limits.

    On Windows CPU hosts, each concurrent dual-engine worker holds its own
    Python runtime, model weights, and OpenBLAS buffers; keeping auto-selected
    workers capped at 2 prevents address-space fragmentation and OpenBLAS
    allocation failures (issue #326).
    """
    if cpu_workers < 1:
        raise ValueError(f"cpu_workers must be >= 1, got {cpu_workers}")
    if per_page_ram_mib < 1:
        raise ValueError(f"per_page_ram_mib must be >= 1, got {per_page_ram_mib}")
    resolved_os = (os_name or ("windows" if os.name == "nt" else "posix")).lower()
    budget = resolve_cpu_memory_budget_mib(available_ram_mib)
    workers = resolve_page_worker_count(
        cpu_workers,
        memory_budget_mib=budget,
        per_page_vram_mib=per_page_ram_mib,
    )
    if resolved_os == "windows":
        workers = min(workers, 2)
    return max(1, workers)


def resolve_blas_thread_limits(
    *,
    cpu_cores: int | None = None,
    workers: int = 1,
    available_ram_mib: int | None = None,
    os_name: str | None = None,
) -> dict[str, str]:
    """Derive safe BLAS/OpenMP thread-pool caps for OCR worker subprocesses."""
    cores = max(1, cpu_cores if cpu_cores is not None else (os.cpu_count() or 1))
    worker_count = max(1, workers)
    resolved_os = (os_name or ("windows" if os.name == "nt" else "posix")).lower()

    threads = max(1, cores // worker_count)
    if available_ram_mib is not None:
        if available_ram_mib < 6144:
            threads = 1
        elif available_ram_mib < 12288:
            threads = min(threads, 2)
    if resolved_os == "windows":
        threads = min(threads, 2)

    # OpenBLAS pre-allocates per-thread scratch buffers eagerly on Windows and
    # fails with "Memory allocation still failed after 10 retries" under load.
    openblas_threads = (
        1
        if (
            resolved_os == "windows"
            and (worker_count > 1 or (available_ram_mib is not None and available_ram_mib < 16384))
        )
        else threads
    )
    omp_str = str(threads)
    return {
        "OPENBLAS_NUM_THREADS": str(openblas_threads),
        "OMP_NUM_THREADS": omp_str,
        "MKL_NUM_THREADS": omp_str,
        "NUMEXPR_NUM_THREADS": omp_str,
        "VECLIB_MAXIMUM_THREADS": omp_str,
    }
