from __future__ import annotations

import concurrent.futures
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from scribeforge.adapters.subprocess_ocr import (
    OCREngineProcessError,
    OCREngineTimeoutError,
    OCREvidenceError,
    SubprocessOCREngine,
)
from scribeforge.domain.cancellation import (
    CancellationToken,
    ProcessingCancelled,
    cancellation_scope,
)
from scribeforge.runtime.gpu_advisor import (
    GpuDeviceInfo,
    HardwareSnapshot,
    _is_blackwell_gpu,
    _resolve_existing_path,
    probe_local_hardware,
    recommend_acceleration,
)
from scribeforge.workers import paddle_worker
from scribeforge.workers.paddle_worker import (
    _extract_raw_from_predict,
    _register_windows_nvidia_dll_dirs,
    build_command,
    detect_paddle_device,
    release_windows_nvidia_dll_dirs,
)


def _write_mock_warm_worker(tmp_path: Path, name: str = "warm_worker.py") -> Path:
    worker = tmp_path / name
    worker.write_text(
        """
import argparse, json, os, sys, time

parser = argparse.ArgumentParser()
parser.add_argument("--serve", action="store_true")
parser.add_argument("--image")
parser.add_argument("--page-index", type=int)
parser.add_argument("--mode", default="normal")
args = parser.parse_args()

def make_doc(page_index: int, calls: int) -> dict:
    return {
        "schema_version": 2,
        "engine": "paddleocr",
        "engine_version": f"pid={os.getpid()}-call={calls}",
        "page_index": page_index,
        "lines": [
            {
                "text": f"第{page_index}页中文内容",
                "box": [0.1, 0.1, 0.5, 0.05],
                "confidence": 0.98,
                "tokens": None,
            }
        ],
        "blocks": [],
    }

if args.serve:
    if args.mode == "startup_timeout":
        time.sleep(5.0)
        sys.exit(0)
    if args.mode == "startup_crash":
        sys.stderr.write("fatal startup boom\\n")
        sys.stderr.flush()
        sys.exit(3)
    if args.mode == "noisy_stdout":
        sys.stdout.buffer.write(b"INFO: initializing PaddlePaddle CUDA context...\\n")
        sys.stdout.buffer.write(b"[1, 2, 3]\\n")
        sys.stdout.buffer.flush()
    sys.stdout.buffer.write((json.dumps({"ready": True}) + "\\n").encode("utf-8"))
    sys.stdout.buffer.flush()
    calls = 0
    for line in sys.stdin.buffer:
        req = json.loads(line.decode("utf-8"))
        if req.get("shutdown"):
            if args.mode == "ignore_shutdown":
                time.sleep(10.0)
                continue
            sys.stdout.buffer.write(b'{"ok": true, "shutdown": true}\\n')
            sys.stdout.buffer.flush()
            break
        calls += 1
        img = req.get("image", "")
        if img == "FAIL_ME":
            sys.stdout.buffer.write(
                (json.dumps({"ok": False, "error": "boom"}) + "\\n").encode("utf-8")
            )
            sys.stdout.buffer.flush()
            continue
        if img == "CRASH_ME":
            sys.stderr.write("segfault simulated\\n")
            sys.stderr.flush()
            os._exit(2)
        if img == "SLEEP_ME":
            time.sleep(5.0)
            continue
        if img == "HEAVY_STDERR":
            sys.stderr.write("E" * (160 * 1024) + "\\n")
            sys.stderr.flush()
        if img == "NOISY_PAGE":
            sys.stdout.buffer.write(b"WARNING: stray C++ log line\\n")
            sys.stdout.buffer.write(b"not valid json {{{\\n")
            sys.stdout.buffer.flush()
        if img == "PARSE_ERROR":
            doc = {
                "schema_version": 2,
                "engine": "paddleocr",
                "engine_version": "1.0",
                "page_index": int(req["page_index"]),
                "lines": [],
                "blocks": [],
                "raw_evidence": {"parse_error": {"type": "broken", "message": "bad payload"}},
            }
            sys.stdout.buffer.write((json.dumps({"ok": True, "document": doc}) + "\\n").encode("utf-8"))
            sys.stdout.buffer.flush()
            continue
        doc = make_doc(int(req["page_index"]), calls)
        sys.stdout.buffer.write(
            (json.dumps({"ok": True, "document": doc}, ensure_ascii=False) + "\\n").encode("utf-8")
        )
        sys.stdout.buffer.flush()
else:
    sys.stdout.buffer.write(
        (json.dumps(make_doc(args.page_index, 1), ensure_ascii=False) + "\\n").encode("utf-8")
    )
    sys.stdout.buffer.flush()
""".strip(),
        encoding="utf-8",
    )
    return worker


