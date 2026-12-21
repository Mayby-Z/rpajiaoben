"""Root entry point for the integrated configurable order tool."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))


if __name__ == "__main__":
    # Packaged exe can be driven step-by-step from the command line; the
    # default (no args) stays the PyQt6 desktop UI.
    if any(arg == "--step-until" or arg.startswith("--step-until=") for arg in sys.argv[1:]):
        from src.cli import run_steps

        raise SystemExit(run_steps())
    from src.ui import main

    raise SystemExit(main())
