"""Small optional XCB backend for X11. No GTK, panel process or compositor required.

A separate connection keeps native events and errors out of Tk's Xlib queue.
All calls run on the Tk thread. The libxcb requests below use 32-bit cookies,
fixed-width protocol fields and opaque connection pointers on Linux x86-64.
"""
from __future__ import annotations

import ctypes as c
from hashlib import sha256
import struct
import sys
import time

from PIL import Image, ImageChops
from simorb.icons import build_icon_image
from simorb.linux_layout import Screen


class Iterator(c.Structure):
    _fields_ = [("data", c.c_void_p), ("rem", c.c_int), ("index", c.c_int)]


def binding(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, args
    return fn


def optional(name):
    try:
        return c.CDLL(name)
    except OSError:
        return None


def words(*values):
    return (c.c_uint32 * len(values))(*values)


def bands(image):
    """Pack convex opaque scanlines as YX-banded X Shape rectangles."""
    w, h = image.size
    mask = image.getchannel("A").point(lambda a: 255 if a >= 128 else 0).tobytes()
    result = []
    for y in range(h):
        row = mask[y*w:(y+1)*w]
        left = row.find(b"\xff")
        if left == -1:
            continue
        width = row.rfind(b"\xff") + 1 - left
        if result and (result[-1][0], result[-1][2]) == (left, width) and result[-1][1] + result[-1][3] == y:
            result[-1][3] += 1
        else:
            result.append([left, y, width, 1])
    return b"".join(struct.pack("=hhHH", *r) for r in result)


def pixels(image, depth, opacity):
    if depth == 32:
        img = image.copy()
        img.putalpha(image.getchannel("A").point(lambda a: round(a * opacity)))
        return img.convert("RGBa").tobytes("raw", "BGRa")
    if depth == 16:
        # RGB565, four-byte aligned scanlines on old VNC displays.
        w, h = image.size
        stride = (w * 2 + 3) & ~3
        # Pack the channels in Pillow rather than looping over each pixel in Python.
        red, green, blue = image.convert("RGB").split()
        low = ImageChops.add(blue.point(lambda b: b >> 3), green.point(lambda g: (g & 28) << 3))
        high = ImageChops.add(red.point(lambda r: r & 248), green.point(lambda g: g >> 5))
        raw = bytearray(2 * w * h)
        raw[::2], raw[1::2] = low.tobytes(), high.tobytes()
        if stride == w * 2:
            return bytes(raw)
        return b"".join(raw[i:i+2*w] + b"\0\0" for i in range(0, len(raw), 2*w))
    return image.convert("RGB").tobytes("raw", "BGRX")


class X11:
    def __init__(self):
        if sys.platform != "linux" or sys.byteorder != "little":
            raise OSError("Unsupported display")
        self.lib = c.CDLL("libxcb.so.1")
        self.free = binding(c.CDLL(None), "free", None, c.c_void_p)
        self.atoms = {}
        index = c.c_int()
        lib = self.lib
        self.poll = binding(lib, "xcb_poll_for_event", c.c_void_p, c.c_void_p)
        self.disconnect = binding(lib, "xcb_disconnect", None, c.c_void_p)
        connect = binding(lib, "xcb_connect", c.c_void_p, c.c_char_p, c.POINTER(c.c_int))
        self.conn = c.c_void_p(connect(None, c.byref(index)))
        try:
            if not self.conn or lib.xcb_connection_has_error(self.conn):
                raise OSError("No native X connection")
            self.number = index.value
            setup = binding(lib, "xcb_get_setup", c.c_void_p, c.c_void_p)(self.conn)
            screens = binding(lib, "xcb_setup_roots_iterator", Iterator, c.c_void_p)(setup)
            for _ in range(index.value):
                lib.xcb_screen_next(c.byref(screens))
            if not screens.rem or c.string_at(setup, 40)[30]:
                raise OSError("Unsupported X screen")
            self._visuals(screens.data, setup)
            self.shape = self.extension(b"SHAPE", "libxcb-shape.so.0")
            self.randr = self.extension(b"RANDR", "libxcb-randr.so.0")
            self.xinerama = self.extension(b"XINERAMA", "libxcb-xinerama.so.0")
            shape = self.request("shape_query_version", lib=self.shape) if self.shape else None
            self.shape_version = struct.unpack_from("=HH", shape, 8) if shape else (0, 0)
            version = self.request("randr_query_version", 1, 5, lib=self.randr) if self.randr else None
            self.randr15 = bool(version and struct.unpack_from("=II", version, 8) >= (1, 5))
            self.tray_atom = self.atom(f"_NET_SYSTEM_TRAY_S{self.number}")
            self.cm_atom = self.atom(f"_NET_WM_CM_S{self.number}")
            self.argb = bool(self.alpha_visual and self.owner(self.cm_atom))
        except Exception:
            self.close()
            raise

    @property
    def mode(self):
        if self.argb:
            return "argb"
        return "shape" if self.shape_version >= (1, 0) else "rectangular"

    def _visuals(self, screen, setup):
        # xcb_screen_t followed by depth and visual records.
        self.root, self.visual, self.depth = struct.unpack_from("=I28xI2xB", c.string_at(screen, 40))
        formats = binding(self.lib, "xcb_setup_pixmap_formats_iterator", Iterator, c.c_void_p)(setup)
        valid = set()
        for i in range(formats.rem):
            depth, bpp, pad = c.string_at(formats.data + i*8, 3)
            if pad == 32 and ((depth in (24, 32) and bpp == 32) or depth == bpp == 16):
                valid.add(depth)
        self.alpha_visual = 0
        self.visuals = {}
        depths = binding(self.lib, "xcb_screen_allowed_depths_iterator", Iterator, c.c_void_p)(screen)
        while depths.rem:
            depth, count = struct.unpack("=BxH", c.string_at(depths.data, 4))
            if depth in valid:
                for i in range(count):
                    info = c.string_at(depths.data + 8 + 24*i, 24)
                    vid, kind, r, g, b = struct.unpack_from("=IB3xIII", info)
                    masks = (0xf800, 0x7e0, 31) if depth == 16 else (0xff0000, 0xff00, 255)
                    if kind == 4 and (r, g, b) == masks:
                        self.visuals[vid] = depth
                        if depth == 32 and not self.alpha_visual:
                            self.alpha_visual = vid
            self.lib.xcb_depth_next(c.byref(depths))
        if self.visual not in self.visuals:
            raise OSError("Unsupported X visual")

    def close(self):
        if self.conn:
            self.disconnect(self.conn)
            self.conn = None

    def request(self, name, *args, lib=None):
        """Synchronous XCB reply. Reply data is owned by the caller of libxcb."""
        source = lib or self.lib
        send = getattr(source, "xcb_" + name)
        receive = getattr(source, "xcb_" + name + "_reply")
        receive.restype = c.c_void_p
        ptr = receive(self.conn, send(self.conn, *args), None)
        if not ptr:
            return None
        try:
            extra = c.c_uint32.from_address(ptr + 4).value * 4
            if extra <= 1024 * 1024:
                return c.string_at(ptr, 32 + extra)
        finally:
            self.free(ptr)
        return None

    def check(self, cookie):
        ptr = binding(self.lib, "xcb_request_check", c.c_void_p, c.c_void_p, c.c_uint)(self.conn, cookie)
        if ptr:
            self.free(ptr)
            raise OSError("X window unavailable")

    def extension(self, name, library):
        # An extension can be installed locally but absent on an old VNC
        # server. Sending its opcode in that case closes the XCB connection.
        reply = self.request("query_extension", len(name), name)
        return optional(library) if reply and reply[8] else None

    def atom(self, name):
        if name not in self.atoms:
            data = self.request("intern_atom", 0, len(name), name.encode("ascii"))
            if not data:
                raise OSError("Missing X atom")
            self.atoms[name] = struct.unpack_from("=I", data, 8)[0]
        return self.atoms[name]

    def owner(self, atom):
        reply = self.request("get_selection_owner", atom)
        return struct.unpack_from("=I", reply, 8)[0] if reply else 0

    def property32(self, window, name):
        reply = self.request("get_property", 0, window, self.atom(name), 0, 0, 1024)
        if not reply or reply[1] != 32:
            return ()
        return struct.unpack_from(f"={len(reply[32:]) // 4}I", reply, 32)

    def _randr_screens(self):
        data = self.request("randr_get_monitors", self.root, 1, lib=self.randr)
        if not data:
            return []
        screens, offset = [], 32
        for _ in range(min(64, struct.unpack_from("=I", data, 12)[0])):
            if offset + 24 > len(data):
                return []
            atom, primary, n, x, y, w, h = struct.unpack_from("=IBxHhhHH", data, offset)
            offset += 24 + n * 4
            if w and h:
                reply = self.request("get_atom_name", atom)
                name = reply[32:] if reply else str(atom).encode()
                key = sha256(name.rstrip(b"\0")).hexdigest()[:16]
                screens.insert(0 if primary else len(screens), Screen(key, x, y, w, h))
        return screens

    def screens(self):
        if self.lib.xcb_connection_has_error(self.conn):
            raise OSError("Native display disconnected")
        screens = self._randr_screens() if self.randr15 else []
        if not screens and self.xinerama:
            data = self.request("xinerama_query_screens", lib=self.xinerama)
            if data:
                for i, (x, y, w, h) in enumerate(struct.iter_unpack("=hhHH", data[32:])):
                    if w and h:
                        screens.append(Screen(f"{i:016x}", x, y, w, h))
        # VNC can leave stale RandR rectangles during a framebuffer resize.
        data = self.request("get_geometry", self.root)
        if not data:
            raise OSError("X screen unavailable")
        width, height = struct.unpack_from("=HH", data, 16)
        visible = []
        for screen in screens:
            left, top = max(0, screen.x), max(0, screen.y)
            w = min(screen.x + screen.width, width) - left
            h = min(screen.y + screen.height, height) - top
            if w >= 74 and h >= 74:
                visible.append(Screen(screen.key, left, top, w, h))
        screens = visible or [Screen("0" * 16, 0, 0, width, height)]
        work = self.property32(self.root, "_NET_WORKAREA")
        if work:
            i = (self.property32(self.root, "_NET_CURRENT_DESKTOP") or (0,))[0] * 4
            if i + 4 <= len(work):
                screens = [s.work_area(work[i:i+4]) for s in screens]
        return screens

    def events(self):
        for _ in range(256):
            ptr = self.poll(self.conn)
            if not ptr:
                break
            try:
                data = c.string_at(ptr, 32)
            finally:
                self.free(ptr)
            yield data

    def flush(self):
        self.lib.xcb_flush(self.conn)


class Surface:
    """Server-backed pixmap avoids blank frames on VNC expose or reconnect."""
    def __init__(self, x, name, visual=None):
        self.x, self.lib, self.c = x, x.lib, x.conn
        self.tray = visual is not None
        visual = visual or (x.alpha_visual if x.argb else x.visual)
        self.depth = x.visuals[visual]
        self.wid = self.lib.xcb_generate_id(self.c)
        self.gc = self.lib.xcb_generate_id(self.c)
        self.colormap = self.lib.xcb_generate_id(self.c)
        self.lib.xcb_create_colormap(self.c, 0, self.colormap, x.root, visual)
        self.size = (24, 24)
        self.visible = False
        self.mask = None
        # CWBackPixel | BorderPixel | OverrideRedirect | EventMask | Colormap
        # Button press/release, enter/leave, motion, key press and structure.
        values = words(0, 0, not self.tray, 0x2007d, self.colormap)
        try:
            x.check(self.lib.xcb_create_window_checked(
                self.c, self.depth, self.wid, x.root, 0, 0, *self.size, 0, 1, visual,
                2 | 8 | 512 | 2048 | 8192, values))
        except OSError:
            self.lib.xcb_free_colormap(self.c, self.colormap)
            raise
        self.lib.xcb_create_gc(self.c, self.gc, self.wid, 0, None)
        title = name.encode("ascii")
        self.lib.xcb_change_property(self.c, 0, self.wid, 39, 31, 8, len(title), title)
        self.set_property("_NET_WM_WINDOW_TYPE", 4, x.atom("_NET_WM_WINDOW_TYPE_UTILITY"))

    def set_property(self, name, kind, *data):
        self.lib.xcb_change_property(self.c, 0, self.wid, self.x.atom(name), kind,
                                     32, len(data), words(*data))

    def close(self):
        if self.wid:
            self.lib.xcb_destroy_window(self.c, self.wid)
            self.lib.xcb_free_gc(self.c, self.gc)
            self.lib.xcb_free_colormap(self.c, self.colormap)
            self.wid = 0

    def hide(self):
        if self.visible:
            self.lib.xcb_unmap_window(self.c, self.wid)
            self.visible = False

    def lift(self):
        self.lib.xcb_configure_window(self.c, self.wid, 64, words(0))

    def move(self, pos):
        self.lib.xcb_configure_window(self.c, self.wid, 3, words(*pos))

    def paint(self, image, opacity=1.0):
        w, h = image.size
        if not self.tray and self.size != (w, h):
            self.lib.xcb_configure_window(self.c, self.wid, 12, words(w, h))
            self.size = w, h
        if self.x.shape_version >= (1, 0):
            region = bands(image)
            if self.mask != region:
                self.mask = region
                # 32-bit surfaces keep their soft shadow, but it never catches clicks.
                if self.depth != 32 or self.x.shape_version < (1, 1):
                    kind = 0  # Bounding, also clips input
                else:
                    kind = 2  # Input only
                self.x.shape.xcb_shape_rectangles(self.c, 0, kind, 3, self.wid, 0, 0,
                                                  len(region) // 8, region)
        buf = pixels(image, self.depth, opacity)
        pixmap = self.lib.xcb_generate_id(self.c)
        self.lib.xcb_create_pixmap(self.c, self.depth, pixmap, self.wid, w, h)
        stride = len(buf) // h
        rows = max(1, 60000 // stride)
        for y in range(0, h, rows):
            part = buf[y*stride:(y+rows)*stride]
            self.lib.xcb_put_image(self.c, 2, pixmap, self.gc, w, len(part)//stride, 0, y,
                                   0, self.depth, len(part), part)
        self.lib.xcb_change_window_attributes(self.c, self.wid, 1, words(pixmap))
        self.lib.xcb_free_pixmap(self.c, pixmap)
        self.lib.xcb_clear_area(self.c, 0, self.wid, 0, 0, 0, 0)
        if not self.tray and not self.visible:
            self.lib.xcb_map_window(self.c, self.wid)
            self.visible = True


class Tray:
    """XEmbed client. Trust only a live manager and a viewable reparented icon."""
    def __init__(self, x):
        self.x = x
        self.icon = None
        self.manager = 0
        self.ready = False
        self.retry = 0.0
        self.image = build_icon_image(96)

    def close(self):
        if self.icon:
            self.icon.close()
        self.icon = None
        self.ready = False

    def update(self):
        x = self.x
        owner = x.owner(x.tray_atom)
        now = time.monotonic()
        if owner != self.manager:
            self.close()
            self.manager, self.retry = owner, 0
        if not owner:
            return
        if self.icon:
            wid = self.icon.wid
            tree = x.request("query_tree", wid)
            attr = x.request("get_window_attributes", wid)
            if tree and attr and struct.unpack_from("=I", tree, 12)[0] != x.root and attr[26] == 2:
                self.ready = True
                geo = x.request("get_geometry", wid)
                if geo:
                    size = struct.unpack_from("=HH", geo, 16)
                    if size != self.icon.size and 1 <= min(size) <= max(size) <= 256:
                        self.icon.size = size
                        self.icon.paint(self.image.resize(size, Image.Resampling.LANCZOS))
                return
            self.ready = False
            if now < self.retry:
                return
            self.close()
        if now < self.retry:
            return
        self.retry = now + 5
        requested = x.property32(owner, "_NET_SYSTEM_TRAY_VISUAL")
        visual = requested[0] if requested and requested[0] in x.visuals else x.visual
        try:
            self.icon = Surface(x, "SimOrb", visual)
        except OSError:
            return
        self.icon.paint(self.image.resize(self.icon.size, Image.Resampling.LANCZOS))
        self.icon.set_property("_XEMBED_INFO", x.atom("_XEMBED_INFO"), 0, 1)
        # SYSTEM_TRAY_REQUEST_DOCK. Mapping belongs to the embedding panel.
        msg = struct.pack("=BBH7I", 33, 32, 0, owner, x.atom("_NET_SYSTEM_TRAY_OPCODE"),
                          0, 0, self.icon.wid, 0, 0)
        x.lib.xcb_send_event(x.conn, 0, owner, 0, msg)
        x.flush()