def test_resolve_existing_path_walks_up_missing_nested_dirs(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist" / "runtime" / "nested"
    resolved = _resolve_existing_path(str(missing))
    assert resolved == tmp_path.resolve()


def test_resolve_existing_path_handles_empty_root_and_permission_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty_resolved = _resolve_existing_path("   ")
    assert empty_resolved.exists()

    root_resolved = _resolve_existing_path(str(tmp_path.anchor))
    assert root_resolved == Path(tmp_path.anchor)

    target = tmp_path / "protected" / "child"
    orig_exists = Path.exists

    def flaky_exists(self: Path) -> bool:
        if self.name in {"protected", "child"}:
            raise PermissionError("access denied")
        return orig_exists(self)

    monkeypatch.setattr(Path, "exists", flaky_exists)
    assert _resolve_existing_path(str(target)) == tmp_path.resolve()


def test_probe_local_hardware_missing_target_dir_reports_positive_disk(tmp_path: Path) -> None:
    missing_runtime = tmp_path / "future-runtime-dir" / "nested"
    snapshot = probe_local_hardware(str(missing_runtime))
    assert snapshot.free_disk_mb > 0


def test_blackwell_rtx_5080_recommendation_caps_concurrency_for_24gb_ram() -> None:
    assert _is_blackwell_gpu("NVIDIA GeForce RTX 5080")
    assert not _is_blackwell_gpu("NVIDIA GeForce RTX 4090")

    for cores in (8, 16):
        snap = HardwareSnapshot(
            os_name="windows",
            arch="AMD64",
            cpu_cores=cores,
            ram_mb=23711,
            free_disk_mb=58000,
            gpus=(
                GpuDeviceInfo(
                    name="NVIDIA GeForce RTX 5080",
                    vendor="nvidia",
                    vram_mb=16303,
                    driver_version="621.47",
                    cuda_version="13.5",
                ),
            ),
        )
        rec = recommend_acceleration(snap)
        assert rec.backend_mode == "cuda"
        assert rec.tier == "high"
        assert rec.worker_concurrency == 2
        assert rec.batch_size == 8
        assert rec.disk_ok is True
        assert any("Blackwell" in hint for hint in rec.install_hints_zh)
        assert any("Blackwell" in hint for hint in rec.install_hints_en)


def test_gpu_advisor_boundary_ram_cpu_vram_and_multi_gpu() -> None:
    rtx5080 = GpuDeviceInfo(name="NVIDIA GeForce RTX 5080", vendor="nvidia", vram_mb=16303)
    rtx3060 = GpuDeviceInfo(name="NVIDIA GeForce RTX 3060", vendor="nvidia", vram_mb=12288)
    igpu = GpuDeviceInfo(name="Intel UHD Graphics", vendor="intel", vram_mb=2048)

    # Low RAM (< 12 GB) + high VRAM -> capped to 1
    low_ram = HardwareSnapshot("windows", "AMD64", 16, 8192, 20000, (rtx5080,))
    assert recommend_acceleration(low_ram).worker_concurrency == 1

    # > 26 GB RAM + high VRAM + 16 cores -> allows 4
    high_ram = HardwareSnapshot("windows", "AMD64", 16, 32768, 20000, (rtx5080,))
    assert recommend_acceleration(high_ram).worker_concurrency == 4

    # Low CPU cores (2 or 4) + high RAM + high VRAM -> capped to 1
    for cores in (2, 4):
        low_cpu = HardwareSnapshot("windows", "AMD64", cores, 32768, 20000, (rtx5080,))
        assert recommend_acceleration(low_cpu).worker_concurrency == 1

    # Low VRAM (4 GB) -> compact tier, concurrency 1
    low_vram = HardwareSnapshot(
        "windows",
        "AMD64",
        16,
        32768,
        20000,
        (GpuDeviceInfo(name="NVIDIA GTX 1650", vendor="nvidia", vram_mb=4096),),
    )
    low_vram_rec = recommend_acceleration(low_vram)
    assert low_vram_rec.tier == "compact"
    assert low_vram_rec.worker_concurrency == 1

    # Multi-GPU selects highest-VRAM NVIDIA card
    multi_gpu = HardwareSnapshot("windows", "AMD64", 16, 32768, 20000, (igpu, rtx3060, rtx5080))
    assert multi_gpu.primary_nvidia_gpu == rtx5080
    assert "RTX 5080" in recommend_acceleration(multi_gpu).summary_en


def test_paddle_worker_device_override_and_build_command(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SCRIBEFORGE_OCR_DEVICE", "gpu:0")
    assert detect_paddle_device() == "gpu:0"

    monkeypatch.setenv("SCRIBEFORGE_OCR_DEVICE", "cpu")
    assert detect_paddle_device() == "cpu"

    default_cmd = build_command("page.png")
    assert "--device" not in default_cmd

    gpu_cmd = build_command("page.png", device="gpu:0")
    assert "--device" in gpu_cmd
    assert gpu_cmd[gpu_cmd.index("--device") + 1] == "gpu:0"


def test_windows_nvidia_dll_dirs_retained_deduped_and_released(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cuda_bin = tmp_path / "Lib" / "site-packages" / "nvidia" / "cuda_runtime" / "bin"
    cudnn_bin = tmp_path / "Lib" / "site-packages" / "nvidia" / "cudnn" / "bin"
    bad_bin = tmp_path / "Lib" / "site-packages" / "nvidia" / "zz_bad" / "bin"
    cuda_bin.mkdir(parents=True)
    cudnn_bin.mkdir(parents=True)
    bad_bin.mkdir(parents=True)

    created_handles: list[Any] = []

    class FakeDllHandle:
        def __init__(self, directory: str) -> None:
            self.directory = directory
            self.closed = False

        def close(self) -> None:
            self.closed = True

    def fake_add_dll_directory(directory: str) -> FakeDllHandle:
        if directory == str(bad_bin):
            raise OSError("simulated dll dir error")
        handle = FakeDllHandle(directory)
        created_handles.append(handle)
        return handle

    release_windows_nvidia_dll_dirs()
    monkeypatch.setattr(paddle_worker.sys, "platform", "win32")
    monkeypatch.setattr(paddle_worker.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(
        paddle_worker.os, "add_dll_directory", fake_add_dll_directory, raising=False
    )
    # Include a deceptive prefix path to prove exact path-entry comparison (not raw substring).
    monkeypatch.setenv("PATH", f"{cudnn_bin}_other{os.pathsep}C:\\Windows")

    try:
        _register_windows_nvidia_dll_dirs()
        assert len(created_handles) == 2
        assert len(paddle_worker._WINDOWS_DLL_DIR_HANDLES) == 2
        assert all(not h.closed for h in created_handles)

        path_entries = os.environ["PATH"].split(os.pathsep)
        assert str(cuda_bin) in path_entries
        assert str(cudnn_bin) in path_entries
        assert str(bad_bin) in path_entries

        # Calling repeatedly must not duplicate handles or PATH entries.
        _register_windows_nvidia_dll_dirs()
        assert len(created_handles) == 2
        assert os.environ["PATH"].split(os.pathsep).count(str(cudnn_bin)) == 1
    finally:
        release_windows_nvidia_dll_dirs()

    assert len(paddle_worker._WINDOWS_DLL_DIR_HANDLES) == 0
    assert all(h.closed for h in created_handles)
    # Idempotent repeated release
    release_windows_nvidia_dll_dirs()


def test_extract_raw_from_predict_variants() -> None:
    class FakeResult:
        def __init__(self) -> None:
            self.json = {"res": {"rec_texts": ["测试"], "rec_scores": [0.99], "dt_polys": []}}

    assert _extract_raw_from_predict([FakeResult()])["rec_texts"] == ["测试"]
    assert _extract_raw_from_predict([{"res": {"rec_texts": ["甲"]}}])["rec_texts"] == ["甲"]
    assert _extract_raw_from_predict([])["rec_texts"] == []


def test_persistent_subprocess_ocr_engine_reuses_single_warm_worker(tmp_path: Path) -> None:
    worker = _write_mock_warm_worker(tmp_path)
    engine = SubprocessOCREngine(
        "paddleocr",
        [sys.executable, str(worker)],
        persistent=True,
        vram_mib=1536,
    )
    try:
        assert engine.persistent is True
        assert engine.vram_mib == 1536
        r0 = engine.analyze_page("p0.png", 0)
        r1 = engine.analyze_page("p1.png", 1)
        r2 = engine.analyze_page("p2.png", 2)

        assert r0.lines[0].text == "第0页中文内容"
        assert r1.lines[0].text == "第1页中文内容"
        assert r2.lines[0].text == "第2页中文内容"
        pid0 = r0.engine_version.split("-call=")[0]
        assert r1.engine_version == f"{pid0}-call=2"
        assert r2.engine_version == f"{pid0}-call=3"

        # Per-page error keeps the warm worker alive for subsequent pages.
        with pytest.raises(OCREngineProcessError):
            engine.analyze_page("FAIL_ME", 3)

        r4 = engine.analyze_page("p4.png", 4)
        assert r4.engine_version == f"{pid0}-call=5"
    finally:
        engine.close()
        # Repeated close must be idempotent.
        engine.close()


def test_persistent_engine_multithread_isolation_and_close_all_sessions(tmp_path: Path) -> None:
    worker = _write_mock_warm_worker(tmp_path)
    engine = SubprocessOCREngine(
        "paddleocr",
        [sys.executable, str(worker)],
        persistent=True,
    )
    barrier = threading.Barrier(2)

    def run_worker_thread(offset: int) -> tuple[str, str]:
        r_first = engine.analyze_page(f"p{offset}.png", offset)
        barrier.wait(timeout=10.0)
        r_second = engine.analyze_page(f"p{offset + 1}.png", offset + 1)
        return r_first.engine_version, r_second.engine_version

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(run_worker_thread, 0)
            f2 = pool.submit(run_worker_thread, 10)
            t1_first, t1_second = f1.result(timeout=15.0)
            t2_first, t2_second = f2.result(timeout=15.0)

        pid1 = t1_first.split("-call=")[0]
        pid2 = t2_first.split("-call=")[0]
        assert pid1 != pid2
        assert t1_second == f"{pid1}-call=2"
        assert t2_second == f"{pid2}-call=2"
        assert len(engine._all_sessions) == 2
        sessions = list(engine._all_sessions)
    finally:
        # Calling close() from main thread must shut down ALL threads' sessions.
        engine.close()

    assert len(engine._all_sessions) == 0
    for session in sessions:
        assert not session.is_alive()
        assert session._process.poll() is not None


def test_persistent_engine_crash_recovery_noisy_stdout_heavy_stderr_and_evidence(
    tmp_path: Path,
) -> None:
    worker = _write_mock_warm_worker(tmp_path)
    engine = SubprocessOCREngine(
        "paddleocr",
        [sys.executable, str(worker), "--mode", "noisy_stdout"],
        persistent=True,
        timeout_seconds=10.0,
    )
    try:
        # Startup noisy stdout + noisy per-page stdout + heavy stderr > 128 KB
        r0 = engine.analyze_page("NOISY_PAGE", 0)
        pid0 = r0.engine_version.split("-call=")[0]
        r1 = engine.analyze_page("HEAVY_STDERR", 1)
        assert r1.engine_version == f"{pid0}-call=2"

        # Structured OCREvidenceError must propagate without falling back to one-shot.
        with pytest.raises(OCREvidenceError):
            engine.analyze_page("PARSE_ERROR", 2)

        # Mid-page crash -> raises OCREngineProcessError, next page recovers with fresh PID.
        with pytest.raises(OCREngineProcessError):
            engine.analyze_page("CRASH_ME", 3)

        r4 = engine.analyze_page("p4.png", 4)
        pid_new = r4.engine_version.split("-call=")[0]
        assert pid_new != pid0
        assert r4.engine_version == f"{pid_new}-call=1"
    finally:
        engine.close()


def test_persistent_engine_startup_timeout_cancellation_and_force_kill(tmp_path: Path) -> None:
    worker = _write_mock_warm_worker(tmp_path)

    # 1. Startup timeout
    slow_engine = SubprocessOCREngine(
        "paddleocr",
        [sys.executable, str(worker), "--mode", "startup_timeout"],
        persistent=True,
        timeout_seconds=0.4,
    )
    try:
        with pytest.raises(OCREngineTimeoutError):
            slow_engine.analyze_page("p0.png", 0)
        assert len(slow_engine._all_sessions) == 0
    finally:
        slow_engine.close()

    # 2. User cancellation while waiting for a page
    cancel_engine = SubprocessOCREngine(
        "paddleocr",
        [sys.executable, str(worker)],
        persistent=True,
        timeout_seconds=10.0,
    )
    try:
        cancel_engine.analyze_page("p0.png", 0)
        token = CancellationToken()

        def cancel_soon() -> None:
            time.sleep(0.2)
            token.cancel()

        threading.Thread(target=cancel_soon, daemon=True).start()
        with cancellation_scope(token), pytest.raises(ProcessingCancelled):
            cancel_engine.analyze_page("SLEEP_ME", 1)
        assert len(cancel_engine._all_sessions) == 0
    finally:
        cancel_engine.close()

    # 3. Worker ignoring shutdown is forcefully terminated by close()
    stubborn = SubprocessOCREngine(
        "paddleocr",
        [sys.executable, str(worker), "--mode", "ignore_shutdown"],
        persistent=True,
        timeout_seconds=10.0,
    )
    stubborn.analyze_page("p0.png", 0)
    session = stubborn._all_sessions[0]
    stubborn.close()
    assert not session.is_alive()
    assert session._process.poll() is not None


def test_persistent_engine_atexit_cleans_up_child_worker(tmp_path: Path) -> None:
    worker = _write_mock_warm_worker(tmp_path)
    driver = tmp_path / "atexit_driver.py"
    driver.write_text(
        f"""
import sys
from scribeforge.adapters.subprocess_ocr import SubprocessOCREngine

engine = SubprocessOCREngine(
    "paddleocr",
    [sys.executable, {str(worker)!r}],
    persistent=True,
)
res = engine.analyze_page("p0.png", 0)
print(res.engine_version, flush=True)
""".strip(),
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, str(driver)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=True,
    )
    assert "pid=" in completed.stdout
    worker_pid = int(completed.stdout.strip().split("pid=")[1].split("-call=")[0])
    # Wait briefly for OS process table cleanup and confirm the worker PID is gone.
    deadline = time.monotonic() + 3.0
    alive = True
    while time.monotonic() < deadline:
        try:
            os.kill(worker_pid, 0)
        except OSError:
            alive = False
            break
        time.sleep(0.1)
    assert not alive, f"orphan worker PID {worker_pid} still running after atexit"


def test_persistent_engine_falls_back_to_oneshot_when_serve_unsupported(tmp_path: Path) -> None:
    worker = tmp_path / "oneshot_only_worker.py"
    worker.write_text(
        """
import argparse, json, sys

parser = argparse.ArgumentParser()
parser.add_argument("--image", required=True)
parser.add_argument("--page-index", required=True, type=int)
args = parser.parse_args()

doc = {
    "schema_version": 2,
    "engine": "paddleocr",
    "engine_version": "oneshot-1.0",
    "page_index": args.page_index,
    "lines": [
        {"text": "fallback ok", "box": [0.1, 0.1, 0.2, 0.05], "confidence": 0.95, "tokens": None}
    ],
    "blocks": [],
}
sys.stdout.buffer.write((json.dumps(doc) + "\\n").encode("utf-8"))
sys.stdout.buffer.flush()
""".strip(),
        encoding="utf-8",
    )

    engine = SubprocessOCREngine("paddleocr", [sys.executable, str(worker)], persistent=True)
    try:
        r0 = engine.analyze_page("p0.png", 0)
        r1 = engine.analyze_page("p1.png", 1)
        assert r0.engine_version == "oneshot-1.0"
        assert r0.lines[0].text == "fallback ok"
        assert r1.page_index == 1
        assert r1.lines[0].text == "fallback ok"
    finally:
        engine.close()
