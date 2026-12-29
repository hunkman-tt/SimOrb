"""Cross-environment Windows Desktop & Startup shortcut helpers.

Supports both:
- Frozen PyInstaller executables (sys.frozen -> launches SimOrb.exe directly)
- Standard Python / venv / uv source installations (auto-locates a GUI pythonw.exe)
"""

from __future__ import annotations

import os
import ctypes
import struct
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

from simorb.config import get_icon_path

SHORTCUT_NAME = "SimOrb.lnk"
SHORTCUT_DESC = "SimOrb — Remote Linux CPU & Simulation Floating Orb"


def _is_gui_pe(exe_path: Path) -> bool:
    """Return True if exe_path is a Windows GUI subsystem executable (PE Subsystem == 2)."""
    try:
        with exe_path.open("rb") as f:
            data = f.read(4096)
        pe_off = struct.unpack_from("<I", data, 0x3C)[0]
        subsys = struct.unpack_from("<H", data, pe_off + 24 + 68)[0]
        return subsys == 2
    except Exception:
        return False


def resolve_gui_pythonw() -> Optional[Path]:
    """Locate a genuine GUI-subsystem pythonw.exe without relying on hardcoded local paths."""
    exe = Path(sys.executable).resolve()
    candidates = [
        exe.with_name("pythonw.exe"),
        Path(sys.prefix) / "pythonw.exe",
        Path(sys.prefix) / "Scripts" / "pythonw.exe",
        Path(sys.base_prefix) / "pythonw.exe",
    ]
    seen = set()
    for cand in candidates:
        key = str(cand).lower()
        if key in seen:
            continue
        seen.add(key)
        if cand.is_file() and _is_gui_pe(cand):
            return cand
    return None


def resolve_launch_command() -> Tuple[str, str, str]:
    """Return (target_path, arguments, working_directory) for Windows shortcut creation."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        return str(exe), "", str(exe.parent)

    pkg_root = Path(__file__).resolve().parent.parent
    pyw = resolve_gui_pythonw()
    if pyw is not None:
        return str(pyw), "-m simorb", str(pkg_root)

    return str(Path(sys.executable).resolve()), "-m simorb", str(pkg_root)


def get_desktop_dir() -> Path:
    return Path(os.path.expandvars(r"%USERPROFILE%\Desktop"))


def get_startup_dir() -> Path:
    return Path(
        os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup")
    )


def get_startup_shortcut_path() -> Path:
    return get_startup_dir() / SHORTCUT_NAME


def get_desktop_shortcut_path() -> Path:
    return get_desktop_dir() / SHORTCUT_NAME


def is_autostart_enabled() -> bool:
    return get_startup_shortcut_path().is_file()


def _system_powershell() -> Path:
    buf = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < length < len(buf):
        raise OSError("Cannot locate system directory")
    return Path(buf.value) / "WindowsPowerShell" / "v1.0" / "powershell.exe"


def create_shortcut(lnk_path: Path, icon_path: Optional[Path] = None) -> bool:
    """Create a zero-console Windows .lnk shortcut using WScript.Shell."""
    if sys.platform != "win32":
        return False

    lnk_path.parent.mkdir(parents=True, exist_ok=True)
    target, args, workdir = resolve_launch_command()
    if getattr(sys, "frozen", False):
        icon = f"{target},0"
    else:
        ico = icon_path or get_icon_path()
        icon = f"{ico},0"

    env = dict(os.environ, SIMORB_LINK=str(lnk_path), SIMORB_TARGET=target,
               SIMORB_ARGS=args, SIMORB_WORKDIR=workdir, SIMORB_ICON=icon,
               SIMORB_DESC=SHORTCUT_DESC)
    ps = (
        "$ErrorActionPreference = 'Stop'; "
        "$ws = New-Object -ComObject WScript.Shell; "
        "$s = $ws.CreateShortcut($env:SIMORB_LINK); "
        "$s.TargetPath = $env:SIMORB_TARGET; "
        "$s.Arguments = [string]$env:SIMORB_ARGS; "
        "$s.WorkingDirectory = $env:SIMORB_WORKDIR; "
        "$s.IconLocation = $env:SIMORB_ICON; "
        "$s.Description = $env:SIMORB_DESC; "
        "$s.Save()"
    )
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    res = subprocess.run(
        [str(_system_powershell()), "-NoProfile", "-NonInteractive", "-Command", ps],
        env=env,
        capture_output=True,
        text=True,
        creationflags=creationflags,
        timeout=10,
    )
    return res.returncode == 0 and lnk_path.is_file()


def set_autostart(enabled: bool) -> bool:
    lnk = get_startup_shortcut_path()
    if enabled:
        return create_shortcut(lnk)
    if lnk.is_file():
        try:
            lnk.unlink()
        except Exception:
            return False
    return True
