"""Desktop shell for ScribeForge.

The Tkinter-based desktop shell has been removed. Flutter Desktop
(`clients/flutter_desktop`) is the sole UI client for ScribeForge.

This module is intentionally kept importable so that external code referencing
`scribeforge.ui.app` gets a clear, actionable error instead of a silent
ImportError.
"""

from __future__ import annotations

EXIT_FATAL = 2


def run_ui(*args: object, **kwargs: object) -> int:
    """The Tkinter desktop shell is no longer maintained.

    Use the Flutter Desktop client under `clients/flutter_desktop` instead.
    """
    import sys

    print(
        "error: the Tkinter desktop shell has been removed; "
        "use the Flutter Desktop client (clients/flutter_desktop) as the sole UI client",
        file=sys.stderr,
    )
    return EXIT_FATAL
