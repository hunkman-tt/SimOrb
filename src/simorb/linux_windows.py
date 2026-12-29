"""Tk event loop adapter for two X11 surfaces, with plain Tk as a safe fallback."""
from __future__ import annotations

import struct
import time
import tkinter as tk
from types import SimpleNamespace

from PIL import Image, ImageTk
from simorb.linux_layout import Screen
from simorb.linux_x11 import Surface, Tray, X11


def display_info():
    """Report capabilities only. Never export connector names or X IDs."""
    try:
        x = X11()
        try:
            return {"window_mode": x.mode, "displays": len(x.screens()),
                    "tray_manager": bool(x.owner(x.tray_atom))}
        finally:
            x.close()
    except (AttributeError, OSError):
        return {"window_mode": "tk", "displays": 1, "tray_manager": False}


def present(root, image):
    matte = Image.new("RGB", image.size, "#edf2f8")
    matte.paste(image, mask=image.getchannel("A"))
    return ImageTk.PhotoImage(matte, master=root)


class TkSurface:
    def __init__(self, app, name):
        self.win = tk.Toplevel(app.root)
        self.win.withdraw()
        self.win.overrideredirect(True)
        self.win.title("SimOrb")
        label = self.label = tk.Label(self.win, bd=0, highlightthickness=0)
        label.pack()
        for action, kind in (("ButtonPress", 4), ("ButtonRelease", 5), ("Motion", 6),
                             ("Enter", 7), ("Leave", 8)):
            label.bind(f"<{action}>", lambda event, k=kind: app.event(name, k, event))
        self.win.bind("<Escape>", lambda _: app.root.quit())
        label.bind("<ButtonPress-1>", lambda _: self.win.focus_force(), add=True)
        self.size = (0, 0)

    def paint(self, image, opacity=1.0):
        self.photo = present(self.win, image)
        self.size = image.size
        self.label.configure(image=self.photo)
        self.win.deiconify()

    def move(self, pos):
        self.win.geometry(f"+{max(0, pos[0])}+{max(0, pos[1])}")

    def hide(self):
        self.win.withdraw()

    def lift(self):
        self.win.lift()

    def close(self):
        self.win.destroy()


class Windows:
    def __init__(self, app):
        self.app = app
        self.root = app.root
        self.root.withdraw()
        self.x = self.tray = None
        self.event_fd = None
        self.last_tray_click = 0
        self.next_check = 0
        try:
            self.x = X11()
            self.tray = Tray(self.x)
            self.screens = self.x.screens()
            self.orb = Surface(self.x, "SimOrb")
            self.detail = Surface(self.x, "SimOrb Detail")
        except (AttributeError, OSError):
            self.fallback()

    def fallback(self):
        self.unwatch()
        if self.x:
            self.x.close()
        self.x = self.tray = None
        self.screens = self.tk_screens()
        self.orb, self.detail = TkSurface(self.app, "orb"), TkSurface(self.app, "detail")

    def tk_screens(self):
        return [Screen("0" * 16, 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())]

    @property
    def mode(self):
        return self.x.mode if self.x else "tk"

    @property
    def docked(self):
        return bool(self.tray and self.tray.ready)

    def lift(self):
        self.orb.lift()
        if self.app.expanded:
            self.detail.lift()

    def flush(self):
        if self.x:
            self.x.flush()

    def close(self):
        self.unwatch()
        if self.x:
            self.tray.close()
            self.orb.close()
            self.detail.close()
            self.x.flush()
            self.x.close()

    def refresh(self):
        """Re-probe even after panel restart, monitor unplug or VNC resize."""
        if time.monotonic() < self.next_check:
            return
        self.next_check = time.monotonic() + 1
        app = self.app
        repaint = False
        try:
            if self.x:
                self.tray.update()
                argb = bool(self.x.alpha_visual and self.x.owner(self.x.cm_atom))
                if argb != self.x.argb and not app.anchor:
                    self.x.argb = argb
                    self.orb.close()
                    self.detail.close()
                    self.orb = Surface(self.x, "SimOrb")
                    self.detail = Surface(self.x, "SimOrb Detail")
                    repaint = True
            screens = self.x.screens() if self.x else self.tk_screens()
            if self.x:
                # Synchronous X replies can move input into libxcb's own queue.
                self.pump()
        except (OSError, AttributeError):
            self.fallback()
            app.restore()
            screens, repaint = self.screens, True
        if not app.anchor and screens != self.screens:
            self.screens = screens
            app.restore()
            repaint = True
        if app.hidden and not self.docked:
            app.hidden = False
            repaint = True
        if repaint:
            app.draw()
        if app.session.cfg.topmost and not app.hidden and not app.menu_visible():
            self.lift()
        self.flush()

    def watch(self):
        if self.x:
            self.event_fd = self.x.lib.xcb_get_file_descriptor(self.x.conn)
            self.root.tk.createfilehandler(self.event_fd, tk.READABLE, self.pump)

    def unwatch(self):
        if self.event_fd is not None:
            self.root.tk.deletefilehandler(self.event_fd)
            self.event_fd = None

    def pump(self, *_):
        """Drain native events without a second UI thread or taking over Tk's X queue."""
        x = self.x
        if x is None:
            return
        try:
            for data in x.events():
                kind, button = data[0], data[1]
                if kind not in (2, 4, 5, 6, 7, 8) or self.app.in_settings:
                    continue
                stamp, _, wid, _, rx, ry, px, py = struct.unpack_from("=IIIIhhhh", data, 4)
                if self.tray.icon and self.tray.icon.wid == wid:
                    if kind == 5 and button == 1:
                        double = 0 < stamp - self.last_tray_click <= 400
                        self.last_tray_click = 0 if double else stamp
                        self.app.reveal(double)
                    elif kind == 5 and button == 3:
                        self.app.menu(rx, ry)
                    continue
                if wid not in (self.orb.wid, self.detail.wid):
                    continue
                if kind == 2:
                    key = x.request("get_keyboard_mapping", button, 1)
                    if key and len(key) >= 36 and struct.unpack_from("=I", key, 32)[0] == 0xff1b:
                        self.root.quit()
                    continue
                if kind == 4 and button == 1:
                    x.lib.xcb_set_input_focus(x.conn, 1, self.orb.wid, stamp)
                    self.lift()
                event = SimpleNamespace(x_root=rx, y_root=ry, x=px, y=py, num=button)
                self.app.event("orb" if wid == self.orb.wid else "detail", kind, event)
        finally:
            if x.conn:
                x.flush()
                if x.lib.xcb_connection_has_error(x.conn):
                    self.unwatch()
