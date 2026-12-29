"""Nonblocking local transport. Only the dedicated child owns the probe alarm."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time

from simorb.telemetry import FRAME_LIMIT, parse_snapshot


class LocalProbe:
    """One outstanding tick, bounded nonblocking reads and no shell or network."""

    def __init__(self):
        if sys.platform != "linux" or os.geteuid() == 0:
            raise PermissionError("Local monitoring requires an ordinary Linux user")
        if getattr(sys, "frozen", False):
            command = [sys.executable, "--_local-probe"]
        else:
            command = [sys.executable, "-IBSu", str(Path(__file__).with_name("probe.py"))]
        self.proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0, close_fds=True,
        )
        self.pending = bytearray()
        self.heartbeat = time.monotonic() + 8
        self.deadline = time.monotonic() + 12
        try:
            os.set_blocking(self.proc.stdout.fileno(), False)
        except Exception:
            self.close()
            raise

    def request(self):
        if self.deadline is None:
            self.proc.stdin.write(b"\n")
            self.deadline = time.monotonic() + 12

    def receive(self):
        if self.deadline is None:
            if time.monotonic() >= self.heartbeat:
                self.proc.stdin.write(b"ping\n")
                self.heartbeat = time.monotonic() + 8
            return None
        if time.monotonic() >= self.deadline:
            raise TimeoutError
        try:
            chunk = os.read(self.proc.stdout.fileno(), FRAME_LIMIT + 1 - len(self.pending))
        except BlockingIOError:
            return None
        if not chunk:
            raise EOFError
        self.pending.extend(chunk)
        if len(self.pending) > FRAME_LIMIT:
            raise ValueError("Oversize frame")
        if b"\n" not in self.pending:
            return None
        if self.pending.count(b"\n") != 1 or not self.pending.endswith(b"\n"):
            raise ValueError("Invalid frame")
        raw = self.pending.decode("utf-8")
        self.pending.clear()
        self.deadline = None
        self.heartbeat = time.monotonic() + 8
        return parse_snapshot(raw, expected_uid=os.getuid())

    def close(self):
        self.proc.stdin.close()
        self.proc.stdout.close()
        try:
            self.proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=1.5)
