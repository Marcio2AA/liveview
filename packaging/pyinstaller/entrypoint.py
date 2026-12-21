"""Ponto de entrada usado pelo PyInstaller (Windows/macOS)."""

from __future__ import annotations

import sys

from liveview.app import main

if __name__ == "__main__":
    sys.exit(main())
