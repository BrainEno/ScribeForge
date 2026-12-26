"""Surface concise Flutter test failures as GitHub Actions annotations.

Explicitly decodes the Flutter test log as UTF-8 with replacement for invalid
bytes and writes UTF-8 to stdout so Windows runners (cp1252 / charmap) never
fail with UnicodeEncodeError on CJK text, box-drawing banners, or U+FFFD.
Always exits 0 so it never masks the underlying Flutter test exit code.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

_MARKERS = (
    "══╡",
    "Expected:",
    "Actual:",
    "Which:",
    "The following",
    "Failed assertion:",
    "NoSuchMethodError",
    "Timed out",
    "Some tests failed",
    "Test failed",
)


def _configure_utf8_stdout() -> None:
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        with contextlib.suppress(AttributeError, OSError, ValueError):
            reconfigure(encoding="utf-8", errors="replace")


def _write_utf8_line(text: str) -> None:
    try:
        sys.stdout.write(text + "\n")
        sys.stdout.flush()
    except UnicodeEncodeError:
        payload = (text + "\n").encode("utf-8", errors="replace")
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer is not None:
            buffer.write(payload)
            buffer.flush()
        else:
            sys.stdout.write(text.encode("ascii", errors="replace").decode("ascii") + "\n")
            sys.stdout.flush()


def _escape_annotation(value: str) -> str:
    return value.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def extract_failure_lines(raw_bytes: bytes, *, max_lines: int = 60) -> list[str]:
    text = raw_bytes.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if not lines:
        return []

    tail = [line.strip()[:500] for line in lines[-80:] if line.strip()]
    contexts = [
        ctx.strip()[:500]
        for index, line in enumerate(lines)
        if "EXCEPTION CAUGHT" in line
        for ctx in lines[index : min(index + 24, len(lines))]
        if ctx.strip()
    ]
    diagnostics = [
        line.strip()[:500]
        for line in lines
        if "[E]" in line or any(marker in line for marker in _MARKERS)
    ]
    selected = list(dict.fromkeys(contexts + diagnostics + tail[-20:]))
    return selected[:max_lines]


def main(argv: list[str] | None = None) -> int:
    _configure_utf8_stdout()
    args = sys.argv[1:] if argv is None else argv
    log_path = Path(args[0]) if args else Path("flutter_test_output.txt")

    if not log_path.is_file():
        _write_utf8_line(
            "::error title=Flutter test failures::"
            f"{_escape_annotation(f'{log_path} was not generated')}"
        )
        return 0

    try:
        raw_bytes = log_path.read_bytes()
        selected = extract_failure_lines(raw_bytes)
        if not selected:
            _write_utf8_line(
                "::error title=Flutter test failures::"
                f"{_escape_annotation(f'{log_path} contained no diagnostic lines')}"
            )
            return 0
        message = _escape_annotation("\n".join(selected))
        _write_utf8_line(f"::error title=Flutter test failures::{message}")
    except (OSError, UnicodeError, ValueError) as exc:  # pragma: no cover
        fallback = _escape_annotation(f"Diagnostic parser warning: {exc}")
        _write_utf8_line(f"::warning title=Flutter test diagnostics::{fallback}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
