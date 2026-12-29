"""X11 desktop for Linux. The default local session never opens SSH."""
from __future__ import annotations

from collections import deque
import json
import os
from pathlib import Path
import sys
import time
import tkinter as tk
from tkinter import messagebox

from PIL import Image

from simorb.config import RuntimeCredentials, get_user_fonts_dir, load_config, save_config
from simorb.demo_provider import build_demo_history
from simorb.linux_layout import card_position, nearest, remember, restore
from simorb.linux_windows import Windows, display_info, present
from simorb.renderer import TelemetryRenderer
from simorb.session import Session, Source
from simorb.telemetry import ServerSnapshot

FONT = "NotoSansCJKsc-Regular.otf"
MENU_FONT = ("Noto Sans CJK SC", 10)


def desktop_font():
    if getattr(sys, "frozen", False):
        resources = Path(sys._MEIPASS) / "resources"
        # Tk uses Fontconfig independently from Pillow. No system font installation.
        os.environ["FONTCONFIG_FILE"] = str(resources / "fonts.conf")
        return (resources / FONT).resolve(strict=True)
    candidates = (
        get_user_fonts_dir() / FONT,
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
        Path("/usr/share/fonts/google-noto-cjk") / FONT,
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    )
    return next((p for p in candidates if p.is_file()), None)


def check(root, renderer, session, expect_analog):
    """Use the real transport and display. Return only non-identifying evidence."""
    root.withdraw()
    samples = []
    end = time.monotonic() + 30
    while len(samples) < 2:
        if time.monotonic() >= end:
            raise TimeoutError
        snap = session.poll()
        if snap is None:
            time.sleep(0.03)
            continue
        if not snap.connected:
            if snap.error_text:
                print(snap.error_text, file=sys.stderr)
                return 1
            continue
        samples.append(snap)
    worker = session.local
    if not session.stop() or (worker and worker.proc.returncode != 0):
        raise RuntimeError("Probe did not exit cleanly")
    if expect_analog and not all(
        any(job.stage in {"tran_init", "tran"} and job.pct == 27.1
            and job.sim_time_str and job.step_str for job in sample.sim_jobs)
        for sample in samples
    ):
        raise ValueError("Synthetic analog fixture missing")
    for result in (
        renderer.render_orb(snap, False, False, False),
        renderer.render_detail(snap, deque(), deque(), 0.5, False, False),
    ):
        photo = present(root, result.image)
        if (photo.width(), photo.height()) != result.image.size:
            raise ValueError("Photo dimensions")
    print(json.dumps({
        "frozen": bool(getattr(sys, "frozen", False)), "non_root": os.geteuid() != 0,
        "window_system": root.tk.call("tk", "windowingsystem"),
        "tk": str(root.tk.call("package", "provide", "Tk")),
        "screen": [root.winfo_screenwidth(), root.winfo_screenheight()],
        "source": session.source.value, "samples": len(samples),
        "local_samples": len(samples) if worker else 0,
        "probe_eof": True if worker else None,
        "spectre_fixture_checked": expect_analog, "orb_and_card": True,
        **display_info(),
    }))
    return 0


