from __future__ import annotations

import sys
from pathlib import Path

import pytest

from scribeforge.adapters.subprocess_ocr import OCREngineProcessError, SubprocessOCREngine
from scribeforge.runtime.gpu_advisor import (
    GpuDeviceInfo,
    HardwareSnapshot,
    _is_blackwell_gpu,
    _resolve_existing_path,
    probe_local_hardware,
    recommend_acceleration,
)
from scribeforge.workers.paddle_worker import (
    _extract_raw_from_predict,
    build_command,
    detect_paddle_device,
)


def test_resolve_existing_path_walks_up_missing_nested_dirs(tmp_path: Path) -> None:
    missing = tmp_path / "does_not_exist" / "runtime" / "nested"
    resolved = _resolve_existing_path(str(missing))
    assert resolved == tmp_path.resolve()


def test_probe_local_hardware_missing_target_dir_reports_positive_disk(tmp_path: Path) -> None:
    missing_runtime = tmp_path / "future-runtime-dir" / "nested"
    snapshot = probe_local_hardware(str(missing_runtime))
    assert snapshot.free_disk_mb > 0


def test_blackwell_rtx_5080_recommendation_caps_concurrency_for_24gb_ram() -> None:
    assert _is_blackwell_gpu("NVIDIA GeForce RTX 5080")
    assert not _is_blackwell_gpu("NVIDIA GeForce RTX 4090")

    snap = HardwareSnapshot(
        os_name="windows",
        arch="AMD64",
        cpu_cores=16,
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
    assert rec.worker_concurrency == 3
    assert rec.batch_size == 8
    assert rec.disk_ok is True
    assert any("Blackwell" in hint for hint in rec.install_hints_zh)
    assert any("Blackwell" in hint for hint in rec.install_hints_en)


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


def test_extract_raw_from_predict_variants() -> None:
    class FakeResult:
        def __init__(self) -> None:
            self.json = {"res": {"rec_texts": ["测试"], "rec_scores": [0.99], "dt_polys": []}}

    assert _extract_raw_from_predict([FakeResult()])["rec_texts"] == ["测试"]
    assert _extract_raw_from_predict([{"res": {"rec_texts": ["甲"]}}])["rec_texts"] == ["甲"]
    assert _extract_raw_from_predict([])["rec_texts"] == []


def test_persistent_subprocess_ocr_engine_reuses_single_warm_worker(tmp_path: Path) -> None:
    worker = tmp_path / "warm_worker.py"
    worker.write_text(
        """
import argparse, json, os, sys

parser = argparse.ArgumentParser()
parser.add_argument("--serve", action="store_true")
parser.add_argument("--image")
parser.add_argument("--page-index", type=int)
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
    sys.stdout.buffer.write((json.dumps({"ready": True}) + "\\n").encode("utf-8"))
    sys.stdout.buffer.flush()
    calls = 0
    for line in sys.stdin.buffer:
        req = json.loads(line.decode("utf-8"))
        if req.get("shutdown"):
            sys.stdout.buffer.write(b'{"ok": true, "shutdown": true}\\n')
            sys.stdout.buffer.flush()
            break
        calls += 1
        if req.get("image") == "FAIL_ME":
            sys.stdout.buffer.write(
                (json.dumps({"ok": False, "error": "boom"}) + "\\n").encode("utf-8")
            )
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
        # All 3 pages ran inside the exact same warm worker PID with incrementing call counter.
        pid0 = r0.engine_version.split("-call=")[0]
        assert r1.engine_version == f"{pid0}-call=2"
        assert r2.engine_version == f"{pid0}-call=3"

        with pytest.raises(OCREngineProcessError):
            engine.analyze_page("FAIL_ME", 3)
    finally:
        engine.close()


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
        res = engine.analyze_page("p0.png", 0)
        assert res.engine_version == "oneshot-1.0"
        assert res.lines[0].text == "fallback ok"
    finally:
        engine.close()
