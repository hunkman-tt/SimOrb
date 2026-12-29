"""Main SimOrb Floating Orb & Frost Porcelain Detail Panel controller."""

from __future__ import annotations

import ctypes
import os
import socket
import sys
import threading
import tkinter as tk
from collections import deque
from pathlib import Path
from tkinter import messagebox
from typing import Dict, Optional, Tuple, Union

from simorb.collector import SSHMetricsCollector, ServerSnapshot
from simorb.config import (
    AppConfig,
    RuntimeCredentials,
    get_data_dir,
    get_icon_path,
    load_config,
    save_config,
)
from simorb.demo_provider import DemoMetricsCollector, build_demo_history, build_demo_snapshot
from simorb.icons import ensure_app_icon
from simorb.layered import (
    IS_WINDOWS,
    RECT,
    get_toplevel_hwnd,
    init_layered_toolwindow,
    move_layered_window,
    set_window_topmost,
    update_layered_image,
)
from simorb.renderer import TelemetryRenderer, batch_eta_summary
from simorb.settings_dialog import show_settings_dialog
from simorb.startup import (
    create_shortcut,
    get_desktop_shortcut_path,
    is_autostart_enabled,
    set_autostart,
)
from simorb.tray import SystemTrayIcon

user32 = ctypes.windll.user32 if IS_WINDOWS else None
SPI_GETWORKAREA = 0x0030


def get_primary_work_area() -> Tuple[int, int, int, int]:
    if not IS_WINDOWS or user32 is None:
        return 0, 0, 1920, 1040
    rect = RECT()
    if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


def get_virtual_screen_bounds() -> Tuple[int, int, int, int]:
    if not IS_WINDOWS or user32 is None:
        return 0, 0, 1920, 1080
    vx = user32.GetSystemMetrics(76)
    vy = user32.GetSystemMetrics(77)
    vw = user32.GetSystemMetrics(78)
    vh = user32.GetSystemMetrics(79)
    if vw <= 0 or vh <= 0:
        return get_primary_work_area()
    return vx, vy, vx + vw, vy + vh


