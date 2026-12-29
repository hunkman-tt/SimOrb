"""Linux-only feasibility harness. Deliberately outside the Windows application."""
from __future__ import annotations

import argparse
from collections import deque
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import tkinter as tk

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from PIL import Image, ImageFont, ImageTk
from simorb.collector import REMOTE_PROBE_PY, SSHMetricsCollector, ServerSnapshot
from simorb.config import AppConfig, ServerProfile
from simorb.demo_provider import build_demo_history, build_demo_snapshot
from simorb.renderer import TelemetryRenderer

FRAME_LIMIT = 65536
PERIOD = 2
FONT = "NotoSansCJKsc-Regular.otf"


class LocalProbe:
    """One outstanding tick, bounded nonblocking reads and no shell or network."""

    def __init__(self):
        # Only reuse the v1 frame decoder. Never start its SSH thread.
        self.decoder = SSHMetricsCollector(AppConfig(), lambda _: None)
        self.profile = ServerProfile(name="本机")
        command = [sys.executable]
        if not getattr(sys, "frozen", False):
            command += ["-I", "-B", str(Path(__file__).resolve())]
        self.proc = subprocess.Popen(
            command + ["--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0, close_fds=True,
        )
        self.pending = bytearray()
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
        snap = self.decoder._parse_line(self.profile, raw, 0.0)
        # No host, hardware, project names or unverified batch ETA on the M0 card.
        snap.hostname = "SimOrb  ·  本机"
        snap.cpu_model = "Linux  ·  M0"
        snap.batch_eta_s = None
        for index, job in enumerate(snap.sim_jobs, 1):
            if job.kind == "eda":
                job.name = f"{job.comm}  #{index}"
        return snap

    def close(self):
        self.proc.stdin.close()
        self.proc.stdout.close()
        try:
            self.proc.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=1.5)


def font_path():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "resources" / FONT
    return Path(os.environ.get("SIMORB_M0_RESOURCES", "")) / FONT


def make_renderer():
    font = str(font_path().resolve(strict=True))
    face = ImageFont.truetype(font, 18)
    if face.getname()[0] != "Noto Sans CJK SC":
        raise ValueError("Unexpected font")
    renderer = TelemetryRenderer()
    # Keep the legacy Windows font lookup unchanged during M0.
    renderer.fonts._regular = renderer.fonts._medium = renderer.fonts._bold = font
    return renderer


def present(root, image):
    # An opaque backing also works on X servers without a compositor.
    matte = Image.new("RGB", image.size, "#edf2f8")
    matte.paste(image, mask=image.getchannel("A"))
    return ImageTk.PhotoImage(matte, master=root)


def check(root, renderer, expect_analog):
    """Exercise the same two primitives used by the interactive window."""
    root.withdraw()
    probe = LocalProbe()
    try:
        samples = []
        for _ in range(2):
            probe.request()
            while (snap := probe.receive()) is None:
                time.sleep(0.02)
            samples.append(snap)
            if len(samples) == 1:
                time.sleep(0.25)
        if expect_analog and not all(
            any(job.stage in {"tran_init", "tran"} and job.pct == 27.1
                and job.sim_time_str and job.step_str for job in sample.sim_jobs)
            for sample in samples
        ):
            raise ValueError("Synthetic analog fixture missing")
        for result in (
            renderer.render_orb(snap, False, False, False),
            renderer.render_detail(snap, deque(), deque(), PERIOD, False, False),
        ):
            photo = present(root, result.image)
            if (photo.width(), photo.height()) != result.image.size:
                raise ValueError("Photo dimensions")
    finally:
        probe.close()
    if probe.proc.returncode != 0:
        raise RuntimeError("Probe did not exit cleanly")
    print(json.dumps({
        "frozen": bool(getattr(sys, "frozen", False)), "non_root": os.geteuid() != 0,
        "window_system": root.tk.call("tk", "windowingsystem"),
        "tk": str(root.tk.call("package", "provide", "Tk")),
        "screen": [root.winfo_screenwidth(), root.winfo_screenheight()],
        "local_samples": len(samples), "probe_eof": True,
        "spectre_fixture_checked": expect_analog, "orb_and_card": True,
    }))


