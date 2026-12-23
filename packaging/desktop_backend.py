"""Frozen, Python-installation-independent ScribeForge CLI entry point."""

from multiprocessing import freeze_support

from scribeforge.cli import main
from scribeforge.utf8_stdio import configure_utf8_stdio

if __name__ == "__main__":
    freeze_support()
    configure_utf8_stdio()
    raise SystemExit(main())