class Desktop:
    def __init__(self, root, renderer, session):
        self.root, self.renderer, self.session = root, renderer, session
        self.expanded = self.pinned = self.hidden = self.in_settings = False
        self.over, self.hover_btn = set(), ""
        self.popup = self.anchor = self.hover_timer = None
        self.dragged = False
        self.orb_size = renderer.orb_size()
        self.windows = Windows(self)
        self.restore()
        self.reset()
        self.windows.watch()
        root.after(0, self.poll)

    def restore(self):
        self.pos = restore(self.session.cfg, self.windows.screens, self.orb_size)

    def reset_position(self):
        cfg = self.session.cfg
        cfg.linux_anchor = cfg.pos_x = cfg.pos_y = None
        self.restore()
        self.persist()
        self.reveal()

    def reset(self):
        mode = self.session.source
        self.snap = ServerSnapshot(status_text="采集中")
        histories = build_demo_history(self.session.demo_mode) if mode is Source.DEMO else ([], [])
        self.total, self.mine = (deque(points, maxlen=self.session.cfg.history_points) for points in histories)
        self.draw()

    def position(self):
        self.windows.orb.move(self.pos)
        if self.expanded:
            screen = nearest(self.windows.screens, self.pos, self.orb_size)
            self.windows.detail.move(card_position(screen, self.pos, self.orb_size, self.windows.detail.size))
        self.windows.flush()

    def draw(self):
        if self.hidden:
            return
        cfg = self.session.cfg
        paused = self.session.paused and not self.session.failed
        w = self.windows
        result = self.renderer.render_orb(self.snap, self.expanded, paused, "orb" in self.over)
        w.orb.move(self.pos)
        w.orb.paint(result.image, cfg.opacity)
        if self.expanded:
            result = self.renderer.render_detail(
                self.snap, self.total, self.mine, cfg.refresh_interval,
                self.pinned, paused, self.hover_btn, cfg.hover_expand,
            )
            screen = nearest(w.screens, self.pos, self.orb_size)
            img = result.image
            width, height = img.size
            img.thumbnail((screen.width, screen.height), Image.Resampling.LANCZOS)
            self.scale = (width / img.width, height / img.height)
            self.boxes = result.hitboxes
            w.detail.move(card_position(screen, self.pos, self.orb_size, img.size))
            w.detail.paint(img, cfg.opacity)
        else:
            w.detail.hide()
            self.over.discard("detail")
            self.hover_btn = ""
        w.flush()

    def reveal(self, toggle=False):
        self.hidden = False
        if toggle:
            self.expanded = self.pinned = not self.expanded
        self.draw()
        self.windows.lift()
        self.windows.flush()

    def hide(self):
        if not self.windows.docked:
            return
        self.cancel_hover()
        self.over.clear()
        self.hidden = True
        self.expanded = self.pinned = False
        self.windows.detail.hide()
        self.windows.orb.hide()
        self.windows.flush()

    def hit(self, event):
        x, y = event.x * self.scale[0], event.y * self.scale[1]
        return next((key for key, (x0, y0, x1, y1) in self.boxes.items()
                     if x0 <= x <= x1 and y0 <= y <= y1), "")

    def cancel_hover(self):
        if self.hover_timer is not None:
            self.root.after_cancel(self.hover_timer)
            self.hover_timer = None

    def hover(self):
        self.cancel_hover()
        if self.hidden or self.anchor or not self.session.cfg.hover_expand:
            return
        if "orb" in self.over and not self.expanded:
            self.hover_timer = self.root.after(360, self.auto_expand)
        elif not self.over and self.expanded and not self.pinned:
            self.hover_timer = self.root.after(260, self.auto_collapse)

    def auto_expand(self):
        self.hover_timer = None
        if "orb" in self.over and not self.in_settings and not self.menu_visible():
            self.expanded = True
            self.draw()

    def auto_collapse(self):
        self.hover_timer = None
        if self.menu_visible() or self.in_settings:
            self.hover()
        elif not self.pinned and not self.over:
            self.expanded = False
            self.draw()

    def event(self, name, kind, event):
        if self.hidden or self.in_settings or (name == "detail" and not self.expanded):
            return
        if kind in (7, 8):
            if kind == 7:
                self.over.add(name)
            else:
                self.over.discard(name)
                if name == "detail":
                    self.hover_btn = ""
            self.hover()
            if not self.anchor:
                self.draw()
        elif kind == 4 and event.num == 1:
            self.cancel_hover()
            self.anchor = (event.x_root, event.y_root, *self.pos)
            self.dragged = False
        elif kind == 6 and self.anchor:
            x0, y0, ox, oy = self.anchor
            dx, dy = event.x_root - x0, event.y_root - y0
            if self.dragged or abs(dx) + abs(dy) >= 4:
                self.dragged = True
                self.pos = ox + dx, oy + dy
                self.position()
        elif kind == 6 and name == "detail":
            key = self.hit(event)
            if key != self.hover_btn:
                self.hover_btn = key
                self.draw()
        elif kind == 5 and event.num == 3:
            self.menu(event.x_root, event.y_root)
        elif kind == 5 and event.num == 1 and self.anchor:
            self.anchor = None
            if self.dragged:
                cfg = self.session.cfg
                screen = nearest(self.windows.screens, self.pos, self.orb_size)
                self.pos = screen.clamp(self.pos, self.orb_size, cfg.snap_distance)
                remember(cfg, screen, self.pos, self.orb_size)
                self.draw()
                self.persist()
            elif name == "orb":
                self.reveal(toggle=True)
            else:
                key = self.hit(event)
                if key == "collapse":
                    self.expanded = self.pinned = False
                elif key == "pin":
                    self.pinned = not self.pinned
                elif key == "refresh":
                    self.refresh()
                elif key == "settings":
                    self.settings()
                self.draw()
            if not self.over:
                self.hover()

    def menu_visible(self):
        return self.popup and self.popup.winfo_ismapped()

    def menu(self, x, y):
        if self.popup is not None:
            self.popup.destroy()
        style = dict(tearoff=False, font=MENU_FONT, bg="#ffffff", fg="#122139",
                     activebackground="#eaf2ff", activeforeground="#1954c7",
                     activeborderwidth=0, relief=tk.SOLID, bd=1)
        menu = self.popup = tk.Menu(self.root, **style)
        cfg = self.session.cfg
        self.selection = tk.StringVar(self.root, self.session.source.value)
        menu.add_radiobutton(label="本机监控", value="local", variable=self.selection,
                             command=lambda: self.switch(Source.LOCAL))
        for profile in cfg.profiles:
            if not profile.is_configured():
                continue
            selected = profile.name == cfg.active_profile and self.session.source is Source.SSH
            menu.add_command(label=("● " if selected else "") + "SSH · " + profile.name[:30],
                             command=lambda name=profile.name: self.switch(Source.SSH, name))
        menu.add_command(label="SSH 连接设置…", command=self.settings)
        menu.add_radiobutton(label="离线演示", value="demo", variable=self.selection,
                             command=lambda: self.switch(Source.DEMO))
        menu.add_separator()
        if self.windows.docked:
            menu.add_command(label="显示悬浮球" if self.hidden else "隐藏到托盘",
                             command=self.reveal if self.hidden else self.hide)
        menu.add_command(label="收起详情" if self.expanded else "展开详情",
                         command=lambda: self.reveal(toggle=True))
        menu.add_command(label="立即刷新", command=self.refresh)
        if self.session.source is Source.SSH:
            menu.add_command(label="重新连接服务器", command=lambda: self.switch(Source.SSH))
        menu.add_command(label="继续采集" if self.session.paused else "暂停采集", command=self.pause)
        self.rate = tk.DoubleVar(self.root, cfg.refresh_interval)
        self.opacity = tk.DoubleVar(self.root, cfg.opacity)
        self.topmost = tk.BooleanVar(self.root, cfg.topmost)
        self.hover_expand = tk.BooleanVar(self.root, cfg.hover_expand)
        rates = tk.Menu(menu, **style)
        for seconds in (1, 2, 3, 5, 10, 30):
            rates.add_radiobutton(label=f"{seconds} 秒", variable=self.rate, value=seconds,
                                  command=self.preference)
        menu.add_cascade(label="刷新间隔", menu=rates)
        if self.windows.mode == "argb":
            levels = tk.Menu(menu, **style)
            for value in (75, 88, 96, 100):
                levels.add_radiobutton(label=f"{value}%", variable=self.opacity, value=value / 100,
                                       command=self.preference)
            menu.add_cascade(label="窗口透明度", menu=levels)
        menu.add_checkbutton(label="始终置顶", variable=self.topmost, command=self.preference)
        menu.add_checkbutton(label="悬停自动展开详情", variable=self.hover_expand, command=self.preference)
        menu.add_command(label="重置悬浮球到右上角", command=self.reset_position)
        menu.add_separator()
        menu.add_command(label="退出 SimOrb", command=self.root.quit)
        menu.tk_popup(x, y)

    def persist(self):
        try:
            save_config(self.session.cfg)
        except OSError:
            messagebox.showwarning("SimOrb", "配置目录不可写，本次修改仅在当前会话生效。", parent=self.root)

    def preference(self):
        cfg = self.session.cfg
        if cfg.refresh_interval != self.rate.get():
            self.session.set_interval(self.rate.get())
        cfg.topmost = self.topmost.get()
        cfg.hover_expand = self.hover_expand.get()
        cfg.opacity = self.opacity.get()
        self.cancel_hover()
        if not cfg.hover_expand:
            self.pinned = self.expanded
        self.persist()
        self.draw()
        self.hover()

    def switch(self, source, profile_name=None):
        try:
            self.session.activate(source, profile_name)
        except (ValueError, TimeoutError):
            messagebox.showwarning("SimOrb", "来源暂不可用，请检查配置或稍后重试。", parent=self.root)
            return
        if source is Source.SSH:
            self.persist()
        self.reset()

    def settings(self, startup=False):
        from simorb.settings_dialog import show_settings_dialog

        if self.in_settings:
            return
        s = self.session
        was_paused = s.paused
        if not s.stop():
            messagebox.showwarning("SimOrb", "正在关闭之前的连接，请稍后重试。", parent=self.root)
            return
        self.in_settings = True
        self.cancel_hover()
        self.over.clear()
        self.windows.orb.hide()
        self.windows.detail.hide()
        self.windows.flush()
        try:
            result = show_settings_dialog(self.root, s.cfg, s.credentials)
        finally:
            self.in_settings = False
            self.draw()
        if result.saved:
            s.credentials.clear()
            s.cfg, s.credentials = result.config, result.credentials
            self.switch(Source.SSH)
        elif result.enter_demo:
            self.switch(Source.DEMO)
        elif startup or not was_paused:
            self.switch(s.source)

    def pause(self):
        if self.session.paused:
            self.switch(self.session.source)
        else:
            self.session.stop()
            self.draw()

    def refresh(self):
        if self.session.paused:
            self.switch(self.session.source)
        elif self.session.source is Source.SSH and not self.snap.connected:
            self.session.remote.trigger_reconnect()
        else:
            self.session.refresh()

    def poll(self):
        if not self.in_settings:
            self.windows.refresh()
            sample = self.session.poll()
            if sample is not None:
                self.snap = sample
                if sample.connected:
                    self.total.append(sample.total_pct)
                    self.mine.append(sample.my_pct)
                elif sample.error_text:
                    self.expanded = self.pinned = True
                self.draw()
            # Large XCB image writes can read pending input into the library's
            # own queue. That input no longer makes the socket readable.
            self.windows.pump()
        # Keep the collapsed orb asleep between samples.
        delay = 100
        s = self.session
        if s.paused or self.in_settings:
            delay = 500
        elif s.source is not Source.SSH and s.next_read > time.monotonic():
            delay = max(10, min(500, int((s.next_read - time.monotonic()) * 1000)))
        if not self.in_settings and (self.expanded or self.anchor):
            delay = min(delay, 100)
        self.root.after(delay, self.poll)


