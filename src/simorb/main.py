"""Entry point and CLI parser for SimOrb (single-instance guard, --demo, --config, screenshot export)."""

from __future__ import annotations

import argparse
import ctypes
import socket
import sys
from collections import deque
from pathlib import Path
from typing import List, Optional

from PIL import Image, ImageDraw

from simorb import APP_NAME, __version__
from simorb.config import get_data_dir, get_error_log_path, get_wake_port_path
from simorb.demo_provider import DEMO_MODES, build_demo_history, build_demo_snapshot
from simorb.renderer import TelemetryRenderer

MUTEX_NAME_LIVE = "Local\\SimOrb_SingleInstance_v1"
MUTEX_NAME_DEMO = "Local\\SimOrb_Demo_v1"
ERROR_ALREADY_EXISTS = 183


def _acquire_single_instance(mutex_name: str, wake_port_file: Optional[Path]):
    if sys.platform != "win32":
        return object()
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, mutex_name)
    last_err = kernel32.GetLastError()
    if last_err == ERROR_ALREADY_EXISTS:
        if wake_port_file is not None and wake_port_file.is_file():
            try:
                port = int(wake_port_file.read_text(encoding="utf-8").strip())
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.sendto(b"SHOW", ("127.0.0.1", port))
                sock.close()
            except Exception:
                pass
        return None
    return handle


def _release_single_instance(handle) -> None:
    if sys.platform == "win32" and handle:
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def _make_studio_backdrop(w: int, h: int) -> Image.Image:
    """Create a subtle cool-porcelain studio gradient backdrop for clean README showcase renders."""
    strip = Image.new("RGBA", (1, h))
    px = strip.load()
    denom = max(1, h - 1)
    for y in range(h):
        t = y / float(denom)
        r = int(round(236 + 10 * t))
        g = int(round(242 + 7 * t))
        b = int(round(249 + 4 * t))
        px[0, y] = (r, g, b, 255)
    return strip.resize((w, h), Image.Resampling.BILINEAR)


