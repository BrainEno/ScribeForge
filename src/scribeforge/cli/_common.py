"""Shared CLI infrastructure extracted from the God module (F-001).

Holds the store layout, exit codes and tiny helpers that many subcommand
handlers depend on, so domain modules can import them without pulling in the
entire command dispatcher.
"""

from __future__ import annotations

from pathlib import Path

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_FATAL = 2
EXIT_CANCELLED = 130
_CANCEL_CONTROL_SCHEMA_VERSION = 1


__all__ = [
    "EXIT_CANCELLED",
    "EXIT_FATAL",
    "EXIT_OK",
    "EXIT_PARTIAL",
    "_CANCEL_CONTROL_SCHEMA_VERSION",
    "StoreLayout",
    "default_store_dir",
]


class StoreLayout:
    """On-disk layout of a single-book project store."""

    def __init__(self, root: Path) -> None:
        self.root = root

    @property
    def db_path(self) -> Path:
        return self.root / "project.sqlite3"

    @property
    def assets_dir(self) -> Path:
        return self.root / "assets"

    @property
    def crops_dir(self) -> Path:
        return self.root / "crops"


def default_store_dir(book: Path) -> Path:
    return book.parent / f"{book.stem}.scribeforge"
