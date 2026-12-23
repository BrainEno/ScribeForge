"""Tests for end-to-end UTF-8 stdio and subprocess environment hardening.

Prevents regressions of Windows CP936/GBK mojibake in review queues, OCR
candidate text, and CLI JSON streams.
"""

from __future__ import annotations

import io
import json
import sys
from typing import Any

import pytest

from scribeforge.utf8_stdio import (
    configure_utf8_stdio,
    configure_utf8_stream,
    utf8_subprocess_env,
)


class _ReconfigurableStream:
    """Fake TextIOWrapper recording reconfigure() calls."""

    def __init__(self, initial_encoding: str = "cp936") -> None:
        self.encoding = initial_encoding
        self.errors = "strict"
        self.reconfigured: list[tuple[str | None, str | None]] = []

    def reconfigure(self, *, encoding: str | None = None, errors: str | None = None) -> None:
        self.reconfigured.append((encoding, errors))
        if encoding is not None:
            self.encoding = encoding
        if errors is not None:
            self.errors = errors


class _FailingStream:
    """Stream whose reconfigure() raises OSError (e.g. redirected handle)."""

    encoding = "cp936"

    def reconfigure(self, **_: Any) -> None:
        raise OSError("not a tty")


def test_configure_utf8_stream_reconfigures_non_utf8_stream() -> None:
    stream = _ReconfigurableStream("cp936")
    assert configure_utf8_stream(stream) is True  # type: ignore[arg-type]
    assert stream.encoding == "utf-8"
    assert stream.errors == "replace"
    assert stream.reconfigured == [("utf-8", "replace")]

    # Already UTF-8 short-circuits without reconfiguring again
    assert configure_utf8_stream(stream) is True  # type: ignore[arg-type]
    assert len(stream.reconfigured) == 1


def test_configure_utf8_stream_handles_none_plain_and_failing() -> None:
    assert configure_utf8_stream(None) is False
    assert configure_utf8_stream(io.StringIO()) is False
    assert configure_utf8_stream(_FailingStream()) is False  # type: ignore[arg-type]


def test_configure_utf8_stdio_updates_sys_streams(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_in = _ReconfigurableStream("cp936")
    fake_out = _ReconfigurableStream("cp936")
    fake_err = _ReconfigurableStream("cp1252")
    monkeypatch.setattr(sys, "stdin", fake_in)
    monkeypatch.setattr(sys, "stdout", fake_out)
    monkeypatch.setattr(sys, "stderr", fake_err)

    result = configure_utf8_stdio()
    assert result == (True, True, True)
    assert fake_in.encoding == "utf-8"
    assert fake_out.encoding == "utf-8"
    assert fake_err.encoding == "utf-8"


def test_utf8_subprocess_env_sets_python_flags_and_overrides() -> None:
    base = {"PATH": "/usr/bin", "PYTHONIOENCODING": "gbk", "CUSTOM": "1"}
    env = utf8_subprocess_env(base, overrides={"EXTRA": "yes"})

    # Does not mutate caller dict
    assert base["PYTHONIOENCODING"] == "gbk"
    assert env["PYTHONUTF8"] == "1"
    assert env["PYTHONIOENCODING"] == "utf-8:replace"
    assert env["CUSTOM"] == "1"
    assert env["PATH"] == "/usr/bin"
    assert env["EXTRA"] == "yes"


def test_utf8_json_roundtrip_preserves_cjk_and_punctuation() -> None:
    sample = {
        "ocr_1": "1955年，在复核队列中检查《古籍整理规范》——第十二章·附注",
        "ocr_2": "1955年，在復核隊列中檢查《古籍整理規範》——第十二章·附註",
    }
    encoded = json.dumps(sample, ensure_ascii=False).encode("utf-8")
    decoded = json.loads(encoded.decode("utf-8"))
    assert decoded == sample
    assert "\ufffd" not in decoded["ocr_1"]
    assert "\ufffd" not in decoded["ocr_2"]