def run(args):
    if os.geteuid() == 0:
        print("SimOrb requires an ordinary Linux account.", file=sys.stderr)
        return 2
    root = session = app = None
    try:
        cfg = load_config()
        if args.profile is not None and not cfg.set_active_profile(args.profile):
            print("Unknown SSH profile.", file=sys.stderr)
            return 2
        wants_ssh = args.ssh or args.profile is not None
        if wants_ssh and not args.config and not cfg.has_valid_profile():
            print("Configure an SSH profile with --config first.", file=sys.stderr)
            return 2
        font = desktop_font()
        try:
            root = tk.Tk()
        except tk.TclError:
            print("Cannot open Tk. Check DISPLAY, X11/VNC access and XKEYBOARD (XKB) support.", file=sys.stderr)
            return 3
        renderer = TelemetryRenderer(font_path=font)
        session = Session(cfg, RuntimeCredentials(), args.demo_mode)
        source = Source.DEMO if args.demo else Source.SSH if wants_ssh else Source.LOCAL
        if args.check:
            # Changing the interval on a running SSH worker also requests a tick.
            session.set_interval(0.5)
        if not args.config:
            session.activate(source)
        if args.check:
            return check(root, renderer, session, args.expect_analog)
        app = Desktop(root, renderer, session)
        if args.config:
            root.after(100, app.settings, True)
        root.mainloop()
        return 0
    except Exception as exc:
        print(f"SimOrb failed ({type(exc).__name__}).", file=sys.stderr)
        return 1
    finally:
        if app:
            app.windows.close()
        if session:
            session.stop()
            session.credentials.clear()
        if root:
            root.destroy()