class Desktop:
    def __init__(self, root, renderer, demo):
        self.root, self.renderer, self.demo = root, renderer, demo
        self.probe = None
        self.interval = PERIOD
        self.expanded = False
        self.tick = 0
        self.next_read = 0.0
        self.failed = False
        self.snap = ServerSnapshot(status_text="采集中")
        histories = build_demo_history() if demo else ([], [])
        self.total, self.mine = (deque(points, maxlen=60) for points in histories)
        self.panel = tk.Label(root, bd=0, highlightthickness=0)
        self.panel.pack()
        self.anchor = None
        self.dragged = False
        self.panel.bind("<ButtonPress-1>", self.press)
        self.panel.bind("<B1-Motion>", self.drag)
        self.panel.bind("<ButtonRelease-1>", self.click)
        self.panel.bind("<Button-3>", self.menu)
        self.popup = tk.Menu(root, tearoff=False)
        for seconds in (1, 2, 5):
            self.popup.add_command(label=f"Refresh: {seconds}s",
                                   command=lambda s=seconds: self.refresh(s))
        self.popup.add_separator()
        self.popup.add_command(label="Exit", command=root.quit)
        root.bind("<Escape>", lambda _: root.quit())
        root.protocol("WM_DELETE_WINDOW", root.quit)
        root.title("SimOrb Linux M0" + (" - Demo" if demo else " - Local"))
        root.resizable(False, False)
        root.geometry("+48+48")
        self.draw()
        root.after(0, self.poll)

    def draw(self):
        if self.expanded:
            result = self.renderer.render_detail(
                self.snap, self.total, self.mine, self.interval, False, False,
            )
        else:
            result = self.renderer.render_orb(self.snap, False, False, False)
        photo = present(self.root, result.image)
        self.panel.configure(image=photo)
        self.photo = photo
        self.boxes = result.hitboxes
        x = max(0, min(self.root.winfo_x(), self.root.winfo_screenwidth() - photo.width()))
        y = max(0, min(self.root.winfo_y(), self.root.winfo_screenheight() - photo.height()))
        if self.root.winfo_ismapped():
            self.root.geometry(f"+{x}+{y}")

    def press(self, event):
        # A bare Xvnc session may have no window manager to set keyboard focus.
        self.root.focus_force()
        self.anchor = event.x_root, event.y_root, self.root.winfo_x(), self.root.winfo_y()
        self.dragged = False

    def drag(self, event):
        if self.anchor is None:
            return
        x0, y0, left, top = self.anchor
        dx, dy = event.x_root - x0, event.y_root - y0
        if not self.dragged and abs(dx) + abs(dy) < 4:
            return
        self.dragged = True
        x = max(0, min(left + dx, self.root.winfo_screenwidth() - self.photo.width()))
        y = max(0, min(top + dy, self.root.winfo_screenheight() - self.photo.height()))
        self.root.geometry(f"+{x}+{y}")

    def click(self, event):
        self.anchor = None
        if self.dragged:
            return
        if not self.expanded:
            self.expanded = True
            self.draw()
            return
        for key, (x0, y0, x1, y1) in self.boxes.items():
            if x0 <= event.x <= x1 and y0 <= event.y <= y1:
                if key == "collapse":
                    self.expanded = False
                    self.draw()
                elif key == "refresh":
                    self.refresh()
                elif key == "settings":
                    self.menu(event)
                break

    def menu(self, event):
        self.popup.tk_popup(event.x_root, event.y_root)

    def refresh(self, seconds=None):
        if seconds is not None:
            self.interval = seconds
        self.next_read = 0.0
        self.failed = False

    def poll(self):
        now = time.monotonic()
        sample = None
        if not self.failed:
            try:
                if self.demo:
                    if now >= self.next_read:
                        sample = build_demo_snapshot(tick=self.tick)
                        sample.hostname, sample.host = "SimOrb  ·  Linux M0", ""
                        sample.cpu_model, sample.username = "Linux  ·  X11", "示例"
                        sample.batch_eta_s = None
                        for index, job in enumerate(sample.sim_jobs, 1):
                            job.name = f"Spectre  #{index}"
                        self.tick += 1
                else:
                    if self.probe is None:
                        self.probe = LocalProbe()
                    if now >= self.next_read:
                        self.probe.request()
                    sample = self.probe.receive()
            except (OSError, EOFError, ValueError, subprocess.SubprocessError):
                self.close()
                self.failed = True
                self.expanded = True
                self.snap = ServerSnapshot(status_text="采集失败", error_text="本机采集失败，请点击刷新重试")
                self.draw()
        if sample is not None:
            self.snap = sample
            self.total.append(sample.total_pct)
            self.mine.append(sample.my_pct)
            self.next_read = now + self.interval
            self.draw()
        self.root.after(80 if self.probe and self.probe.deadline else 250, self.poll)

    def close(self):
        if self.probe is not None:
            self.probe.close()
            self.probe = None


def main():
    parser = argparse.ArgumentParser(description="SimOrb Linux M0 (local only)")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--demo", action="store_true")
    modes.add_argument("--check", action="store_true")
    modes.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--expect-analog", action="store_true", help="Require the isolated test fixture")
    args = parser.parse_args()
    if sys.platform != "linux" or os.geteuid() == 0:
        print("Linux M0 requires a non-root Linux session.", file=sys.stderr)
        return 2
    if args.worker:
        signal.alarm(25)
        os.environ["SIMORB_EDA_PLUGIN"] = "1"
        exec(REMOTE_PROBE_PY, {})  # Same fixed, audited source as the SSH probe.
        return 0
    if args.expect_analog and not args.check:
        parser.error("--expect-analog requires --check")
    try:
        root = tk.Tk()
    except tk.TclError:
        print("Cannot open Tk. Check DISPLAY and X11/VNC access.", file=sys.stderr)
        return 3
    try:
        renderer = make_renderer()
        if args.check:
            check(root, renderer, args.expect_analog)
        else:
            app = Desktop(root, renderer, args.demo)
            try:
                root.mainloop()
            finally:
                app.close()
    finally:
        root.destroy()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(f"Linux M0 failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
