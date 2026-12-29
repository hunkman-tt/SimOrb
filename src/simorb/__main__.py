"""Module entry point for ``python -m simorb``."""

from __future__ import annotations

from simorb.main import cli_main

if __name__ == "__main__":
    raise SystemExit(cli_main())
