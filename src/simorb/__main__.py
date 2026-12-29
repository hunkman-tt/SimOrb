"""Module entry point for ``python -m simorb``."""

from __future__ import annotations

import sys

if __name__ == "__main__":
    # The frozen local worker only needs the standard library and the probe.
    if sys.platform == "linux" and sys.argv[1:] == ["--_local-probe"]:
        from simorb.probe import run_local_worker
        raise SystemExit(run_local_worker())
    from simorb.main import cli_main
    raise SystemExit(cli_main())
