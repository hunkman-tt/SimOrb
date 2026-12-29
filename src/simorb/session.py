"""Linux source selection. Exactly one live transport per desktop session."""
from __future__ import annotations

from collections import deque
from enum import Enum
import subprocess
import time

from simorb.config import AppConfig, RuntimeCredentials
from simorb.demo_provider import build_demo_snapshot
from simorb.local import LocalProbe
from simorb.telemetry import ServerSnapshot


def SSHMetricsCollector(*args):
    """Load the SSH stack only when an SSH profile is actually selected."""
    from simorb.collector import SSHMetricsCollector as Collector
    return Collector(*args)


class Source(Enum):
    LOCAL = "local"
    SSH = "ssh"
    DEMO = "demo"


class Session:
    """UI-thread control and nonblocking delivery, including stale-frame isolation."""

    def __init__(self, cfg: AppConfig, credentials: RuntimeCredentials, demo_mode="eda"):
        self.cfg = cfg
        self.credentials = credentials
        self.demo_mode = demo_mode
        self.source = Source.LOCAL
        self.local = None
        self.remote = None
        self.frames = deque(maxlen=1)
        self.paused = True
        self.failed = False
        self.next_read = 0.0
        self.tick = 0

    def stop(self):
        self.paused = True
        # The SSH callback owns the previous deque. A late frame cannot cross sources.
        self.frames = deque(maxlen=1)
        if self.remote is not None:
            self.remote.stop()
            if self.remote.is_running():
                return False
            self.remote = None
        if self.local is not None:
            self.local.close()
            self.local = None
        return True

    def activate(self, source: Source, profile_name=None):
        if not isinstance(source, Source):
            raise ValueError("Unknown source")
        if not self.stop():
            raise TimeoutError("Previous SSH session is still closing")
        if source is Source.SSH:
            if profile_name is not None and not self.cfg.set_active_profile(profile_name):
                raise ValueError("Unknown profile")
            if not self.cfg.has_valid_profile():
                raise ValueError("Incomplete profile")
            self.remote = SSHMetricsCollector(self.cfg, self.frames.append, self.credentials)
            self.remote.start()
        self.source = source
        self.next_read = 0.0
        self.paused = self.failed = False
        self.tick = 0

    def set_interval(self, seconds):
        self.cfg.refresh_interval = max(0.5, min(float(seconds), 30.0))
        if self.remote:
            self.remote.set_interval(self.cfg.refresh_interval)
        self.next_read = 0.0

    def refresh(self):
        if self.paused or self.failed:
            self.activate(self.source)
        elif self.remote:
            self.remote.trigger_refresh()
        else:
            self.next_read = 0.0

    def poll(self):
        if self.paused or self.failed:
            return None
        if self.source is Source.SSH:
            if not self.frames:
                return None
            snap = self.frames.popleft()
            if snap.connected:
                snap.hostname = "SSH · " + self.cfg.get_active_profile().display_name()[:22]
                snap.host = ""
                snap.batch_eta_s = None
            return snap
        now = time.monotonic()
        if self.source is Source.DEMO:
            if now < self.next_read:
                return None
            snap = build_demo_snapshot(self.demo_mode, tick=self.tick)
            self.tick += 1
            snap.hostname, snap.host = "SimOrb  ·  Linux", ""
            snap.cpu_model, snap.username = "Linux  ·  X11", "示例"
            snap.batch_eta_s = None
        else:
            try:
                if self.local is None:
                    self.local = LocalProbe()
                if now >= self.next_read:
                    self.local.request()
                snap = self.local.receive()
            except (OSError, EOFError, ValueError, subprocess.SubprocessError):
                self.stop()
                self.failed = True
                return ServerSnapshot(status_text="采集失败", error_text="本机采集失败，请点击刷新重试")
            if snap is None:
                return None
            snap.hostname, snap.cpu_model = "SimOrb  ·  本机", "Local Linux"
            snap.batch_eta_s = None
        self.next_read = now + self.cfg.refresh_interval
        return snap
