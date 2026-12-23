"""Windows-safe UTF-8 stdio and subprocess environment enforcement.

On Windows systems with non-UTF-8 legacy codepages (e.g. CP936 / GBK on Chinese
Windows), Python defaults to the active OEM/ANSI codepage for stdout/stderr
unless ``PYTHONUTF8=1`` / ``PYTHONIOENCODING=utf-8`` is set. When the Flutter
desktop client decodes CLI JSON streams as UTF-8, GBK bytes corrupt CJK text
into replacement-character mojibake.

Calling :func:`configure_utf8_stdio` at every CLI/backend entry point and
passing :func:`utf8_subprocess_env` to every child process guarantees UTF-8
across the entire Python <-> Worker <-> Flutter boundary.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from typing import TextIO

UTF8_ENV_DEFAULTS: dict[str, str] = {
    "PYTHONUTF8": "1",
    "PYTHONIOENCODING": "utf-8:replace",
}


def configure_utf8_stream(stream: TextIO | None) -> bool:
    """Reconfigure a text stream to UTF-8 if supported.

    Returns ``True`` if the stream is already UTF-8 or was reconfigured, and
    ``False`` for custom in-memory streams that do not expose ``reconfigure``
    (such as ``io.StringIO`` in unit tests).
    """

    if stream is None:
        return False
    encoding = getattr(stream, "encoding", None)
    if isinstance(encoding, str) and encoding.lower().replace("_", "-") == "utf-8":
        return True
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
            return True
        except (OSError, ValueError, AttributeError):
            return False
    return False


def configure_utf8_stdio() -> tuple[bool, bool, bool]:
    """Ensure ``sys.stdin``, ``sys.stdout``, and ``sys.stderr`` use UTF-8."""

    return (
        configure_utf8_stream(sys.stdin),
        configure_utf8_stream(sys.stdout),
        configure_utf8_stream(sys.stderr),
    )


def utf8_subprocess_env(
    base_env: Mapping[str, str] | None = None,
    *,
    overrides: Mapping[str, str] | None = None,
) -> dict[str, str]:
    """Return a child-process environment dict with UTF-8 Python stdio forced.

    Explicitly sets ``PYTHONUTF8=1`` and ``PYTHONIOENCODING=utf-8:replace``
    before applying any caller-provided ``overrides``.
    """

    env = dict(os.environ if base_env is None else base_env)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8:replace"
    if overrides:
        env.update(overrides)
    return env
