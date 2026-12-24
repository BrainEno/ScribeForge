"""Allow running the ScribeForge CLI via ``python -m scribeforge``."""

from __future__ import annotations

from scribeforge.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