def export_demo_shots(out_dir: Path, scale: float = 1.5) -> List[Path]:
    """Headlessly render sanitized high-DPI showcase PNGs using the offline Demo provider."""
    out_dir.mkdir(parents=True, exist_ok=True)
    renderer = TelemetryRenderer(scale=scale)
    fixed_ts = 1735455600.0  # Fixed deterministic timestamp

    # 1. EDA (Cadence Spectre / Maestro) Detail Panel
    snap_eda = build_demo_snapshot("eda", tick=2, now_ts=fixed_ts)
    th_eda, mh_eda = build_demo_history("eda", points=48)
    eda_res = renderer.render_detail(
        snap=snap_eda,
        total_hist=deque(th_eda, maxlen=60),
        my_hist=deque(mh_eda, maxlen=60),
        refresh_sec=2.0,
        pinned=True,
        paused=False,
    )
    eda_bg = _make_studio_backdrop(eda_res.image.width + 48, eda_res.image.height + 48)
    eda_bg.alpha_composite(eda_res.image, (24, 24))
    p_eda = out_dir / "demo_eda_panel.png"
    eda_bg.save(p_eda, format="PNG")

    # 2. General Linux / HPC / AI Top Active Processes Panel
    snap_gen = build_demo_snapshot("general", tick=2, now_ts=fixed_ts)
    th_gen, mh_gen = build_demo_history("general", points=48)
    gen_res = renderer.render_detail(
        snap=snap_gen,
        total_hist=deque(th_gen, maxlen=60),
        my_hist=deque(mh_gen, maxlen=60),
        refresh_sec=2.0,
        pinned=True,
        paused=False,
    )
    gen_bg = _make_studio_backdrop(gen_res.image.width + 48, gen_res.image.height + 48)
    gen_bg.alpha_composite(gen_res.image, (24, 24))
    p_gen = out_dir / "demo_general_panel.png"
    gen_bg.save(p_gen, format="PNG")

    # 3. Floating Orb Trio Strip (Low / Medium / High Load)
    orb_states = [
        ("Low · <40%", 22.4, 14.0, 14.7),
        ("Medium · 40-75%", 59.1, 28.4, 47.2),
        ("High · >=75%", 86.5, 42.0, 68.7),
    ]
    orb_imgs = []
    for _lbl, tot_pct, my_c, oth_c in orb_states:
        s = build_demo_snapshot("eda", tick=0, now_ts=fixed_ts)
        s.total_pct = tot_pct
        s.my_cores = my_c
        s.other_cores = oth_c
        orb_imgs.append(renderer.render_orb(s, expanded=False, paused=False, hovered=False).image)

    ow, oh = orb_imgs[0].size
    gap_orb = 54
    pad_strip_x = 40
    strip_w = pad_strip_x * 2 + ow * 3 + gap_orb * 2
    strip_h = oh + 54
    strip_bg = _make_studio_backdrop(strip_w, strip_h)
    sd = ImageDraw.Draw(strip_bg)
    f_cap = TelemetryRenderer(scale=scale * 0.42).fonts.get("ui_b", 9)
    for idx, ((lbl, _, _, _), img) in enumerate(zip(orb_states, orb_imgs)):
        x = pad_strip_x + idx * (ow + gap_orb)
        strip_bg.alpha_composite(img, (x, 12))
        tw = sd.textlength(lbl, font=f_cap)
        sd.text((x + (ow - tw) / 2.0, 12 + oh + 6), lbl, font=f_cap, fill=(71, 85, 105, 255))
    p_orb = out_dir / "demo_orb_states.png"
    strip_bg.save(p_orb, format="PNG")

    # 4. Wide Hero Composite (Matching Collapsed Orb + EDA Detail Card + General Process Card)
    orb_main = renderer.render_orb(snap_eda, expanded=False, paused=False, hovered=False).image
    pad_x = 32
    pad_y = 32
    gap_x = 26
    hero_w = pad_x * 2 + orb_main.width + gap_x + eda_res.image.width + gap_x + gen_res.image.width
    hero_h = pad_y * 2 + max(eda_res.image.height, gen_res.image.height)
    hero = _make_studio_backdrop(hero_w, hero_h)

    x_orb = pad_x
    y_orb = pad_y + 12
    hero.alpha_composite(orb_main, (x_orb, y_orb))

    x_eda = x_orb + orb_main.width + gap_x
    y_eda = pad_y
    hero.alpha_composite(eda_res.image, (x_eda, y_eda))

    x_gen = x_eda + eda_res.image.width + gap_x
    y_gen = pad_y + (eda_res.image.height - gen_res.image.height) // 2
    hero.alpha_composite(gen_res.image, (x_gen, y_gen))

    p_hero = out_dir / "demo_hero.png"
    hero.save(p_hero, format="PNG")

    return [p_hero, p_eda, p_gen, p_orb]


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="simorb",
        description="SimOrb — Frost Porcelain Windows floating orb for read-only SSH Linux telemetry.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run in offline dynamic Demo Mode with synthetic server data (no SSH required).",
    )
    parser.add_argument(
        "--demo-mode",
        choices=DEMO_MODES,
        default="eda",
        help="Demo workload preset: 'eda' (Cadence Spectre/Maestro) or 'general' (Linux/AI processes).",
    )
    parser.add_argument(
        "--config",
        action="store_true",
        help="Open the Connection Settings GUI dialog immediately on launch.",
    )
    parser.add_argument(
        "--profile",
        type=str,
        default=None,
        help="Select a saved server profile by name on startup.",
    )
    parser.add_argument(
        "--export-demo-shots",
        type=str,
        default=None,
        metavar="DIR",
        help="Headlessly export high-DPI sanitized Demo screenshots into DIR and exit.",
    )
    parser.add_argument("--licenses", action="store_true", help="View bundled notices on Windows")
    parser.add_argument(
        "--version",
        action="version",
        version=f"{APP_NAME} {__version__}",
    )
    return parser


def cli_main(argv: Optional[List[str]] = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)

    if args.licenses:
        folder = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "licenses"
        if not folder.is_dir() or sys.platform != "win32":
            return 1
        import tkinter as tk
        from tkinter.scrolledtext import ScrolledText
        root = tk.Tk()
        root.title("SimOrb · Third-party licenses")
        view = ScrolledText(root, wrap="word")
        view.pack(expand=True, fill="both")
        for file in sorted(folder.rglob("*")):
            if file.is_file():
                view.insert("end", file.name + "\n" + file.read_text("utf-8", errors="replace") + "\n")
        view.configure(state="disabled")
        root.mainloop()
        return 0

    if args.export_demo_shots:
        files = export_demo_shots(Path(args.export_demo_shots))
        for p in files:
            print(f"Exported: {p}")
        return 0

    is_demo = bool(args.demo)
    mutex_name = MUTEX_NAME_DEMO if is_demo else MUTEX_NAME_LIVE
    wake_file = None if is_demo else get_wake_port_path()

    mutex = _acquire_single_instance(mutex_name, wake_file)
    if mutex is None:
        return 0

    try:
        from simorb.app import SimOrbApp

        app = SimOrbApp(
            wake_port_file=wake_file,
            demo_mode=args.demo_mode if is_demo else None,
            open_config_on_start=bool(args.config),
            profile_name=args.profile,
        )
        app.run()
    except Exception:
        try:
            err_file = get_error_log_path()
            err_file.parent.mkdir(parents=True, exist_ok=True)
            err_file.write_text("SimOrb startup failed (E_STARTUP)", encoding="utf-8")
        except Exception:
            pass
        return 1
    finally:
        _release_single_instance(mutex)
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_main())
