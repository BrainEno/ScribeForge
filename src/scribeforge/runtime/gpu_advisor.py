"""Hardware capability detection and GPU/CPU OCR acceleration advisor.

First-time desktop users often struggle to decide whether to install CUDA,
Apple Silicon MPS, DirectML, or CPU-only builds, and how many worker processes
or pages-per-batch their machine can safely handle on 300–600 page books.
This module provides pure, testable advisory logic plus lightweight local
hardware probes.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from scribeforge.domain.scheduling import (
    DEFAULT_CPU_PAGE_RAM_MIB,
    detect_available_ram_mib,
    resolve_blas_thread_limits,
    resolve_cpu_safe_workers,
)
from scribeforge.utf8_stdio import utf8_subprocess_env

_CUDA_VERSION_RE = re.compile(r"CUDA Version:\s*([0-9]+(?:\.[0-9]+)?)", re.IGNORECASE)
_BLACKWELL_RE = re.compile(r"\bRTX\s*50[0-9]{2}\b|\bB[12]00\b|\bRTX\s*PRO\s*6000\b", re.IGNORECASE)


def _is_blackwell_gpu(name: str) -> bool:
    return bool(_BLACKWELL_RE.search(name))


def _resolve_existing_path(path_text: str) -> Path:
    """Walk up to the nearest existing ancestor so disk_usage works for new dirs."""
    cleaned = path_text.strip()
    if not cleaned:
        cleaned = os.path.expanduser("~")
    candidate = Path(cleaned).expanduser()
    try:
        candidate = candidate.resolve(strict=False)
    except OSError:
        pass
    current = candidate
    while True:
        try:
            if current.exists():
                return current
        except OSError:
            pass
        parent = current.parent
        if parent == current:
            return current
        current = parent


@dataclass(frozen=True, slots=True)
class GpuDeviceInfo:
    """One detected GPU or accelerator device."""

    name: str
    vendor: str  # "nvidia", "apple", "amd", "intel", "unknown"
    vram_mb: int | None = None
    driver_version: str | None = None
    cuda_version: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "vendor": self.vendor,
            "vram_mb": self.vram_mb,
            "driver_version": self.driver_version,
            "cuda_version": self.cuda_version,
        }


@dataclass(frozen=True, slots=True)
class HardwareSnapshot:
    """Host hardware snapshot used to derive OCR runtime recommendations."""

    os_name: str  # "windows", "macos", "linux"
    arch: str  # "x86_64", "arm64", etc.
    cpu_cores: int
    ram_mb: int
    free_disk_mb: int
    gpus: tuple[GpuDeviceInfo, ...] = ()
    available_ram_mb: int | None = None

    @property
    def is_apple_silicon(self) -> bool:
        return self.os_name == "macos" and self.arch.lower() in {"arm64", "aarch64"}

    @property
    def primary_nvidia_gpu(self) -> GpuDeviceInfo | None:
        nvidia = [g for g in self.gpus if g.vendor == "nvidia"]
        if not nvidia:
            return None
        return max(nvidia, key=lambda g: g.vram_mb or 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "os_name": self.os_name,
            "arch": self.arch,
            "cpu_cores": self.cpu_cores,
            "ram_mb": self.ram_mb,
            "free_disk_mb": self.free_disk_mb,
            "available_ram_mb": self.available_ram_mb,
            "gpus": [g.to_dict() for g in self.gpus],
        }


@dataclass(frozen=True, slots=True)
class AccelerationRecommendation:
    """Actionable OCR acceleration & resource plan for a given machine."""

    backend_mode: str  # "cuda", "mps", "directml", "cpu"
    tier: str  # "high", "balanced", "compact", "cpu_fallback"
    recommended_engines: tuple[str, ...]
    worker_concurrency: int
    batch_size: int
    min_free_disk_mb: int
    disk_ok: bool
    summary_zh: str
    summary_en: str
    warnings_zh: tuple[str, ...] = field(default_factory=tuple)
    warnings_en: tuple[str, ...] = field(default_factory=tuple)
    install_hints_zh: tuple[str, ...] = field(default_factory=tuple)
    install_hints_en: tuple[str, ...] = field(default_factory=tuple)
    estimated_worker_ram_mb: int = DEFAULT_CPU_PAGE_RAM_MIB
    available_ram_mb: int | None = None
    blas_threads_per_worker: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend_mode": self.backend_mode,
            "tier": self.tier,
            "recommended_engines": list(self.recommended_engines),
            "worker_concurrency": self.worker_concurrency,
            "batch_size": self.batch_size,
            "min_free_disk_mb": self.min_free_disk_mb,
            "disk_ok": self.disk_ok,
            "summary_zh": self.summary_zh,
            "summary_en": self.summary_en,
            "warnings_zh": list(self.warnings_zh),
            "warnings_en": list(self.warnings_en),
            "install_hints_zh": list(self.install_hints_zh),
            "install_hints_en": list(self.install_hints_en),
            "estimated_worker_ram_mb": self.estimated_worker_ram_mb,
            "available_ram_mb": self.available_ram_mb,
            "blas_threads_per_worker": self.blas_threads_per_worker,
        }


MIN_REQUIRED_DISK_MB = 6144  # 6 GB for venv + dual OCR model caches


def recommend_acceleration(snapshot: HardwareSnapshot) -> AccelerationRecommendation:
    """Compute a concrete, safe acceleration profile from a hardware snapshot."""

    warnings_zh: list[str] = []
    warnings_en: list[str] = []
    hints_zh: list[str] = []
    hints_en: list[str] = []

    disk_ok = snapshot.free_disk_mb >= MIN_REQUIRED_DISK_MB
    if not disk_ok:
        warnings_zh.append(
            f"当前可用磁盘空间约 {snapshot.free_disk_mb / 1024:.1f} GB，"
            f"建议至少预留 {MIN_REQUIRED_DISK_MB / 1024:.0f} GB 以存放双 OCR 模型与缓存。"
        )
        warnings_en.append(
            f"Only {snapshot.free_disk_mb / 1024:.1f} GB free disk space; "
            f"at least {MIN_REQUIRED_DISK_MB / 1024:.0f} GB is recommended for dual OCR models."
        )

    if snapshot.ram_mb < 8192:
        warnings_zh.append("系统内存低于 8 GB，处理 300 页以上扫描书时建议分章节批次运行。")
        warnings_en.append(
            "System RAM is below 8 GB; process 300+ page books in chapter-sized batches."
        )

    # 1. NVIDIA CUDA GPU
    nvidia = snapshot.primary_nvidia_gpu
    if nvidia is not None:
        vram = nvidia.vram_mb or 0
        if _is_blackwell_gpu(nvidia.name):
            hints_zh.append(
                "检测到 NVIDIA Blackwell（RTX 50 系）显卡，将自动优先选用 CUDA 12.9+ 常驻显存工作进程加速。"
            )
            hints_en.append(
                "NVIDIA Blackwell (RTX 50-series) GPU detected; using CUDA 12.9+ persistent warm workers."
            )
        if vram >= 12288:
            # Cap worker concurrency conservatively when host RAM is modest (<= 24 GB)
            # or low (< 12 GB) so dual-engine workers + page rendering do not trigger
            # Windows pagefile thrashing or OOM.
            if snapshot.ram_mb < 12288:
                ram_cap = 1
            elif snapshot.ram_mb <= 26624:
                ram_cap = 2
            else:
                ram_cap = 4
            concurrency = min(ram_cap, max(1, snapshot.cpu_cores // 4))
            hints_zh.append("已检测到高显存 NVIDIA 显卡，可直接启用 CUDA 双引擎常驻并行加速。")
            hints_en.append(
                "High-VRAM NVIDIA GPU detected; CUDA dual-engine persistent acceleration ready."
            )
            return AccelerationRecommendation(
                backend_mode="cuda",
                tier="high",
                recommended_engines=("paddleocr", "mineru"),
                worker_concurrency=concurrency,
                batch_size=8,
                min_free_disk_mb=MIN_REQUIRED_DISK_MB,
                disk_ok=disk_ok,
                summary_zh=f"CUDA 高性能模式（{nvidia.name} · {vram / 1024:.0f} GB 显存）",
                summary_en=f"CUDA High Performance ({nvidia.name}, {vram / 1024:.0f} GB VRAM)",
                warnings_zh=tuple(warnings_zh),
                warnings_en=tuple(warnings_en),
                install_hints_zh=tuple(hints_zh),
                install_hints_en=tuple(hints_en),
            )
        if vram >= 6144:
            hints_zh.append("中显存 NVIDIA 显卡：建议采用 CUDA 顺序双引擎，避免显存峰值溢出。")
            hints_en.append("Mid-VRAM NVIDIA GPU: sequential CUDA dual-engine avoids VRAM spikes.")
            return AccelerationRecommendation(
                backend_mode="cuda",
                tier="balanced",
                recommended_engines=("paddleocr", "mineru"),
                worker_concurrency=2,
                batch_size=4,
                min_free_disk_mb=MIN_REQUIRED_DISK_MB,
                disk_ok=disk_ok,
                summary_zh=f"CUDA 均衡模式（{nvidia.name} · {vram / 1024:.0f} GB 显存）",
                summary_en=f"CUDA Balanced ({nvidia.name}, {vram / 1024:.0f} GB VRAM)",
                warnings_zh=tuple(warnings_zh),
                warnings_en=tuple(warnings_en),
                install_hints_zh=tuple(hints_zh),
                install_hints_en=tuple(hints_en),
            )
        if vram > 0:
            warnings_zh.append(
                f"显卡显存仅 {vram / 1024:.1f} GB，MinerU 复杂版面模型可能触发 OOM，已自动降级为紧凑批处理。"
            )
            warnings_en.append(
                f"GPU VRAM is {vram / 1024:.1f} GB; using compact batching to avoid OOM."
            )
            return AccelerationRecommendation(
                backend_mode="cuda",
                tier="compact",
                recommended_engines=("paddleocr", "mineru"),
                worker_concurrency=1,
                batch_size=2,
                min_free_disk_mb=MIN_REQUIRED_DISK_MB,
                disk_ok=disk_ok,
                summary_zh=f"CUDA 轻量模式（{nvidia.name} · {vram / 1024:.1f} GB 显存）",
                summary_en=f"CUDA Compact ({nvidia.name}, {vram / 1024:.1f} GB VRAM)",
                warnings_zh=tuple(warnings_zh),
                warnings_en=tuple(warnings_en),
                install_hints_zh=tuple(hints_zh),
                install_hints_en=tuple(hints_en),
            )

    # 2. Apple Silicon MPS
    if snapshot.is_apple_silicon:
        if snapshot.ram_mb >= 24576:
            tier = "high"
            concurrency = 2
            batch_size = 6
        elif snapshot.ram_mb >= 16384:
            tier = "balanced"
            concurrency = 2
            batch_size = 4
        else:
            tier = "compact"
            concurrency = 1
            batch_size = 2
            warnings_zh.append("统一内存小于 16 GB，建议关闭后台大型应用以保持 MPS 稳定。")
            warnings_en.append("Unified memory under 16 GB; close heavy apps to keep MPS stable.")
        hints_zh.append("Apple Silicon 原生支持 PyTorch MPS 加速，无需单独安装 CUDA 驱动。")
        hints_en.append("Apple Silicon supports native PyTorch MPS without CUDA drivers.")
        return AccelerationRecommendation(
            backend_mode="mps",
            tier=tier,
            recommended_engines=("paddleocr", "mineru"),
            worker_concurrency=concurrency,
            batch_size=batch_size,
            min_free_disk_mb=MIN_REQUIRED_DISK_MB,
            disk_ok=disk_ok,
            summary_zh=f"Apple Silicon MPS 加速（{snapshot.ram_mb / 1024:.0f} GB 统一内存）",
            summary_en=f"Apple Silicon MPS ({snapshot.ram_mb / 1024:.0f} GB unified memory)",
            warnings_zh=tuple(warnings_zh),
            warnings_en=tuple(warnings_en),
            install_hints_zh=tuple(hints_zh),
            install_hints_en=tuple(hints_en),
        )

    # 3. Windows AMD/Intel GPU -> DirectML / CPU hybrid hint
    if snapshot.os_name == "windows" and any(g.vendor in {"amd", "intel"} for g in snapshot.gpus):
        gpu_name = next(g.name for g in snapshot.gpus if g.vendor in {"amd", "intel"})
        hints_zh.append(
            "检测到非 NVIDIA 独立/集成显卡：默认使用稳定 CPU 推理，可在高级设置中按需切换 DirectML。"
        )
        hints_en.append(
            "Non-NVIDIA Windows GPU detected; defaulting to reliable CPU with optional DirectML."
        )
        return AccelerationRecommendation(
            backend_mode="directml",
            tier="compact",
            recommended_engines=("paddleocr", "mineru"),
            worker_concurrency=max(1, min(2, snapshot.cpu_cores // 4)),
            batch_size=2,
            min_free_disk_mb=MIN_REQUIRED_DISK_MB,
            disk_ok=disk_ok,
            summary_zh=f"Windows 兼容加速（{gpu_name} / CPU 回退）",
            summary_en=f"Windows DirectML / CPU Fallback ({gpu_name})",
            warnings_zh=tuple(warnings_zh),
            warnings_en=tuple(warnings_en),
            install_hints_zh=tuple(hints_zh),
            install_hints_en=tuple(hints_en),
        )

    # 4. CPU-only fallback (memory- and OpenBLAS-thread-guarded, issue #326)
    avail_ram_mb = (
        snapshot.available_ram_mb if snapshot.available_ram_mb is not None else snapshot.ram_mb
    )
    base_concurrency = max(1, min(4, snapshot.cpu_cores // 2))
    concurrency = resolve_cpu_safe_workers(
        base_concurrency,
        available_ram_mib=avail_ram_mb,
        os_name=snapshot.os_name,
        per_page_ram_mib=DEFAULT_CPU_PAGE_RAM_MIB,
    )
    blas_limits = resolve_blas_thread_limits(
        cpu_cores=snapshot.cpu_cores,
        workers=concurrency,
        available_ram_mib=avail_ram_mb,
        os_name=snapshot.os_name,
    )
    openblas_threads = int(blas_limits["OPENBLAS_NUM_THREADS"])
    est_gb = DEFAULT_CPU_PAGE_RAM_MIB / 1024.0
    if avail_ram_mb < 8192:
        warnings_zh.append(
            f"当前可用内存约 {avail_ram_mb / 1024:.1f} GB，单 worker 预计占用 {est_gb:.1f} GB，"
            "建议保持单并发并关闭占用内存较高的程序以避免 OpenBLAS OOM。"
        )
        warnings_en.append(
            f"Available RAM is {avail_ram_mb / 1024:.1f} GB (est. {est_gb:.1f} GB/worker); "
            "keep concurrency at 1 to avoid OpenBLAS OOM."
        )
    hints_zh.append(
        f"未检测到独立加速显卡，将启用内存受限 CPU 模式：单 worker 预计占用约 {est_gb:.1f} GB RAM，"
        f"安全并发建议 {concurrency}（OPENBLAS_NUM_THREADS={openblas_threads}）。"
    )
    hints_en.append(
        f"No dedicated GPU detected; using memory-guarded CPU mode (est. {est_gb:.1f} GB/worker, "
        f"safe workers={concurrency}, OPENBLAS_NUM_THREADS={openblas_threads})."
    )
    return AccelerationRecommendation(
        backend_mode="cpu",
        tier="cpu_fallback",
        recommended_engines=("paddleocr", "mineru"),
        worker_concurrency=concurrency,
        batch_size=2,
        min_free_disk_mb=MIN_REQUIRED_DISK_MB,
        disk_ok=disk_ok,
        summary_zh=f"CPU 多核模式（{snapshot.cpu_cores} 核 · {snapshot.ram_mb / 1024:.0f} GB 内存）",
        summary_en=f"CPU Multi-Core ({snapshot.cpu_cores} cores, {snapshot.ram_mb / 1024:.0f} GB RAM)",
        warnings_zh=tuple(warnings_zh),
        warnings_en=tuple(warnings_en),
        install_hints_zh=tuple(hints_zh),
        install_hints_en=tuple(hints_en),
        estimated_worker_ram_mb=DEFAULT_CPU_PAGE_RAM_MIB,
        available_ram_mb=avail_ram_mb,
        blas_threads_per_worker=openblas_threads,
    )


def _probe_cuda_version(nvidia_smi_exe: str) -> str | None:
    """Parse CUDA Version reported by the nvidia-smi summary header."""
    try:
        completed = subprocess.run(
            [nvidia_smi_exe],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
            env=utf8_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode != 0:
        return None
    match = _CUDA_VERSION_RE.search(completed.stdout)
    return match.group(1) if match else None


def _probe_nvidia_smi() -> tuple[GpuDeviceInfo, ...]:
    """Query nvidia-smi if present; returns empty tuple when unavailable."""

    exe = shutil.which("nvidia-smi")
    if not exe:
        return ()
    try:
        completed = subprocess.run(
            [
                exe,
                "--query-gpu=name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
            env=utf8_subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError):
        return ()
    if completed.returncode != 0:
        return ()
    cuda_version = _probe_cuda_version(exe)
    devices: list[GpuDeviceInfo] = []
    for raw_line in completed.stdout.splitlines():
        parts = [p.strip() for p in raw_line.split(",")]
        if len(parts) < 2 or not parts[0]:
            continue
        try:
            vram_mb = int(float(parts[1]))
        except ValueError:
            vram_mb = None
        driver = parts[2] if len(parts) >= 3 and parts[2] else None
        devices.append(
            GpuDeviceInfo(
                name=parts[0],
                vendor="nvidia",
                vram_mb=vram_mb,
                driver_version=driver,
                cuda_version=cuda_version,
            )
        )
    return tuple(devices)


def _detect_ram_mb() -> int:
    """Best-effort host RAM detection in MiB without extra dependencies."""

    sys_name = platform.system().lower()
    if sys_name == "darwin":
        try:
            out = subprocess.check_output(
                ["sysctl", "-n", "hw.memsize"],
                text=True,
                timeout=3,
                env=utf8_subprocess_env(),
            ).strip()
            return max(1024, int(out) // (1024 * 1024))
        except (OSError, subprocess.SubprocessError, ValueError):
            return 8192
    if sys_name == "windows":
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
                return max(1024, int(stat.ullTotalPhys) // (1024 * 1024))
        except (OSError, AttributeError, ValueError):
            pass
        try:
            out = subprocess.check_output(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "[int64]((Get-CimInstance Win32_ComputerSystem).TotalPhysicalMemory / 1MB)",
                ],
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                env=utf8_subprocess_env(),
            ).strip()
            return max(1024, int(out))
        except (OSError, subprocess.SubprocessError, ValueError):
            return 8192
    if hasattr(os, "sysconf"):
        try:
            pages = os.sysconf("SC_PHYS_PAGES")
            page_size = os.sysconf("SC_PAGE_SIZE")
            if pages > 0 and page_size > 0:
                return max(1024, (pages * page_size) // (1024 * 1024))
        except (OSError, ValueError):
            pass
    return 8192


def probe_local_hardware(target_path: str | None = None) -> HardwareSnapshot:
    """Collect a lightweight, safe hardware snapshot of the current machine."""

    sys_raw = platform.system().lower()
    os_name = "macos" if sys_raw == "darwin" else ("windows" if sys_raw == "windows" else "linux")
    arch = platform.machine() or "x86_64"
    cpu_cores = os.cpu_count() or 4
    ram_mb = _detect_ram_mb()
    probe_dir = _resolve_existing_path(target_path or os.path.expanduser("~"))
    try:
        usage = shutil.disk_usage(probe_dir)
        free_disk_mb = int(usage.free // (1024 * 1024))
    except OSError:
        free_disk_mb = 0
    gpus = _probe_nvidia_smi()
    return HardwareSnapshot(
        os_name=os_name,
        arch=arch,
        cpu_cores=cpu_cores,
        ram_mb=ram_mb,
        free_disk_mb=free_disk_mb,
        gpus=gpus,
        available_ram_mb=detect_available_ram_mib(),
    )