class SimOrbApp:
    """Frost Porcelain Floating Orb (collapsed) + Expandable Telemetry Card + System Tray."""

    def __init__(
        self,
        wake_port_file: Optional[Path] = None,
        demo_mode: Optional[str] = None,
        open_config_on_start: bool = False,
        profile_name: Optional[str] = None,
    ) -> None:
        self.cfg: AppConfig = load_config()
        if profile_name:
            self.cfg.set_active_profile(profile_name)

        self._credentials = RuntimeCredentials()
        self._demo_mode: Optional[str] = demo_mode
        self._open_config_on_start = open_config_on_start
        self._should_exit_early = False

        self._icon_path = ensure_app_icon(get_icon_path(), force=False)

        if IS_WINDOWS:
            try:
                ctypes.windll.shcore.SetProcessDpiAwareness(2)
            except Exception:
                pass

        self.root = tk.Tk()
        self.root.title("SimOrb")
        self.root.overrideredirect(True)
        self.root.configure(bg="#F8FAFC")

        dpi = 96
        if IS_WINDOWS and user32 is not None:
            try:
                dpi = user32.GetDpiForSystem()
            except Exception:
                pass
        self.scale = max(1.0, dpi / 96.0)
        self.renderer = TelemetryRenderer(scale=self.scale)

        # First-run onboarding: prompt Settings Dialog cleanly if no valid profile is configured
        if self._demo_mode is None and (self._open_config_on_start or not self.cfg.has_valid_profile()):
            self.root.withdraw()
            res = show_settings_dialog(
                parent=self.root,
                cfg=self.cfg,
                credentials=self._credentials,
                icon_path=self._icon_path,
                first_run=not self.cfg.has_valid_profile(),
            )
            if res.enter_demo:
                self._demo_mode = "eda"
            elif res.saved:
                self.cfg = res.config
                self._credentials = res.credentials
                save_config(self.cfg)
            elif not self.cfg.has_valid_profile():
                self._should_exit_early = True
                try:
                    self.root.destroy()
                except Exception:
                    pass
                return
            self.root.deiconify()

        self._total_hist: deque = deque(maxlen=self.cfg.history_points)
        self._my_hist: deque = deque(maxlen=self.cfg.history_points)

        if self._demo_mode is not None:
            th, mh = build_demo_history(self._demo_mode, points=min(48, self.cfg.history_points))
            self._total_hist.extend(th)
            self._my_hist.extend(mh)
            self._snap = build_demo_snapshot(self._demo_mode, tick=0)
        else:
            active = self.cfg.get_active_profile()
            resolved = active.resolved() if active else None
            self._snap = ServerSnapshot(
                connected=False,
                status_text="连接中...",
                host=resolved.host if resolved else "",
                hostname=resolved.display_name() if resolved else "SimOrb",
                username=resolved.username if resolved else "",
            )

        self._orb_visible = True
        self._orb_hovered = False
        self._expanded = False
        self._pinned = False
        self._hover_open_after: Optional[str] = None
        self._hover_close_after: Optional[str] = None
        self._hover_btn = ""
        self._settings_open = False

        # Drag state
        self._dragging = False
        self._drag_moved = False
        self._drag_start_root = (0, 0)
        self._drag_start_win = (0, 0)

        # Orb surface widget (hit-test layer; actual pixels painted via UpdateLayeredWindow)
        ow, oh = self.renderer.orb_size()
        self.orb_frame = tk.Frame(self.root, width=ow, height=oh, bg="#F8FAFC", cursor="hand2")
        self.orb_frame.pack(fill=tk.BOTH, expand=True)
        self.orb_frame.pack_propagate(False)

        self.orb_frame.bind("<ButtonPress-1>", self._on_orb_press)
        self.orb_frame.bind("<B1-Motion>", self._on_orb_drag)
        self.orb_frame.bind("<ButtonRelease-1>", self._on_orb_release)
        self.orb_frame.bind("<ButtonRelease-3>", self._on_right_click)
        self.orb_frame.bind("<Enter>", self._on_orb_enter)
        self.orb_frame.bind("<Leave>", self._on_orb_leave)
        self.root.bind("<Escape>", lambda _e: self._collapse_detail(force=True))

        # Detail popup window
        self.detail_win = tk.Toplevel(self.root)
        self.detail_win.overrideredirect(True)
        self.detail_win.configure(bg="#F8FAFC")
        self.detail_win.withdraw()

        self._detail_hitboxes: Dict[str, Tuple[int, int, int, int]] = {}
        self._detail_size = (430, 440)
        self._detail_pos = (0, 0)
        self.detail_frame = tk.Frame(self.detail_win, bg="#F8FAFC")
        self.detail_frame.pack(fill=tk.BOTH, expand=True)
        self.detail_frame.bind("<Motion>", self._on_detail_motion)
        self.detail_frame.bind("<ButtonRelease-1>", self._on_detail_click)
        self.detail_frame.bind("<ButtonRelease-3>", self._on_right_click)
        self.detail_frame.bind("<Enter>", self._on_detail_enter)
        self.detail_frame.bind("<Leave>", self._on_detail_leave)
        self.detail_win.bind("<Escape>", lambda _e: self._collapse_detail(force=True))

        # Initialize real top-level HWNDs & initial position
        ox, oy = self._initial_position(ow, oh)
        self._orb_pos = (ox, oy)
        self.root.geometry(f"{ow}x{oh}+{ox}+{oy}")
        self.root.attributes("-topmost", self.cfg.topmost)
        self.root.update()
        self._orb_hwnd = get_toplevel_hwnd(self.root)
        init_layered_toolwindow(self._orb_hwnd, topmost=self.cfg.topmost)

        self.detail_win.attributes("-topmost", self.cfg.topmost)
        self.detail_win.update_idletasks()
        self._detail_hwnd = get_toplevel_hwnd(self.detail_win)
        init_layered_toolwindow(self._detail_hwnd, topmost=self.cfg.topmost)

        self._redraw_orb()
        self.root.after(150, self._ensure_orb_visible)

        # Single-instance wake listener
        self._closed = False
        self._wake_sock: Optional[socket.socket] = None
        self._wake_port_file = wake_port_file
        if wake_port_file is not None:
            self._start_wake_listener(wake_port_file)

        # Native Windows System Tray
        initial_tip = "SimOrb | 离线演示模式" if self._demo_mode else "SimOrb | 正在连接服务器..."
        self.tray = SystemTrayIcon(
            icon_path=self._icon_path,
            tooltip=initial_tip,
            on_left_click=lambda: self.root.after(0, self._on_tray_left_click),
            on_double_click=lambda: self.root.after(0, self._on_tray_double_click),
            on_right_click=lambda x, y: self.root.after(0, lambda: self._show_context_menu(x, y)),
        )
        self.tray.start()

        # Start collector (Demo or Live SSH)
        self.collector: Union[SSHMetricsCollector, DemoMetricsCollector]
        self._start_collector()

        # In Demo mode, expand the detail panel shortly after launch for instant visual delight
        if self._demo_mode is not None:
            self.root.after(260, lambda: self._expand_detail(pin=True))

        self.root.after(100, self._poll_queue)

    def _start_collector(self) -> None:
        # Bind callbacks to their own generation. A blocked UI only needs the latest frame.
        self._snap_queue = deque(maxlen=1)
        if self._demo_mode is not None:
            self.collector = DemoMetricsCollector(
                on_snapshot=self._snap_queue.append,
                mode=self._demo_mode,
                interval=self.cfg.refresh_interval,
            )
        else:
            self.collector = SSHMetricsCollector(
                cfg=self.cfg,
                on_snapshot=self._snap_queue.append,
                credentials=self._credentials,
            )
        self.collector.start()

    def _restart_collector(self) -> None:
        try:
            self.collector.stop()
        except Exception:
            pass
        self._total_hist.clear()
        self._my_hist.clear()
        if self._demo_mode is not None:
            th, mh = build_demo_history(self._demo_mode, points=min(48, self.cfg.history_points))
            self._total_hist.extend(th)
            self._my_hist.extend(mh)
            self._snap = build_demo_snapshot(self._demo_mode, tick=0)
        else:
            active = self.cfg.get_active_profile()
            resolved = active.resolved() if active else None
            self._snap = ServerSnapshot(
                connected=False,
                status_text="连接中...",
                host=resolved.host if resolved else "",
                hostname=resolved.display_name() if resolved else "SimOrb",
                username=resolved.username if resolved else "",
            )
        self._start_collector()
        self._redraw_orb()
        if self._expanded:
            self._redraw_detail()
        self._update_tray_tooltip()

    def run(self) -> None:
        if self._should_exit_early:
            return
        self.root.mainloop()

    def _ensure_orb_visible(self) -> None:
        if self._closed or not self._orb_visible:
            return
        self._orb_hwnd = get_toplevel_hwnd(self.root)
        init_layered_toolwindow(self._orb_hwnd, topmost=self.cfg.topmost)
        self._redraw_orb()

    # ---------- Single-instance wake socket ----------

    def _start_wake_listener(self, port_file: Path) -> None:
        try:
            port_file.parent.mkdir(parents=True, exist_ok=True)
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            port_file.write_text(str(port), encoding="utf-8")
            self._wake_sock = sock

            def _listen() -> None:
                while not self._closed:
                    try:
                        data, _ = sock.recvfrom(64)
                        if data.strip() == b"SHOW":
                            self.root.after(0, self._on_wake_from_shortcut)
                    except Exception:
                        break

            threading.Thread(target=_listen, name="simorb-wake", daemon=True).start()
        except Exception:
            pass

    # ---------- Positioning & Snapping ----------

    def _orb_shadow_pad(self) -> int:
        return (self.renderer.s(self.renderer.ORB_CANVAS) - self.renderer.s(self.renderer.ORB_DIAMETER)) // 2

    def _initial_position(self, ow: int, oh: int) -> Tuple[int, int]:
        wl, wt, wr, wb = get_primary_work_area()
        vx0, vy0, vx1, vy1 = get_virtual_screen_bounds()
        pad = self._orb_shadow_pad()
        diam = self.renderer.s(self.renderer.ORB_DIAMETER)
        if self.cfg.pos_x is not None and self.cfg.pos_y is not None:
            x = max(vx0 - pad, min(int(self.cfg.pos_x), vx1 - diam - pad))
            y = max(vy0 - pad, min(int(self.cfg.pos_y), vy1 - diam - pad))
            return x, y
        return max(wl - pad, wr - diam - 20 - pad), wt + 110 - pad

    def _snap_orb_position(self, x: int, y: int) -> Tuple[int, int]:
        wl, wt, wr, wb = get_primary_work_area()
        vx0, vy0, vx1, vy1 = get_virtual_screen_bounds()
        pad = self._orb_shadow_pad()
        diam = self.renderer.s(self.renderer.ORB_DIAMETER)
        snap = self.cfg.snap_distance
        margin = 10

        vis_l = x + pad
        vis_t = y + pad
        vis_r = vis_l + diam
        vis_b = vis_t + diam

        if abs(vis_l - wl) <= snap:
            vis_l = wl + margin
        elif abs(vis_r - wr) <= snap:
            vis_l = wr - diam - margin

        if abs(vis_t - wt) <= snap:
            vis_t = wt + margin
        elif abs(vis_b - wb) <= snap:
            vis_t = wb - diam - margin

        vis_l = max(vx0 + 2, min(vis_l, vx1 - diam - 2))
        vis_t = max(vy0 + 2, min(vis_t, vy1 - diam - 2))
        return vis_l - pad, vis_t - pad

    def _compute_detail_pos(self, dw: int, dh: int) -> Tuple[int, int]:
        wl, wt, wr, wb = get_primary_work_area()
        vx0, vy0, vx1, vy1 = get_virtual_screen_bounds()

        opad = self._orb_shadow_pad()
        diam = self.renderer.s(self.renderer.ORB_DIAMETER)
        dpad = self.renderer.s(self.renderer.DETAIL_SHADOW_PAD)
        card_w = dw - 2 * dpad
        card_h = dh - 2 * dpad

        ox, oy = self._orb_pos
        vis_l = ox + opad
        vis_t = oy + opad
        vis_r = vis_l + diam
        vis_b = vis_t + diam
        vis_cx = (vis_l + vis_r) // 2

        gap = 8
        if vis_b + gap + card_h <= wb:
            card_t = vis_b + gap
        elif vis_t - gap - card_h >= wt:
            card_t = vis_t - gap - card_h
        else:
            if wl <= vis_cx < wr and wt <= vis_t < wb:
                card_t = max(wt + 6, min(vis_b + gap, wb - card_h - 6))
            else:
                card_t = max(vy0 + 6, min(vis_b + gap, vy1 - card_h - 6))

        if vis_cx >= (wl + wr) // 2:
            card_l = vis_r - card_w
        else:
            card_l = vis_l

        card_l = max(vx0 + 6, min(card_l, vx1 - card_w - 6))
        return card_l - dpad, card_t - dpad

    # ---------- Rendering & Data Loop ----------

    def _poll_queue(self) -> None:
        if self._closed:
            return
        if self._snap_queue:
            snap = self._snap_queue.popleft()
            self._snap = snap
            if snap.connected:
                self._total_hist.append(snap.total_pct)
                self._my_hist.append(snap.my_pct)
            self._redraw_orb()
            if self._expanded:
                self._redraw_detail()
            self._update_tray_tooltip()

        self.root.after(120, self._poll_queue)

    def _redraw_orb(self) -> None:
        paused = self.collector.is_paused() if hasattr(self, "collector") else False
        res = self.renderer.render_orb(
            snap=self._snap,
            expanded=self._expanded,
            paused=paused,
            hovered=self._orb_hovered,
        )
        ox, oy = self._orb_pos
        update_layered_image(self._orb_hwnd, res.image, ox, oy, opacity=self.cfg.opacity)

    def _redraw_detail(self) -> None:
        _, top, _, bottom = get_primary_work_area()
        res = self.renderer.render_detail(
            snap=self._snap,
            total_hist=self._total_hist,
            my_hist=self._my_hist,
            refresh_sec=self.cfg.refresh_interval,
            pinned=self._pinned,
            paused=self.collector.is_paused(),
            hover_btn=self._hover_btn,
            show_pin_btn=self.cfg.hover_expand,
            max_height=bottom - top,
        )
        dw, dh = res.image.size
        dx, dy = self._compute_detail_pos(dw, dh)
        self._detail_size = (dw, dh)
        self._detail_pos = (dx, dy)
        self._detail_hitboxes = res.hitboxes

        self.detail_win.geometry(f"{dw}x{dh}+{dx}+{dy}")
        self.detail_win.update_idletasks()
        update_layered_image(
            self._detail_hwnd,
            res.image,
            dx,
            dy,
            opacity=min(1.0, self.cfg.opacity + 0.02),
        )

    def _update_tray_tooltip(self) -> None:
        s = self._snap
        prefix = "[演示] " if s.is_demo else ""
        if self.collector.is_paused():
            tip = f"{prefix}{s.hostname or s.host} | 监控已暂停"
        elif s.connected:
            sim_part = ""
            if s.jobs_mode == "eda" and s.spectre_cnt > 0:
                if s.batch_eta_s is not None:
                    scope, estimate = batch_eta_summary(s)
                    sim_part = f"\nSpectre×{s.spectre_cnt} | {scope} · {estimate}"
                else:
                    sim_part = f"\nSpectre×{s.spectre_cnt} 运行中"
            elif s.jobs_mode == "process" and s.total_sim_jobs > 0:
                sim_part = f"\n活跃进程×{s.total_sim_jobs}"
            tip = (
                f"{prefix}{s.hostname} ({s.host})\n"
                f"CPU {s.total_pct:.1f}% ({s.total_cores:.1f}/{s.logical_cpus}核) | "
                f"我 {s.my_cores:.1f}核 | 闲 {s.idle_cores:.1f}核{sim_part}"
            )
        else:
            tip = f"{prefix}{s.hostname or s.host or 'SimOrb'} | {s.status_text}"
        self.tray.update_tooltip(tip)

    # ---------- Orb Mouse Interactions ----------

    def _on_orb_press(self, event: tk.Event) -> None:
        self._cancel_hover_timers()
        self._dragging = True
        self._drag_moved = False
        self._drag_start_root = (event.x_root, event.y_root)
        self._drag_start_win = self._orb_pos

    def _on_orb_drag(self, event: tk.Event) -> None:
        if not self._dragging:
            return
        dx = event.x_root - self._drag_start_root[0]
        dy = event.y_root - self._drag_start_root[1]
        if abs(dx) > 4 or abs(dy) > 4:
            self._drag_moved = True
        if not self._drag_moved:
            return

        nx = self._drag_start_win[0] + dx
        ny = self._drag_start_win[1] + dy
        self._orb_pos = (nx, ny)
        move_layered_window(self._orb_hwnd, nx, ny)
        if self._expanded:
            dw, dh = self._detail_size
            ddx, ddy = self._compute_detail_pos(dw, dh)
            self._detail_pos = (ddx, ddy)
            move_layered_window(self._detail_hwnd, ddx, ddy)

    def _on_orb_release(self, _event: tk.Event) -> None:
        if not self._dragging:
            return
        self._dragging = False
        if self._drag_moved:
            nx, ny = self._snap_orb_position(*self._orb_pos)
            self._orb_pos = (nx, ny)
            ow, oh = self.renderer.orb_size()
            self.root.geometry(f"{ow}x{oh}+{nx}+{ny}")
            move_layered_window(self._orb_hwnd, nx, ny)
            self.cfg.pos_x = nx
            self.cfg.pos_y = ny
            save_config(self.cfg)
            if self._expanded:
                dw, dh = self._detail_size
                ddx, ddy = self._compute_detail_pos(dw, dh)
                self._detail_pos = (ddx, ddy)
                self.detail_win.geometry(f"{dw}x{dh}+{ddx}+{ddy}")
                move_layered_window(self._detail_hwnd, ddx, ddy)
            return

        if self._expanded:
            self._collapse_detail(force=True)
        else:
            self._expand_detail(pin=True)

    # ---------- Hover Logic ----------

    def _cancel_hover_timers(self) -> None:
        for attr in ("_hover_open_after", "_hover_close_after"):
            aid = getattr(self, attr)
            if aid is not None:
                try:
                    self.root.after_cancel(aid)
                except Exception:
                    pass
                setattr(self, attr, None)

    def _on_orb_enter(self, _event: tk.Event) -> None:
        if not self._orb_hovered:
            self._orb_hovered = True
            self._redraw_orb()
        if self._hover_close_after is not None:
            try:
                self.root.after_cancel(self._hover_close_after)
            except Exception:
                pass
            self._hover_close_after = None
        if self.cfg.hover_expand and not self._expanded and not self._dragging:
            if self._hover_open_after is None:
                self._hover_open_after = self.root.after(360, self._hover_open_fire)

    def _on_orb_leave(self, _event: tk.Event) -> None:
        if self._orb_hovered:
            self._orb_hovered = False
            self._redraw_orb()
        self._schedule_hover_close()

    def _on_detail_enter(self, _event: tk.Event) -> None:
        if self._hover_close_after is not None:
            try:
                self.root.after_cancel(self._hover_close_after)
            except Exception:
                pass
            self._hover_close_after = None

    def _on_detail_leave(self, _event: tk.Event) -> None:
        if self._hover_btn:
            self._hover_btn = ""
            if self._expanded:
                self._redraw_detail()
        self._schedule_hover_close()

    def _hover_open_fire(self) -> None:
        self._hover_open_after = None
        if not self._dragging and self._orb_visible and self.cfg.hover_expand and not self._expanded:
            self._expand_detail(pin=False)

    def _schedule_hover_close(self) -> None:
        if self._hover_open_after is not None:
            try:
                self.root.after_cancel(self._hover_open_after)
            except Exception:
                pass
            self._hover_open_after = None
        if self._expanded and not self._pinned:
            self._hover_close_after = self.root.after(260, self._maybe_close_after_leave)

    def _maybe_close_after_leave(self) -> None:
        self._hover_close_after = None
        if not self._expanded or self._pinned:
            return
        px = self.root.winfo_pointerx()
        py = self.root.winfo_pointery()
        ox, oy = self._orb_pos
        ow, oh = self.renderer.orb_size()
        dx, dy = self._detail_pos
        dw, dh = self._detail_size
        in_orb = ox <= px <= ox + ow and oy <= py <= oy + oh
        in_det = dx <= px <= dx + dw and dy <= py <= dy + dh
        if in_orb or in_det:
            return
        self._collapse_detail(force=False)

    def _expand_detail(self, pin: bool = True) -> None:
        self._expanded = True
        if pin:
            self._pinned = True
        self._redraw_orb()
        self.detail_win.deiconify()
        self.detail_win.attributes("-topmost", self.cfg.topmost)
        self.detail_win.update_idletasks()
        self._detail_hwnd = get_toplevel_hwnd(self.detail_win)
        init_layered_toolwindow(self._detail_hwnd, topmost=self.cfg.topmost)
        self.detail_win.lift()
        self._redraw_detail()

    def _collapse_detail(self, force: bool = True) -> None:
        if force:
            self._pinned = False
        self._expanded = False
        self._hover_btn = ""
        self.detail_win.withdraw()
        self._redraw_orb()

    # ---------- Detail Panel Button Hit-Testing ----------

    def _hit_detail_btn(self, x: int, y: int) -> str:
        for key, (x0, y0, x1, y1) in self._detail_hitboxes.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return key
        return ""

    def _on_detail_motion(self, event: tk.Event) -> None:
        btn = self._hit_detail_btn(event.x, event.y)
        self.detail_frame.configure(cursor="hand2" if btn else "arrow")
        if btn != self._hover_btn:
            self._hover_btn = btn
            self._redraw_detail()

    def _on_detail_click(self, event: tk.Event) -> None:
        btn = self._hit_detail_btn(event.x, event.y)
        if btn == "collapse":
            self._collapse_detail(force=True)
        elif btn == "pin":
            self._pinned = not self._pinned
            self._redraw_detail()
        elif btn == "refresh":
            self.collector.trigger_refresh()
        elif btn == "settings":
            self._open_settings_dialog()

    # ---------- Settings & Profile Switching ----------

    def _open_settings_dialog(self) -> None:
        if self._settings_open:
            return
        self._settings_open = True
        try:
            res = show_settings_dialog(
                parent=self.root,
                cfg=self.cfg,
                credentials=self._credentials,
                icon_path=self._icon_path,
                first_run=False,
            )
            if res.enter_demo:
                self._demo_mode = "eda"
                self._restart_collector()
            elif res.saved:
                self.cfg = res.config
                self._credentials = res.credentials
                save_config(self.cfg)
                self._demo_mode = None
                self._restart_collector()
        finally:
            self._settings_open = False

    def _switch_profile(self, name: str) -> None:
        if self.cfg.set_active_profile(name):
            save_config(self.cfg)
            self._demo_mode = None
            self._restart_collector()

    def _switch_demo_mode(self, mode: str) -> None:
        self._demo_mode = mode
        self._restart_collector()

    # ---------- System Tray & Light Context Menu ----------

    def _bring_to_front(self) -> None:
        if not self._orb_visible:
            self._orb_visible = True
            self.root.deiconify()
        self.root.attributes("-topmost", self.cfg.topmost)
        self._orb_hwnd = get_toplevel_hwnd(self.root)
        init_layered_toolwindow(self._orb_hwnd, topmost=self.cfg.topmost)
        self.root.lift()
        self._redraw_orb()

    def _on_wake_from_shortcut(self) -> None:
        self._bring_to_front()
        if not self._expanded:
            self._expand_detail(pin=True)

    def _on_tray_left_click(self) -> None:
        self._bring_to_front()

    def _on_tray_double_click(self) -> None:
        self._bring_to_front()
        if self._expanded:
            self._collapse_detail(force=True)
        else:
            self._expand_detail(pin=True)

    def _on_right_click(self, event: tk.Event) -> None:
        self._show_context_menu(event.x_root, event.y_root)

    def _show_context_menu(self, x: int, y: int) -> None:
        menu_style = dict(
            tearoff=0,
            bg="#FFFFFF",
            fg="#0F172A",
            activebackground="#EFF6FF",
            activeforeground="#1D4ED8",
            bd=1,
            relief=tk.SOLID,
        )
        menu = tk.Menu(self.root, **menu_style)

        if self._orb_visible:
            menu.add_command(
                label="收起详情面板" if self._expanded else "展开详情面板",
                command=lambda: self._collapse_detail(True) if self._expanded else self._expand_detail(True),
            )
            menu.add_command(label="隐藏悬浮球（仅留托盘）", command=self._toggle_orb_visibility)
        else:
            menu.add_command(label="显示悬浮球", command=self._toggle_orb_visibility)

        menu.add_separator()
        menu.add_command(label="连接设置...", command=self._open_settings_dialog)

        if self.cfg.profiles:
            sub_prof = tk.Menu(menu, **menu_style)
            for p in self.cfg.profiles:
                is_cur = (self._demo_mode is None) and (p.name == self.cfg.active_profile)
                mark = "● " if is_cur else "   "
                lbl = f"{mark}{p.display_name()}" + (f" ({p.host})" if p.host and p.host != p.display_name() else "")
                sub_prof.add_command(label=lbl, command=lambda n=p.name: self._switch_profile(n))
            menu.add_cascade(label="切换服务器", menu=sub_prof)

        if self._demo_mode is not None:
            sub_demo = tk.Menu(menu, **menu_style)
            for m, lbl in [("eda", "EDA 仿真场景 (Spectre/Maestro)"), ("general", "通用 Linux / AI 进程场景")]:
                mark = "● " if self._demo_mode == m else "   "
                sub_demo.add_command(label=f"{mark}{lbl}", command=lambda v=m: self._switch_demo_mode(v))
            menu.add_cascade(label="演示场景", menu=sub_demo)

        menu.add_separator()
        menu.add_command(label="立即刷新", command=self.collector.trigger_refresh)
        paused = self.collector.is_paused()
        menu.add_command(label="恢复监控" if paused else "暂停监控", command=self._toggle_pause)
        if self._demo_mode is None:
            menu.add_command(label="重新连接服务器", command=self.collector.trigger_reconnect)

        menu.add_separator()
        sub_rate = tk.Menu(menu, **menu_style)
        for sec, lbl in [(1.0, "1 秒（高速）"), (2.0, "2 秒（默认）"), (3.0, "3 秒"), (5.0, "5 秒（节能）")]:
            mark = "● " if abs(self.cfg.refresh_interval - sec) < 0.05 else "   "
            sub_rate.add_command(label=f"{mark}{lbl}", command=lambda v=sec: self._set_refresh(v))
        menu.add_cascade(label="刷新频率", menu=sub_rate)

        sub_alpha = tk.Menu(menu, **menu_style)
        for val, lbl in [(0.75, "75%（轻透）"), (0.88, "88%"), (0.96, "96%（瓷白默认）"), (1.0, "100%（纯实）")]:
            mark = "● " if abs(self.cfg.opacity - val) < 0.03 else "   "
            sub_alpha.add_command(label=f"{mark}{lbl}", command=lambda v=val: self._set_opacity(v))
        menu.add_cascade(label="窗口透明度", menu=sub_alpha)

        top_mark = "✓ " if self.cfg.topmost else "   "
        menu.add_command(label=f"{top_mark}始终置顶", command=self._toggle_topmost)
        hov_mark = "✓ " if self.cfg.hover_expand else "   "
        menu.add_command(label=f"{hov_mark}悬停自动展开详情", command=self._toggle_hover_expand)
        menu.add_command(label="重置悬浮球到右上角", command=self._reset_position)

        menu.add_separator()
        auto_mark = "✓ " if is_autostart_enabled() else "   "
        menu.add_command(label=f"{auto_mark}Windows 开机自启", command=self._toggle_autostart)
        menu.add_command(label="创建桌面快捷方式", command=self._create_desktop_shortcut)
        menu.add_command(label="打开配置目录", command=self._open_data_dir)

        menu.add_separator()
        menu.add_command(label="退出 SimOrb", command=self.quit)

        if IS_WINDOWS and user32 is not None:
            try:
                user32.SetForegroundWindow(self._orb_hwnd)
            except Exception:
                pass
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    def _toggle_orb_visibility(self) -> None:
        if self._orb_visible:
            self._collapse_detail(force=True)
            self._orb_visible = False
            self.root.withdraw()
        else:
            self._orb_visible = True
            self.root.deiconify()
            self.root.attributes("-topmost", self.cfg.topmost)
            self._orb_hwnd = get_toplevel_hwnd(self.root)
            init_layered_toolwindow(self._orb_hwnd, topmost=self.cfg.topmost)
            self._redraw_orb()

    def _toggle_pause(self) -> None:
        new_state = not self.collector.is_paused()
        self.collector.set_paused(new_state)
        self._redraw_orb()
        if self._expanded:
            self._redraw_detail()
        self._update_tray_tooltip()

    def _set_refresh(self, seconds: float) -> None:
        self.cfg.refresh_interval = seconds
        save_config(self.cfg)
        self.collector.set_interval(seconds)
        if self._expanded:
            self._redraw_detail()

    def _set_opacity(self, alpha: float) -> None:
        self.cfg.opacity = alpha
        save_config(self.cfg)
        self._redraw_orb()
        if self._expanded:
            self._redraw_detail()

    def _toggle_topmost(self) -> None:
        self.cfg.topmost = not self.cfg.topmost
        save_config(self.cfg)
        self.root.attributes("-topmost", self.cfg.topmost)
        self.detail_win.attributes("-topmost", self.cfg.topmost)
        set_window_topmost(self._orb_hwnd, self.cfg.topmost)
        set_window_topmost(self._detail_hwnd, self.cfg.topmost)

    def _toggle_hover_expand(self) -> None:
        self.cfg.hover_expand = not self.cfg.hover_expand
        save_config(self.cfg)
        if self._expanded:
            self._redraw_detail()

    def _reset_position(self) -> None:
        self.cfg.pos_x = None
        self.cfg.pos_y = None
        ow, oh = self.renderer.orb_size()
        nx, ny = self._initial_position(ow, oh)
        self._orb_pos = (nx, ny)
        self.root.geometry(f"{ow}x{oh}+{nx}+{ny}")
        move_layered_window(self._orb_hwnd, nx, ny)
        save_config(self.cfg)
        if self._expanded:
            self._redraw_detail()

    def _toggle_autostart(self) -> None:
        set_autostart(not is_autostart_enabled())

    def _create_desktop_shortcut(self) -> None:
        ok = create_shortcut(get_desktop_shortcut_path(), icon_path=self._icon_path)
        if ok:
            messagebox.showinfo("桌面快捷方式", "已在桌面创建 SimOrb 快捷方式。", parent=self.root)
        else:
            messagebox.showwarning("桌面快捷方式", "创建桌面快捷方式失败，请检查系统权限。", parent=self.root)

    def _open_data_dir(self) -> None:
        data_dir = get_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(str(data_dir))

    def quit(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel_hover_timers()
        try:
            self.collector.stop()
        except Exception:
            pass
        try:
            self.tray.stop()
        except Exception:
            pass
        if self._wake_sock is not None:
            try:
                self._wake_sock.close()
            except Exception:
                pass
        if self._wake_port_file is not None:
            try:
                self._wake_port_file.unlink(missing_ok=True)
            except Exception:
                pass
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass
