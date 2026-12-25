from __future__ import annotations

import io
import json
import sys
import textwrap
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from scribeforge.adapters.subprocess_ocr import (
    OCREngineProcessError,
    OCREngineTimeoutError,
    OCREvidenceError,
    SubprocessOCREngine,
)
from scribeforge.cli._common import default_engine_factory
from scribeforge.domain.cancellation import (
    CancellationToken,
    ProcessingCancelled,
    cancellation_scope,
)
from scribeforge.runtime.manager import RuntimeManager
from scribeforge.runtime.models import RuntimeLayout
from scribeforge.workers import mineru_worker


def _sample_middle_json(text: str = "Hello MinerU") -> bytes:
    payload = {
        "metadata": {"producer": {"version": "4.1.7"}},
        "direction": "horizontal-lr",
        "pages": [
            {
                "page_idx": 0,
                "blocks": [
                    {
                        "type": "text",
                        "bbox": [0.1, 0.1, 0.8, 0.2],
                        "content": [
                            {
                                "type": "text",
                                "content": text,
                                "bbox": [0.1, 0.1, 0.8, 0.2],
                            }
                        ],
                    }
                ],
            }
        ],
    }
    return json.dumps(payload, ensure_ascii=False).encode("utf-8")


class _FakeMinerURuntime:
    def __init__(
        self, responses: dict[str, bytes | Exception], *, device_label: str = "onnx:cpu:cpu"
    ) -> None:
        self._responses = responses
        self.device_label = device_label
        self.calls: list[str] = []
        self.closed_count = 0

    def parse_page_bytes(self, image_path: str) -> bytes:
        self.calls.append(image_path)
        item = self._responses[image_path]
        if isinstance(item, Exception):
            raise item
        return item

    def close(self) -> None:
        self.closed_count += 1


def test_mineru_serve_handshake_multipage_error_isolation_and_shutdown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_runtime = _FakeMinerURuntime(
        {
            "p0.png": _sample_middle_json("Page Zero"),
            "p1.png": FileNotFoundError("missing p1.png"),
            "p2.png": _sample_middle_json("Page Two"),
        },
        device_label="onnx:gpu:dml",
    )
    monkeypatch.setattr(mineru_worker, "_build_persistent_runtime", lambda: fake_runtime)

    requests = (
        json.dumps({"image": "p0.png", "page_index": 0})
        + "\n"
        + json.dumps({"image": "p1.png", "page_index": 1})
        + "\n"
        + json.dumps({"image": "p2.png", "page_index": 2})
        + "\n"
        + json.dumps({"shutdown": True})
        + "\n"
    ).encode("utf-8")
    in_buf = io.BytesIO(requests)
    out_buf = io.BytesIO()

    mineru_worker._run_persistent_server(stdin=in_buf, protocol_out=out_buf)

    lines = [
        json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line.strip()
    ]
    assert len(lines) == 5
    assert lines[0] == {
        "ready": True,
        "engine": "mineru",
        "device": "onnx:gpu:dml",
        "tier": "basic",
    }
    assert lines[1]["ok"] is True
    assert lines[1]["document"]["engine"] == "mineru"
    assert lines[1]["document"]["engine_version"] == "4.1.7"
    assert lines[1]["document"]["lines"][0]["text"] == "Page Zero"
    assert lines[2]["ok"] is False
    assert "FileNotFoundError" in lines[2]["error"]
    assert lines[3]["ok"] is True
    assert lines[3]["document"]["lines"][0]["text"] == "Page Two"
    assert lines[4] == {"ok": True, "shutdown": True}
    assert fake_runtime.calls == ["p0.png", "p1.png", "p2.png"]
    assert fake_runtime.closed_count >= 1


