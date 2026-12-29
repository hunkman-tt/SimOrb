"""Win32 per-pixel alpha layered window helper (true anti-aliased orb & soft shadows)."""

from __future__ import annotations

import ctypes
import sys
from typing import Tuple

from PIL import Image, ImageChops

IS_WINDOWS = sys.platform == "win32"

GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
DIB_RGB_COLORS = 0
GA_ROOT = 2


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


if IS_WINDOWS:
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD),
            ("biWidth", ctypes.c_long),
            ("biHeight", ctypes.c_long),
            ("biPlanes", wintypes.WORD),
            ("biBitCount", wintypes.WORD),
            ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD),
            ("biXPelsPerMeter", ctypes.c_long),
            ("biYPelsPerMeter", ctypes.c_long),
            ("biClrUsed", wintypes.DWORD),
            ("biClrImportant", wintypes.DWORD),
        ]

    class BITMAPINFO(ctypes.Structure):
        _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]

    # 64-bit safe Win32 signatures
    user32.GetDC.argtypes = [wintypes.HWND]
    user32.GetDC.restype = wintypes.HDC
    user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
    user32.ReleaseDC.restype = ctypes.c_int
    user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(RECT)]
    user32.GetWindowRect.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.UpdateLayeredWindow.argtypes = [
        wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
        wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF,
        ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
    ]
    user32.UpdateLayeredWindow.restype = wintypes.BOOL
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND

    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.CreateDIBSection.argtypes = [
        wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
        ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
    ]
    gdi32.CreateDIBSection.restype = wintypes.HBITMAP
    gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    gdi32.SelectObject.restype = wintypes.HGDIOBJ
    gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.DeleteDC.restype = wintypes.BOOL
else:
    user32 = None
    gdi32 = None


def get_toplevel_hwnd(widget) -> int:
    """Return the real Win32 top-level HWND (TkTopLevel), not the inner TkChild."""
    widget.update_idletasks()
    wid = int(widget.winfo_id())
    if not IS_WINDOWS:
        return wid
    top = int(user32.GetAncestor(wid, GA_ROOT) or 0)
    return top if top else wid


def init_layered_toolwindow(hwnd: int, topmost: bool = True) -> None:
    """Configure real top-level HWND as per-pixel alpha layered + topmost toolwindow."""
    if not IS_WINDOWS or not hwnd:
        return
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    ex = (ex | WS_EX_LAYERED | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex)
    insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
    user32.SetWindowPos(
        hwnd, insert_after, 0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )


def get_window_rect(hwnd: int) -> Tuple[int, int, int, int]:
    if not IS_WINDOWS or not hwnd:
        return 0, 0, 0, 0
    r = RECT()
    if user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return r.left, r.top, r.right - r.left, r.bottom - r.top
    return 0, 0, 0, 0


def move_layered_window(hwnd: int, x: int, y: int) -> None:
    """Move layered window smoothly without re-uploading bitmap."""
    if not IS_WINDOWS or not hwnd:
        return
    user32.SetWindowPos(
        hwnd, 0, int(x), int(y), 0, 0,
        SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE,
    )


def set_window_topmost(hwnd: int, topmost: bool) -> None:
    if not IS_WINDOWS or not hwnd:
        return
    insert_after = HWND_TOPMOST if topmost else HWND_NOTOPMOST
    user32.SetWindowPos(
        hwnd, insert_after, 0, 0, 0, 0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
    )


def update_layered_image(
    hwnd: int,
    img: Image.Image,
    x: int,
    y: int,
    opacity: float = 1.0,
) -> bool:
    """Upload RGBA PIL image to a Win32 WS_EX_LAYERED window with C-speed premultiplication."""
    if not IS_WINDOWS or not hwnd:
        return False

    rgba = img.convert("RGBA")
    w, h = rgba.size

    # Fast C-level premultiply alpha + swap R/B channels to BGRA
    r, g, b, a = rgba.split()
    r_pm = ImageChops.multiply(r, a)
    g_pm = ImageChops.multiply(g, a)
    b_pm = ImageChops.multiply(b, a)
    bgra_bytes = Image.merge("RGBA", (b_pm, g_pm, r_pm, a)).tobytes()

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = w
    bmi.bmiHeader.biHeight = -h  # Top-down DIB
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bmi.bmiHeader.biCompression = 0

    screen_dc = user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bits = ctypes.c_void_p()
    hbmp = gdi32.CreateDIBSection(
        screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
    )
    if not hbmp:
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, screen_dc)
        return False

    old_obj = gdi32.SelectObject(mem_dc, hbmp)
    ctypes.memmove(bits, bgra_bytes, len(bgra_bytes))

    pt_dst = POINT(int(x), int(y))
    pt_src = POINT(0, 0)
    sz = SIZE(w, h)
    alpha_byte = max(30, min(255, int(round(opacity * 255.0))))
    bf = BLENDFUNCTION(AC_SRC_OVER, 0, alpha_byte, AC_SRC_ALPHA)

    ok = user32.UpdateLayeredWindow(
        hwnd,
        screen_dc,
        ctypes.byref(pt_dst),
        ctypes.byref(sz),
        mem_dc,
        ctypes.byref(pt_src),
        0,
        ctypes.byref(bf),
        ULW_ALPHA,
    )

    gdi32.SelectObject(mem_dc, old_obj)
    gdi32.DeleteObject(hbmp)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(0, screen_dc)
    return bool(ok)
