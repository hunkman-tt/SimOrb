"""Offline validation on a dedicated, non-root Linux X11 test desktop."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

# This fixture is a separate short-lived process. The application only reads it.
FIXTURE = """
import sys
with open('spectre.out', 'rb') as stream:
    with open('/proc/self/comm', 'w') as label:
        label.write('spectre')
    print('ready', flush=True)
    sys.stdin.read(1)
"""


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def run_check(executable, folder):
    path = folder / "spectre.out"
    path.write_text("    tran: time = 10.26 ms    (27.1 %), step = 11.76 ps    (31.1 n%)\n")
    before = path.stat()
    digest = hashlib.sha256(path.read_bytes()).digest()
    with subprocess.Popen(
        [sys.executable, "-IBS", "-c", FIXTURE], cwd=folder,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE,
    ) as fixture:
        try:
            require(fixture.stdout.readline() == b"ready\n", "Fixture not ready")
            env = dict(os.environ, HOME=str(folder), SIMORB_DATA_DIR=str(folder / "private"),
                       PYTHONHOME="/missing",
                       PYTHONPATH="/missing", TCL_LIBRARY="/missing", TK_LIBRARY="/missing",
                       LD_LIBRARY_PATH="/missing", PATH="/usr/bin:/bin")
            if "XAUTHORITY" not in env:
                env["XAUTHORITY"] = str(Path.home() / ".Xauthority")
            hidden = dict(env, DISPLAY="")
            headless = subprocess.run([executable, "--check"], env=hidden, cwd=folder,
                                      capture_output=True, timeout=15)
            require(headless.returncode == 3 and b"DISPLAY" in headless.stderr,
                    "Expected a clear no-display exit")
            result = subprocess.run([executable, "--check", "--expect-analog"], cwd=folder,
                                    env=env, capture_output=True, timeout=40)
            require(result.returncode == 0, "Portable check failed")
            report = json.loads(result.stdout)
            for flag in ("frozen", "non_root", "probe_eof", "orb_and_card",
                         "spectre_fixture_checked"):
                require(report.get(flag) is True, "Failed check: " + flag)
            require(report["window_system"] == "x11" and report["local_samples"] == 2,
                    "Expected two X11 samples")
            require(hashlib.sha256(path.read_bytes()).digest() == digest and
                    path.stat().st_mtime_ns == before.st_mtime_ns, "Fixture was modified")
            require(not (folder / "private").exists(), "Unexpected settings")
            print(json.dumps(report, sort_keys=True))
        finally:
            fixture.stdin.close()
            try:
                fixture.wait(timeout=3)
            except subprocess.TimeoutExpired:
                fixture.kill()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("executable", type=Path)
    args = parser.parse_args()
    require(sys.platform == "linux" and os.geteuid() != 0, "Use an ordinary Linux account")
    with tempfile.TemporaryDirectory(prefix="simorb-test-") as temp:
        run_check(args.executable.resolve(strict=True), Path(temp))