def test_mineru_serve_parse_error_preserves_raw_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    malformed = json.dumps(
        {"metadata": {"producer": {"version": "4.1.7"}}, "pages": "not-a-list"}
    ).encode("utf-8")
    fake_runtime = _FakeMinerURuntime(
        {"bad.png": malformed, "good.png": _sample_middle_json("Recovered")}
    )
    monkeypatch.setattr(mineru_worker, "_build_persistent_runtime", lambda: fake_runtime)

    requests = (
        json.dumps({"image": "bad.png", "page_index": 0})
        + "\n"
        + json.dumps({"image": "good.png", "page_index": 1})
        + "\n"
    ).encode("utf-8")
    out_buf = io.BytesIO()
    mineru_worker._run_persistent_server(stdin=io.BytesIO(requests), protocol_out=out_buf)

    lines = [
        json.loads(line) for line in out_buf.getvalue().decode("utf-8").splitlines() if line.strip()
    ]
    assert lines[0]["ready"] is True
    assert lines[1]["ok"] is True
    bad_doc = lines[1]["document"]
    assert bad_doc["raw_evidence"]["parse_error"]["type"] in {
        "MinerUContentError",
        "TypeError",
        "ValueError",
    }
    assert "source_json" in bad_doc["raw_evidence"]
    # Adapter converts structured parse_error into OCREvidenceError.
    engine = SubprocessOCREngine("mineru", (sys.executable,))
    with pytest.raises(OCREvidenceError) as exc_info:
        engine.parse_document(bad_doc, 0)
    assert exc_info.value.raw_evidence is not None
    # Subsequent page still succeeded in the same warm worker.
    assert lines[2]["ok"] is True
    assert lines[2]["document"]["lines"][0]["text"] == "Recovered"
    assert fake_runtime.closed_count >= 1


def test_configure_mineru_device_mappings(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in ("SCRIBEFORGE_OCR_DEVICE", "MINERU_MODEL_ONNX_DEVICE", "MINERU_DEVICE_MODE"):
        monkeypatch.delenv(var, raising=False)
    assert mineru_worker.configure_mineru_device() == "auto"

    monkeypatch.setenv("SCRIBEFORGE_OCR_DEVICE", "cpu")
    assert mineru_worker.configure_mineru_device() == "cpu"
    assert mineru_worker.os.environ["MINERU_MODEL_ONNX_DEVICE"] == "cpu"
    assert mineru_worker.os.environ["MINERU_DEVICE_MODE"] == "cpu"

    monkeypatch.delenv("MINERU_MODEL_ONNX_DEVICE", raising=False)
    monkeypatch.delenv("MINERU_DEVICE_MODE", raising=False)
    monkeypatch.setenv("SCRIBEFORGE_OCR_DEVICE", "gpu:0")
    assert mineru_worker.configure_mineru_device() == "gpu"
    assert mineru_worker.os.environ["MINERU_MODEL_ONNX_DEVICE"] == "gpu"
    assert mineru_worker.os.environ["MINERU_DEVICE_MODE"] == "cuda"


def _write_fake_mineru_worker(script_path: Path) -> None:
    script_path.write_text(
        textwrap.dedent(
            """\
            import argparse, json, os, sys, time
            from scribeforge.workers.protocol import isolate_protocol_stdout, serve_jsonl_requests, result_document, write_json_line

            def make_doc(image: str, page_index: int) -> dict:
                if "noise" in image:
                    print("STRAY LIBRARY STDOUT NOISE", flush=True)
                if "sleep" in image:
                    time.sleep(5.0)
                if "crash" in image:
                    os._exit(3)
                if "page_err" in image:
                    raise RuntimeError("corrupt page image")
                return result_document(
                    "mineru",
                    "4.1.7",
                    page_index,
                    [{"text": f"pid={os.getpid()} page={page_index}", "box": [0.1, 0.1, 0.5, 0.1], "confidence": 0.99}],
                    blocks=[{"type": "text", "box": [0.1, 0.1, 0.5, 0.1], "line_start": 0, "line_end": 1}],
                )

            def main() -> None:
                parser = argparse.ArgumentParser()
                parser.add_argument("--image")
                parser.add_argument("--page-index", type=int)
                parser.add_argument("--serve", action="store_true")
                args = parser.parse_args()
                if args.serve:
                    out = isolate_protocol_stdout()
                    serve_jsonl_requests(
                        make_doc,
                        ready_payload={"ready": True, "engine": "mineru", "device": "onnx:cpu:cpu", "tier": "basic"},
                        protocol_out=out,
                    )
                    return
                write_json_line(make_doc(args.image, args.page_index))

            if __name__ == "__main__":
                main()
            """
        ),
        encoding="utf-8",
    )


def test_mineru_persistent_subprocess_stdout_isolation_crash_recovery_timeout_cancel_and_threads(
    tmp_path: Path,
) -> None:
    script = tmp_path / "fake_mineru_worker.py"
    _write_fake_mineru_worker(script)
    src_root = str(Path(__file__).resolve().parents[1] / "src")
    engine = SubprocessOCREngine(
        "mineru",
        (sys.executable, str(script)),
        environment={"PYTHONPATH": src_root},
        timeout_seconds=15.0,
        persistent=True,
    )
    try:
        # 1. PID reuse + stdout noise isolation
        r0 = engine.analyze_page("noise_p0.png", 0)
        r1 = engine.analyze_page("ok_p1.png", 1)
        pid0 = r0.lines[0].text.split()[0]
        pid1 = r1.lines[0].text.split()[0]
        assert pid0 == pid1

        # 2. Per-page error keeps the same warm process alive
        with pytest.raises(OCREngineProcessError):
            engine.analyze_page("page_err.png", 2)
        r3 = engine.analyze_page("ok_p3.png", 3)
        assert r3.lines[0].text.split()[0] == pid0

        # 3. Crash kills worker -> discarded -> next page recovers on a new PID
        with pytest.raises(OCREngineProcessError):
            engine.analyze_page("crash.png", 4)
        r5 = engine.analyze_page("ok_p5.png", 5)
        pid5 = r5.lines[0].text.split()[0]
        assert pid5 != pid0

        # 4. Multi-thread isolation (distinct worker PIDs per thread)
        def run_in_thread(idx: int) -> str:
            res = engine.analyze_page(f"ok_t{idx}.png", idx)
            return res.lines[0].text.split()[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_a = pool.submit(run_in_thread, 10)
            f_b = pool.submit(run_in_thread, 11)
            t_pids = {f_a.result(), f_b.result()}
        assert len(t_pids) == 2

        # 5. Cancellation aborts cleanly
        token = CancellationToken()
        token.cancel()
        with cancellation_scope(token), pytest.raises(ProcessingCancelled):
            engine.analyze_page("ok_cancel.png", 12)
    finally:
        engine.close()
        engine.close()  # idempotent

    # 6. Timeout kills slow worker cleanly
    short_engine = SubprocessOCREngine(
        "mineru",
        (sys.executable, str(script)),
        environment={"PYTHONPATH": src_root},
        timeout_seconds=0.8,
        persistent=True,
    )
    try:
        with pytest.raises(OCREngineTimeoutError):
            short_engine.analyze_page("sleep.png", 0)
    finally:
        short_engine.close()


def test_default_engine_factory_enables_persistent_mineru_and_respects_disable_flag(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runtime_root = tmp_path / "runtime"
    layout = RuntimeLayout(root=runtime_root)
    os_name = "windows" if sys.platform == "win32" else sys.platform
    for backend in ("mineru", "paddleocr"):
        py = layout.python_executable(backend, os_name)
        py.parent.mkdir(parents=True, exist_ok=True)
        py.write_text("", encoding="utf-8")

    monkeypatch.setattr(
        RuntimeManager,
        "status",
        lambda self, backend: type("S", (), {"state": "ready"})(),
    )
    monkeypatch.delenv("SCRIBEFORGE_DISABLE_PERSISTENT_WORKERS", raising=False)
    engines = default_engine_factory(runtime_root)
    try:
        assert getattr(engines.primary, "persistent", False) is True
        assert getattr(engines.secondary, "persistent", False) is True
    finally:
        engines.primary.close()  # type: ignore[attr-defined]
        engines.secondary.close()  # type: ignore[attr-defined]

    monkeypatch.setenv("SCRIBEFORGE_DISABLE_PERSISTENT_WORKERS", "1")
    engines_off = default_engine_factory(runtime_root)
    assert getattr(engines_off.primary, "persistent", True) is False
    assert getattr(engines_off.secondary, "persistent", True) is False
