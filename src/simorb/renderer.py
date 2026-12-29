"""Scheme A · Frost Porcelain light-mode PIL renderer (2x Full-Canvas Supersampled).

Supports:
- Optional HarmonyOS Sans SC in %APPDATA%\\SimOrb\\fonts\\ (or alongside frozen exe)
  with graceful fallback to Windows system fonts (Noto Sans SC / Microsoft YaHei / Segoe UI).
- Dual workload cards:
  1. Cadence Spectre / Maestro live progress bar, slow-step warning & hybrid ETA.
  2. General Linux / HPC / AI Top active processes (compact 2-line cards, no fake bars).
"""

from __future__ import annotations

import math
import os
import sys
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from simorb.collector import JobItem, ServerSnapshot
from simorb.config import get_user_fonts_dir

# Scheme A · Frost Porcelain Palette
BG_PORCELAIN = (248, 250, 252, 250)  # #F8FAFC
BG_WHITE = (255, 255, 255, 255)      # #FFFFFF
BG_CHART = (241, 245, 249, 255)      # #F1F5F9
BG_BTN = (255, 255, 255, 255)        # #FFFFFF
BG_BTN_HOVER = (239, 246, 255, 255)  # #EFF6FF
BG_BLUE_SOFT = (239, 246, 255, 255)  # #EFF6FF
BG_AMBER_SOFT = (255, 251, 235, 255) # #FFFBEB
BG_VIOLET_SOFT = (245, 243, 255, 255)

BORDER_OUTER = (203, 213, 225, 255)  # #CBD5E1
BORDER_CARD = (226, 232, 240, 255)   # #E2E8F0
BORDER_HOVER = (147, 197, 253, 255)  # #93C5FD
BORDER_AMBER = (253, 230, 138, 255)  # #FDE68A
BORDER_BLUE = (191, 219, 254, 255)   # #BFDBFE
BORDER_VIOLET = (221, 214, 254, 255)
DIVIDER = (226, 232, 240, 255)       # #E2E8F0

TXT_MAIN = (15, 23, 42, 255)         # #0F172A
TXT_SUB = (71, 85, 105, 255)         # #475569
TXT_MUTED = (100, 116, 139, 255)     # #64748B
TXT_FAINT = (148, 163, 184, 255)     # #94A3B8

CLR_COBALT = (37, 99, 235, 255)      # #2563EB (current user / normal tran)
CLR_COBALT_DARK = (29, 78, 216, 255) # #1D4ED8
CLR_AMBER = (217, 119, 6, 255)       # #D97706 (other load / slow step)
CLR_AMBER_DARK = (180, 83, 9, 255)   # #B45309
CLR_ORANGE = (234, 88, 12, 255)      # #EA580C
CLR_RED = (220, 38, 38, 255)         # #DC2626
CLR_EMERALD = (5, 150, 105, 255)     # #059669
CLR_EMERALD_DARK = (4, 120, 87, 255) # #047857
CLR_VIOLET = (124, 58, 237, 255)     # #7C3AED (virtuoso / PSS / demo badge)
CLR_VIOLET_SOFT = (167, 139, 250, 255)
CLR_TRACK = (226, 232, 240, 255)     # #E2E8F0
CLR_TRACK_VIOLET = (237, 233, 254, 255)


def load_tier_color(pct: float, for_text: bool = False) -> Tuple[int, int, int, int]:
    if pct < 40.0:
        return CLR_EMERALD_DARK if for_text else CLR_EMERALD
    if pct < 75.0:
        return CLR_AMBER_DARK if for_text else CLR_AMBER
    if pct < 90.0:
        return CLR_ORANGE
    return CLR_RED


def fmt_duration(seconds: Optional[float]) -> str:
    """Format seconds into concise human duration like 42s, 12m, 1h15m, 1d4h."""
    if seconds is None:
        return "--"
    sec = max(0, int(round(seconds)))
    if sec < 60:
        return f"{sec}s"
    mins = sec // 60
    if mins < 60:
        return f"{mins}m"
    hrs = mins // 60
    rem_m = mins % 60
    if hrs < 24:
        return f"{hrs}h{rem_m:02d}m" if rem_m > 0 else f"{hrs}h"
    days = hrs // 24
    rem_h = hrs % 24
    return f"{days}d{rem_h}h" if rem_h > 0 else f"{days}d"


def _font_search_dirs() -> Tuple[List[Path], Optional[Path]]:
    """Return (optional_harmony_dirs, system_fonts_dir) without hardcoded local paths."""
    local_dirs: List[Path] = [get_user_fonts_dir()]
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        local_dirs.append(exe_dir / "fonts")
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            local_dirs.append(Path(meipass) / "fonts")
    else:
        # Checkout-local optional fonts directory (gitignored)
        repo_fonts = Path(__file__).resolve().parents[2] / "fonts"
        local_dirs.append(repo_fonts)

    windir = os.environ.get("WINDIR", "").strip()
    sys_dir = (Path(windir) / "Fonts") if windir else None
    return local_dirs, sys_dir


def _pick_font_path(candidates: List[Path]) -> str:
    for p in candidates:
        if p.is_file():
            return str(p)
    return ""


class FontCache:
    """DPI-aware font loader preferring optional HarmonyOS Sans SC with smooth system fallback."""

    def __init__(self, render_scale: float = 2.0) -> None:
        self.render_scale = max(1.0, render_scale)
        local_dirs, sys_dir = _font_search_dirs()

        reg_cands = [d / "HarmonyOS_Sans_SC_Regular.ttf" for d in local_dirs]
        med_cands = [d / "HarmonyOS_Sans_SC_Medium.ttf" for d in local_dirs]
        bld_cands = [d / "HarmonyOS_Sans_SC_Bold.ttf" for d in local_dirs]

        if sys_dir is not None and sys_dir.is_dir():
            reg_cands.extend([
                sys_dir / "Noto Sans SC (TrueType).otf",
                sys_dir / "msyh.ttc",
                sys_dir / "segoeui.ttf",
            ])
            med_cands.extend([
                sys_dir / "Noto Sans SC Medium (TrueType).otf",
                sys_dir / "msyhbd.ttc",
                sys_dir / "seguisb.ttf",
            ])
            bld_cands.extend([
                sys_dir / "Noto Sans SC Bold (TrueType).otf",
                sys_dir / "msyhbd.ttc",
                sys_dir / "segoeuib.ttf",
            ])

        self._regular = _pick_font_path(reg_cands)
        self._medium = _pick_font_path(med_cands) or self._regular
        self._bold = _pick_font_path(bld_cands) or self._medium
        self._cache: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}

    @property
    def active_family(self) -> str:
        if "HarmonyOS_Sans_SC" in self._regular:
            return "HarmonyOS Sans SC"
        if self._regular:
            return Path(self._regular).stem
        return "PIL Default"

    def get(self, kind: str, pt: int) -> ImageFont.FreeTypeFont:
        eff_pt = pt * 1.06
        if pt <= 9:
            eff_pt = max(eff_pt, pt + 1.2)
        elif pt == 10:
            eff_pt = pt + 0.8
        px = max(10, int(round(eff_pt * self.render_scale)))
        key = (kind, px)
        if key in self._cache:
            return self._cache[key]

        path = {
            "ui": self._regular,
            "ui_b": self._medium,
            "mono": self._regular,
            "mono_b": self._bold,
        }.get(kind, self._regular)

        try:
            font = ImageFont.truetype(path, px) if path else ImageFont.load_default()
        except Exception:
            font = ImageFont.load_default()
        self._cache[key] = font
        return font


@dataclass
class RenderResult:
    image: Image.Image
    hitboxes: Dict[str, Tuple[int, int, int, int]]


def _fmt_cores(val: float) -> str:
    if val >= 99.95:
        return f"{val:.0f}"
    return f"{val:.1f}"


def _fmt_mem_mb(mb: float) -> str:
    if mb >= 1024.0:
        return f"{mb / 1024.0:.1f}G"
    return f"{mb:.0f}M"


def _draw_arc_smooth(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    start_deg: float,
    sweep_deg: float,
    color: Tuple[int, int, int, int],
    width: float,
) -> None:
    if sweep_deg <= 0.4:
        return
    steps = max(14, int(round(sweep_deg / 3.0)))
    pts = []
    for i in range(steps + 1):
        ang = math.radians(start_deg + sweep_deg * (i / float(steps)))
        pts.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
    draw.line(pts, fill=color, width=max(1, int(round(width))), joint="curve")
    cap_r = width * 0.5
    for ex, ey in (pts[0], pts[-1]):
        draw.ellipse([ex - cap_r, ey - cap_r, ex + cap_r, ey + cap_r], fill=color)


def _draw_segmented_bar(
    base_img: Image.Image,
    box: Tuple[int, int, int, int],
    my_ratio: float,
    other_ratio: float,
    radius: int,
    draw_ticks: bool = True,
) -> None:
    x0, y0, x1, y1 = box
    w = max(2, x1 - x0)
    h = max(2, y1 - y0)
    sr = min(radius, h // 2)

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=sr, fill=255)

    segs = Image.new("RGBA", (w, h), CLR_TRACK)
    sd = ImageDraw.Draw(segs)
    my_r = max(0.0, min(1.0, my_ratio))
    tot_r = max(my_r, min(1.0, my_r + max(0.0, other_ratio)))
    my_w = int(round(w * my_r))
    tot_w = int(round(w * tot_r))
    if tot_w > my_w:
        sd.rectangle([my_w, 0, tot_w, h], fill=CLR_AMBER)
    if my_w > 0:
        sd.rectangle([0, 0, my_w, h], fill=CLR_COBALT)

    if draw_ticks:
        tw = max(1, h // 10)
        for frac in (0.25, 0.5, 0.75):
            tx = int(round(w * frac))
            sd.line([(tx, 0), (tx, h)], fill=(255, 255, 255, 195), width=tw)

    layer = Image.composite(segs, layer, mask)
    base_img.alpha_composite(layer, (x0, y0))


def _draw_progress_bar(
    base_img: Image.Image,
    box: Tuple[int, int, int, int],
    ratio: Optional[float],
    fill_color: Tuple[int, int, int, int],
    track_color: Tuple[int, int, int, int] = CLR_TRACK,
) -> None:
    x0, y0, x1, y1 = box
    w = max(4, x1 - x0)
    h = max(2, y1 - y0)
    sr = h // 2

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=sr, fill=255)

    bar = Image.new("RGBA", (w, h), track_color)
    bd = ImageDraw.Draw(bar)
    if ratio is None:
        bw = int(w * 0.34)
        bd.rounded_rectangle([0, 0, bw, h - 1], radius=sr, fill=fill_color)
    else:
        r = max(0.0, min(1.0, ratio))
        fw = max(h, int(round(w * r))) if r > 0.001 else 0
        if fw > 0:
            bd.rounded_rectangle([0, 0, min(w - 1, fw), h - 1], radius=sr, fill=fill_color)

    layer = Image.composite(bar, layer, mask)
    base_img.alpha_composite(layer, (x0, y0))


def _make_vertical_grad(w: int, h: int, rgb: Tuple[int, int, int], top_a: int, bot_a: int) -> Image.Image:
    grad = Image.new("RGBA", (1, h))
    px = grad.load()
    denom = max(1, h - 1)
    for y in range(h):
        a = int(round(top_a + (bot_a - top_a) * (y / float(denom))))
        px[0, y] = (rgb[0], rgb[1], rgb[2], max(0, min(255, a)))
    return grad.resize((w, h), Image.Resampling.BILINEAR)


def _draw_dual_sparkline(
    base_img: Image.Image,
    box: Tuple[int, int, int, int],
    total_hist: List[float],
    my_hist: List[float],
    total_color: Tuple[int, int, int, int],
) -> None:
    x0, y0, x1, y1 = box
    w = max(12, x1 - x0)
    h = max(12, y1 - y0)
    sr = max(8, h // 10)

    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    bw = max(1, w // 300)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=sr, fill=BG_CHART, outline=BORDER_CARD, width=bw)

    pad_x = max(6, w // 70)
    pad_y = max(8, h // 10)
    inner_w = max(2, w - 2 * pad_x)
    inner_h = max(2, h - 2 * pad_y)

    dash_step = max(8, w // 45)
    dash_len = max(3, dash_step // 2)
    for frac in (0.25, 0.5, 0.75):
        gy = int(pad_y + inner_h * (1.0 - frac))
        for gx in range(pad_x, w - pad_x, dash_step):
            d.line([(gx, gy), (min(gx + dash_len, w - pad_x), gy)], fill=(203, 213, 225, 190), width=bw)

    n = len(total_hist)
    if n >= 2:
        step = inner_w / float(n - 1)

        def to_pts(series: List[float]) -> List[Tuple[float, float]]:
            pts = []
            offset = n - len(series)
            for i, val in enumerate(series):
                v = max(0.0, min(100.0, float(val)))
                px = pad_x + (offset + i) * step
                py = pad_y + inner_h * (1.0 - v / 100.0)
                pts.append((px, py))
            return pts

        t_pts = to_pts(total_hist)
        m_pts = to_pts(my_hist)

        poly_t = [(t_pts[0][0], h - pad_y)] + t_pts + [(t_pts[-1][0], h - pad_y)]
        mask_t = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask_t).polygon(poly_t, fill=255)
        layer.paste(_make_vertical_grad(w, h, total_color[:3], 64, 6), (0, 0), mask_t)

        if any(v > 0.05 for v in my_hist):
            poly_m = [(m_pts[0][0], h - pad_y)] + m_pts + [(m_pts[-1][0], h - pad_y)]
            mask_m = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask_m).polygon(poly_m, fill=255)
            layer.paste(_make_vertical_grad(w, h, CLR_COBALT[:3], 70, 8), (0, 0), mask_m)

        d = ImageDraw.Draw(layer)
        lw = max(2, int(round(bw * 1.8)))
        d.line(t_pts, fill=total_color, width=lw, joint="curve")
        if any(v > 0.05 for v in my_hist):
            d.line(m_pts, fill=CLR_COBALT, width=lw, joint="curve")

        ex, ey = t_pts[-1]
        r_out = int(round(bw * 3.4))
        r_in = int(round(bw * 2.2))
        d.ellipse([ex - r_out, ey - r_out, ex + r_out, ey + r_out], fill=BG_WHITE)
        d.ellipse([ex - r_in, ey - r_in, ex + r_in, ey + r_in], fill=total_color)

    ImageDraw.Draw(layer).rounded_rectangle(
        [0, 0, w - 1, h - 1], radius=sr, outline=BORDER_CARD, width=bw
    )
    base_img.alpha_composite(layer, (x0, y0))


class TelemetryRenderer:
    """Frost Porcelain (Scheme A) renderer with 2x Full-Canvas Supersampling."""

    ORB_CANVAS = 74
    ORB_DIAMETER = 56
    DETAIL_CARD_W = 410
    DETAIL_SHADOW_PAD = 10
    MAX_VISIBLE_JOBS = 6
    SUPERSAMPLE = 2

    def __init__(self, scale: float = 1.0) -> None:
        self.scale = max(1.0, scale)
        self._ss = self.SUPERSAMPLE
        self._rscale = self.scale * self._ss
        self.fonts = FontCache(render_scale=self._rscale)
        self._shadow_cache: Dict[Tuple[int, int], Tuple[Image.Image, Image.Image]] = {}

    def s(self, val: float) -> int:
        """Public 1x display-pixel coordinate helper."""
        return int(round(val * self.scale))

    def _hs(self, val: float) -> int:
        """Internal 2x supersampled coordinate helper."""
        return int(round(val * self._rscale))

    def orb_size(self) -> Tuple[int, int]:
        sz = self.s(self.ORB_CANVAS)
        return sz, sz

    def _measure_runs(
        self,
        draw: ImageDraw.ImageDraw,
        runs: List[Tuple[str, str, int, Tuple[int, int, int, int]]],
    ) -> float:
        total = 0.0
        for text, kind, pt, _clr in runs:
            if not text:
                continue
            total += draw.textlength(text, font=self.fonts.get(kind, pt))
        return total

    def _draw_runs(
        self,
        draw: ImageDraw.ImageDraw,
        x: float,
        y: float,
        runs: List[Tuple[str, str, int, Tuple[int, int, int, int]]],
        align: str = "left",
    ) -> float:
        if align == "right":
            x = x - self._measure_runs(draw, runs)
        cur_x = x
        for text, kind, pt, clr in runs:
            if not text:
                continue
            f = self.fonts.get(kind, pt)
            draw.text((cur_x, y), text, font=f, fill=clr)
            cur_x += draw.textlength(text, font=f)
        return cur_x

    # ---------- Collapsed Frost Porcelain Floating Orb ----------

    def render_orb(
        self,
        snap: ServerSnapshot,
        expanded: bool,
        paused: bool,
        hovered: bool,
    ) -> RenderResult:
        """Render true per-pixel alpha Frost Porcelain Floating Orb showing ONLY CPU%."""
        sz = self._hs(self.ORB_CANVAS)
        diam = self._hs(self.ORB_DIAMETER)
        pad = (sz - diam) // 2

        canvas = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))

        sh_layer = Image.new("RGBA", (sz, sz), (0, 0, 0, 0))
        sd = ImageDraw.Draw(sh_layer)
        sh_off_y = self._hs(3 if hovered else 2.5)
        sh_alpha = 68 if (hovered or expanded) else 50
        sd.ellipse(
            [pad + 2, pad + sh_off_y, pad + diam - 2, pad + diam + sh_off_y - 2],
            fill=(15, 23, 42, sh_alpha),
        )
        sh_layer = sh_layer.filter(ImageFilter.GaussianBlur(radius=self._hs(4.2 if hovered else 3.4)))
        canvas.alpha_composite(sh_layer)

        in_ss = 2
        sw = sz * in_ss
        spad = pad * in_ss
        sdiam = diam * in_ss
        cx = sw / 2.0
        cy = sw / 2.0

        orb_hi = Image.new("RGBA", (sw, sw), (0, 0, 0, 0))
        circle_mask = Image.new("L", (sw, sw), 0)
        ImageDraw.Draw(circle_mask).ellipse(
            [spad, spad, spad + sdiam - 1, spad + sdiam - 1], fill=255
        )

        sheen = Image.new("RGBA", (1, sdiam))
        spx = sheen.load()
        for y in range(sdiam):
            t = y / float(max(1, sdiam - 1))
            spx[0, y] = (
                int(round(255 - 10 * t)),
                int(round(255 - 7 * t)),
                int(round(255 - 3 * t)),
                250,
            )
        sheen_full = Image.new("RGBA", (sw, sw), (0, 0, 0, 0))
        sheen_full.paste(sheen.resize((sdiam, sdiam), Image.Resampling.BILINEAR), (spad, spad))
        orb_hi = Image.composite(sheen_full, orb_hi, circle_mask)

        od = ImageDraw.Draw(orb_hi)
        u = self._rscale * in_ss
        od.ellipse(
            [spad + int(round(u)), spad + int(round(u)), spad + sdiam - 1 - int(round(u)), spad + sdiam - 1 - int(round(u))],
            outline=(255, 255, 255, 220),
            width=max(2, int(round(u))),
        )
        rim_clr = (147, 197, 253, 255) if (hovered or expanded) else (203, 213, 225, 255)
        od.ellipse(
            [spad, spad, spad + sdiam - 1, spad + sdiam - 1],
            outline=rim_clr,
            width=max(2, int(round(1.25 * u))),
        )

        ring_r = (sdiam * 0.5) - (4.6 * u)
        ring_w = 2.6 * u
        track_box = [cx - ring_r, cy - ring_r, cx + ring_r, cy + ring_r]
        od.ellipse(track_box, outline=CLR_TRACK, width=max(2, int(round(ring_w))))

        if paused:
            _draw_arc_smooth(od, cx, cy, ring_r, -90.0, 360.0, (148, 163, 184, 150), ring_w)
        elif not snap.connected:
            _draw_arc_smooth(od, cx, cy, ring_r, -90.0, 110.0, CLR_AMBER, ring_w)
        else:
            denom = max(1.0, float(snap.logical_cpus))
            my_deg = 360.0 * max(0.0, min(1.0, snap.my_cores / denom))
            other_deg = 360.0 * max(0.0, min(1.0 - snap.my_cores / denom, snap.other_cores / denom))
            if other_deg > 0.6:
                _draw_arc_smooth(od, cx, cy, ring_r, -90.0 + my_deg, other_deg, CLR_AMBER, ring_w)
            if my_deg > 0.6:
                _draw_arc_smooth(od, cx, cy, ring_r, -90.0, my_deg, CLR_COBALT, ring_w)

        canvas.alpha_composite(orb_hi.resize((sz, sz), Image.Resampling.LANCZOS))

        d = ImageDraw.Draw(canvas)
        if paused:
            f_st = self.fonts.get("ui_b", 10)
            bb = d.textbbox((0, 0), "暂停", font=f_st)
            d.text(((sz - (bb[2] - bb[0])) // 2 - bb[0], (sz - (bb[3] - bb[1])) // 2 - bb[1]), "暂停", font=f_st, fill=TXT_MUTED)
        elif not snap.connected:
            f_st = self.fonts.get("ui_b", 10)
            st_txt = snap.status_text or "连接"
            if "未配置" in st_txt:
                txt = "配置"
            elif "认证" in st_txt or "口令" in st_txt:
                txt = "认证"
            elif "指纹" in st_txt or "未知" in st_txt:
                txt = "指纹"
            elif "重连" in st_txt:
                txt = "重连"
            else:
                txt = "连接"
            bb = d.textbbox((0, 0), txt, font=f_st)
            d.text(((sz - (bb[2] - bb[0])) // 2 - bb[0], (sz - (bb[3] - bb[1])) // 2 - bb[1]), txt, font=f_st, fill=CLR_AMBER_DARK)
        else:
            pct = snap.total_pct
            txt_clr = load_tier_color(pct, for_text=True)
            if pct >= 99.95:
                num_str = "100"
                f_num = self.fonts.get("mono_b", 13)
            else:
                num_str = f"{pct:.1f}"
                f_num = self.fonts.get("mono_b", 12)
            f_sym = self.fonts.get("ui_b", 9)

            bn = d.textbbox((0, 0), num_str, font=f_num)
            bs = d.textbbox((0, 0), "%", font=f_sym)
            nw, nh = bn[2] - bn[0], bn[3] - bn[1]
            sw_sym, sh_sym = bs[2] - bs[0], bs[3] - bs[1]
            gap = self._hs(0.8)
            start_x = (sz - (nw + gap + sw_sym)) / 2.0
            base_y = (sz - nh) / 2.0
            d.text((start_x - bn[0], base_y - bn[1]), num_str, font=f_num, fill=txt_clr)
            d.text((start_x + nw + gap - bs[0], (base_y + nh - sh_sym) - bs[1]), "%", font=f_sym, fill=TXT_MUTED)

        out_w, out_h = self.orb_size()
        final_img = canvas.resize((out_w, out_h), Image.Resampling.LANCZOS)
        return RenderResult(image=final_img, hitboxes={})

    # ---------- EDA Simulation Job Card (3-line with progress & ETA) ----------

    def _draw_eda_job_card(
        self,
        card_img: Image.Image,
        draw: ImageDraw.ImageDraw,
        job: JobItem,
        x0: int,
        y0: int,
        x1: int,
        card_h: int,
    ) -> None:
        is_slow = job.slow_step
        is_pss = job.stage in ("pss", "dc", "ac", "other")
        is_done = job.stage == "done"

        if is_slow:
            accent = CLR_AMBER
            border_c = BORDER_AMBER
        elif is_pss:
            accent = CLR_VIOLET
            border_c = BORDER_CARD
        elif is_done:
            accent = CLR_EMERALD
            border_c = BORDER_CARD
        else:
            accent = CLR_COBALT
            border_c = BORDER_CARD

        bw = max(1, self._ss)
        draw.rounded_rectangle(
            [x0, y0, x1, y0 + card_h],
            radius=self._hs(8),
            fill=BG_WHITE,
            outline=border_c,
            width=bw,
        )

        ix0 = x0 + self._hs(10)
        ix1 = x1 - self._hs(10)

        l1_y = y0 + self._hs(6)
        dot_r = self._hs(3)
        dot_cy = l1_y + self._hs(7)
        draw.ellipse([ix0, dot_cy - dot_r, ix0 + 2 * dot_r, dot_cy + dot_r], fill=accent)

        if is_done:
            pct_text, pct_kind, pct_clr = "100%", "mono_b", CLR_EMERALD_DARK
        elif job.pct is not None and job.stage in ("tran", "tran_init"):
            pct_text = "<0.1%" if (0 < job.pct < 0.1) else f"{job.pct:.1f}%"
            pct_kind = "mono_b"
            pct_clr = CLR_AMBER_DARK if is_slow else CLR_COBALT
        elif job.stage in ("pss", "dc", "ac"):
            pct_text, pct_kind, pct_clr = job.stage.upper(), "mono_b", CLR_VIOLET
        elif job.stage == "init":
            pct_text, pct_kind, pct_clr = "初始化", "ui_b", TXT_MUTED
        else:
            pct_text, pct_kind, pct_clr = "运行", "ui_b", TXT_MUTED

        right_runs: List[Tuple[str, str, int, Tuple[int, int, int, int]]] = []
        if job.sim_time_str:
            right_runs.append((job.sim_time_str + "  ", "mono", 9, TXT_MUTED))
        right_runs.append((pct_text, pct_kind, 10, pct_clr))
        right_w = self._measure_runs(draw, right_runs)
        self._draw_runs(draw, ix1, l1_y, right_runs, align="right")

        name_x = ix0 + self._hs(11)
        avail_left = max(self._hs(80), (ix1 - right_w - self._hs(8)) - name_x)

        pid_str = f" #{job.pid}"
        pid_w = draw.textlength(pid_str, font=self.fonts.get("mono", 9))

        slow_pill_w = 0.0
        pill_runs: List[Tuple[str, str, int, Tuple[int, int, int, int]]] = []
        if is_slow:
            pill_runs = (
                [("步长 ", "ui", 8, CLR_AMBER_DARK), (job.step_str, "mono", 8, CLR_AMBER_DARK)]
                if job.step_str else [("慢步长", "ui", 8, CLR_AMBER_DARK)]
            )
            slow_pill_w = self._measure_runs(draw, pill_runs) + self._hs(14)

        name_font = self.fonts.get("mono_b", 10)
        max_name_w = max(self._hs(48), avail_left - pid_w - slow_pill_w - self._hs(4))
        disp_name = job.name
        while len(disp_name) > 5 and draw.textlength(disp_name, font=name_font) > max_name_w:
            disp_name = disp_name[:-2] + "…"

        draw.text((name_x, l1_y), disp_name, font=name_font, fill=TXT_MAIN)
        after_name = name_x + draw.textlength(disp_name, font=name_font)
        draw.text((after_name, l1_y + self._hs(1)), pid_str, font=self.fonts.get("mono", 9), fill=TXT_FAINT)

        if is_slow and slow_pill_w > 0:
            px0 = after_name + pid_w + self._hs(5)
            pw = self._measure_runs(draw, pill_runs) + self._hs(10)
            if px0 + pw < ix1 - right_w - self._hs(4):
                draw.rounded_rectangle(
                    [px0, l1_y + self._hs(0.5), px0 + pw, l1_y + self._hs(15)],
                    radius=self._hs(4),
                    fill=BG_AMBER_SOFT,
                    outline=BORDER_AMBER,
                    width=bw,
                )
                self._draw_runs(draw, px0 + self._hs(5), l1_y + self._hs(1.5), pill_runs)

        bar_y0 = y0 + self._hs(26)
        bar_y1 = bar_y0 + self._hs(5)
        if job.pct is not None and job.stage in ("tran", "tran_init", "done"):
            ratio = job.pct / 100.0
            bar_clr = CLR_EMERALD if is_done else (CLR_AMBER if is_slow else CLR_COBALT)
            _draw_progress_bar(card_img, (ix0, bar_y0, ix1, bar_y1), ratio, bar_clr, CLR_TRACK)
        else:
            indet_clr = CLR_VIOLET_SOFT if is_pss else (148, 163, 184, 180)
            track_clr = CLR_TRACK_VIOLET if is_pss else CLR_TRACK
            _draw_progress_bar(card_img, (ix0, bar_y0, ix1, bar_y1), None, indet_clr, track_clr)

        l3_y = y0 + self._hs(37)
        res_runs = [
            (f"{job.cores:.1f}", "mono", 9, TXT_SUB),
            ("核 · ", "ui", 9, TXT_MUTED),
            (f"{job.nlwp}T · {_fmt_mem_mb(job.rss_mb)}", "mono", 9, TXT_MUTED),
        ]
        self._draw_runs(draw, ix0, l3_y, res_runs, align="left")

        el_str = fmt_duration(job.elapsed_s)
        if is_done:
            time_runs = [
                ("已 ", "ui", 9, TXT_MUTED),
                (el_str, "mono", 9, TXT_SUB),
                (" · ", "ui", 9, TXT_FAINT),
                ("即将结束", "ui_b", 9, CLR_EMERALD_DARK),
            ]
        elif job.eta_s is not None and job.stage == "tran":
            rem_str = fmt_duration(job.eta_s)
            tot_str = fmt_duration(job.elapsed_s + job.eta_s)
            rem_clr = CLR_AMBER_DARK if is_slow else CLR_COBALT_DARK
            time_runs = [
                ("已 ", "ui", 9, TXT_MUTED),
                (el_str, "mono_b", 9, TXT_SUB),
                (" · ", "ui", 9, TXT_FAINT),
                ("剩 ", "ui", 9, rem_clr),
                (f"~{rem_str}", "mono_b", 9, rem_clr),
                (" · 共 ", "ui", 9, TXT_FAINT),
                (f"~{tot_str}", "mono", 9, TXT_MUTED),
            ]
        elif job.stage == "tran_init":
            time_runs = [
                ("已 ", "ui", 9, TXT_MUTED),
                (el_str, "mono", 9, TXT_SUB),
                (" · ", "ui", 9, TXT_FAINT),
                ("速率估算中...", "ui", 9, TXT_MUTED),
            ]
        else:
            st_lbl = job.stage_detail or "运行中"
            st_clr = CLR_VIOLET if is_pss else TXT_MUTED
            time_runs = [
                ("已 ", "ui", 9, TXT_MUTED),
                (el_str, "mono", 9, TXT_SUB),
                (" · ", "ui", 9, TXT_FAINT),
                (st_lbl, "ui", 9, st_clr),
            ]

        self._draw_runs(draw, ix1, l3_y, time_runs, align="right")

    # ---------- General Active User Process Card (clean 2-line, no fake bar) ----------

    def _draw_process_card(
        self,
        draw: ImageDraw.ImageDraw,
        job: JobItem,
        x0: int,
        y0: int,
        x1: int,
        card_h: int,
    ) -> None:
        bw = max(1, self._ss)
        draw.rounded_rectangle(
            [x0, y0, x1, y0 + card_h],
            radius=self._hs(8),
            fill=BG_WHITE,
            outline=BORDER_CARD,
            width=bw,
        )

        ix0 = x0 + self._hs(10)
        ix1 = x1 - self._hs(10)

        l1_y = y0 + self._hs(5.5)
        dot_r = self._hs(3)
        dot_cy = l1_y + self._hs(7)
        if job.cores >= 1.0:
            accent = CLR_COBALT
        elif job.cores >= 0.2:
            accent = CLR_EMERALD
        else:
            accent = TXT_FAINT
        draw.ellipse([ix0, dot_cy - dot_r, ix0 + 2 * dot_r, dot_cy + dot_r], fill=accent)

        core_runs = [
            (f"{job.cores:.1f}", "mono_b", 10, CLR_COBALT_DARK if job.cores >= 0.5 else TXT_SUB),
            (" 核", "ui", 9, TXT_MUTED),
        ]
        right_w = self._measure_runs(draw, core_runs)
        self._draw_runs(draw, ix1, l1_y, core_runs, align="right")

        name_x = ix0 + self._hs(11)
        pid_str = f" #{job.pid}"
        pid_w = draw.textlength(pid_str, font=self.fonts.get("mono", 9))
        name_font = self.fonts.get("mono_b", 10)
        max_name_w = max(self._hs(60), (ix1 - right_w - self._hs(10)) - name_x - pid_w)
        disp_name = job.name
        while len(disp_name) > 5 and draw.textlength(disp_name, font=name_font) > max_name_w:
            disp_name = disp_name[:-2] + "…"

        draw.text((name_x, l1_y), disp_name, font=name_font, fill=TXT_MAIN)
        after_name = name_x + draw.textlength(disp_name, font=name_font)
        draw.text((after_name, l1_y + self._hs(1)), pid_str, font=self.fonts.get("mono", 9), fill=TXT_FAINT)

        l2_y = y0 + self._hs(23.5)
        comm_prefix = f"{job.comm} · " if job.comm and job.comm != job.name else ""
        left_runs = [
            (f"{comm_prefix}{job.nlwp}T · {_fmt_mem_mb(job.rss_mb)}", "mono", 9, TXT_MUTED),
        ]
        self._draw_runs(draw, name_x, l2_y, left_runs, align="left")

        el_runs = [
            ("已运行 ", "ui", 9, TXT_FAINT),
            (fmt_duration(job.elapsed_s), "mono", 9, TXT_SUB),
        ]
        self._draw_runs(draw, ix1, l2_y, el_runs, align="right")

    # ---------- Expanded Frost Porcelain Detail Panel ----------

    def render_detail(
        self,
        snap: ServerSnapshot,
        total_hist: deque,
        my_hist: deque,
        refresh_sec: float,
        pinned: bool,
        paused: bool,
        hover_btn: str = "",
        show_pin_btn: bool = False,
    ) -> RenderResult:
        """Render Frost Porcelain Detail Panel (410px) at 2x supersampling -> crisp 1x output."""
        jobs = snap.sim_jobs[: self.MAX_VISIBLE_JOBS]
        overflow_cnt = max(0, snap.total_sim_jobs - len(jobs))
        is_proc_mode = snap.jobs_mode == "process"

        job_card_h = self._hs(43 if is_proc_mode else 57)
        job_gap = self._hs(6)
        if jobs:
            jobs_block_h = len(jobs) * job_card_h + (len(jobs) - 1) * job_gap
        else:
            jobs_block_h = self._hs(38)
        if overflow_cnt > 0:
            jobs_block_h += self._hs(22)

        card_w = self._hs(self.DETAIL_CARD_W)
        base_top_h = self._hs(298)
        footer_h = self._hs(38)
        card_h = base_top_h + jobs_block_h + footer_h

        spad = self._hs(self.DETAIL_SHADOW_PAD)
        rad = self._hs(13)
        bw = max(1, self._ss)

        total_w = card_w + 2 * spad
        total_h = card_h + 2 * spad

        cache_key = (card_w, card_h)
        cached = self._shadow_cache.get(cache_key)
        if cached is None:
            sh = Image.new("RGBA", (total_w, total_h), (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle(
                [spad + bw, spad + self._hs(4), spad + card_w - bw, spad + card_h + self._hs(4) - bw],
                radius=rad,
                fill=(15, 23, 42, 46),
            )
            sh = sh.filter(ImageFilter.GaussianBlur(radius=self._hs(5.0)))
            cmask = Image.new("L", (card_w, card_h), 0)
            ImageDraw.Draw(cmask).rounded_rectangle(
                [0, 0, card_w - 1, card_h - 1], radius=rad, fill=255
            )
            if len(self._shadow_cache) > 8:
                self._shadow_cache.clear()
            self._shadow_cache[cache_key] = (sh, cmask)
            cached = (sh, cmask)
        canvas = cached[0].copy()
        mask = cached[1]

        card = Image.new("RGBA", (card_w, card_h), BG_PORCELAIN)
        d = ImageDraw.Draw(card)

        pad = self._hs(14)
        cw = card_w - 2 * pad
        f_title = self.fonts.get("ui_b", 12)
        f_ui = self.fonts.get("ui", 10)
        f_ui_s = self.fonts.get("ui", 9)
        f_mono = self.fonts.get("mono", 10)
        f_mono_b = self.fonts.get("mono_b", 12)
        f_mono_s = self.fonts.get("mono", 9)

        # --- Header ---
        disp_host_title = snap.hostname or snap.host or "SimOrb"
        d.text((pad, self._hs(11)), disp_host_title, font=f_title, fill=TXT_MAIN)
        hb = d.textbbox((pad, self._hs(11)), disp_host_title, font=f_title)
        if snap.host and snap.host != disp_host_title:
            d.text((hb[2] + self._hs(8), self._hs(13)), snap.host, font=f_mono_s, fill=TXT_MUTED)

        badge_txt = "已暂停" if paused else (f"{refresh_sec:g}s" if snap.connected else snap.status_text)
        badge_fg = CLR_AMBER_DARK if (paused or not snap.connected) else CLR_EMERALD_DARK
        badge_bg = (254, 243, 199, 255) if (paused or not snap.connected) else (236, 253, 245, 255)
        badge_bd = (252, 211, 77, 255) if (paused or not snap.connected) else (167, 243, 208, 255)
        bb = d.textbbox((0, 0), badge_txt, font=f_ui_s)
        b_w = (bb[2] - bb[0]) + self._hs(16)
        bx0 = card_w - pad - b_w
        d.rounded_rectangle([bx0, self._hs(11), card_w - pad, self._hs(28)], radius=self._hs(8), fill=badge_bg, outline=badge_bd, width=bw)
        d.text((bx0 + self._hs(8), self._hs(12.5)), badge_txt, font=f_ui_s, fill=badge_fg)

        if snap.is_demo:
            dm_txt = "演示"
            dmb = d.textbbox((0, 0), dm_txt, font=f_ui_s)
            dm_w = (dmb[2] - dmb[0]) + self._hs(14)
            dx0 = bx0 - self._hs(6) - dm_w
            d.rounded_rectangle(
                [dx0, self._hs(11), bx0 - self._hs(6), self._hs(28)],
                radius=self._hs(8),
                fill=BG_VIOLET_SOFT,
                outline=BORDER_VIOLET,
                width=bw,
            )
            d.text((dx0 + self._hs(7), self._hs(12.5)), dm_txt, font=f_ui_s, fill=CLR_VIOLET)

        model_short = snap.cpu_model[:34] if snap.cpu_model else "Remote Linux Compute Server"
        sub_line = f"{snap.physical_cores}物理核 / {snap.logical_cpus}线程 · {model_short}"
        d.text((pad, self._hs(31)), sub_line, font=f_ui_s, fill=TXT_MUTED)
        d.line([(pad, self._hs(49)), (card_w - pad, self._hs(49))], fill=DIVIDER, width=bw)

        # --- Core Allocation ---
        tier_txt = load_tier_color(snap.total_pct, for_text=True) if snap.connected else TXT_MUTED
        tier_line = load_tier_color(snap.total_pct, for_text=False) if snap.connected else TXT_MUTED
        d.text((pad, self._hs(56)), f"CPU 核心占用 ({snap.logical_cpus} 逻辑核)", font=f_ui, fill=TXT_SUB)
        pct_label = f"{snap.total_pct:.1f}%"
        pb = d.textbbox((0, 0), pct_label, font=f_mono_b)
        d.text((card_w - pad - (pb[2] - pb[0]), self._hs(54)), pct_label, font=f_mono_b, fill=tier_txt)

        denom = max(1.0, float(snap.logical_cpus))
        _draw_segmented_bar(
            card,
            (pad, self._hs(75), card_w - pad, self._hs(85)),
            snap.my_cores / denom,
            snap.other_cores / denom,
            radius=self._hs(5),
            draw_ticks=True,
        )

        # 4 Pure-White Elevated Metric Cards
        gap = self._hs(6)
        tile_w = (cw - 3 * gap) // 4
        tiles = [
            ("总占核", _fmt_cores(snap.total_cores), TXT_MUTED, TXT_MAIN),
            ("我的占核", _fmt_cores(snap.my_cores), CLR_COBALT, CLR_COBALT),
            ("其他负载", _fmt_cores(snap.other_cores), CLR_AMBER, CLR_AMBER_DARK),
            ("剩余空闲", _fmt_cores(snap.idle_cores), CLR_EMERALD, CLR_EMERALD_DARK),
        ]
        ty0 = self._hs(92)
        ty1 = self._hs(132)
        for idx, (lbl, val, lbl_c, val_c) in enumerate(tiles):
            tx0 = pad + idx * (tile_w + gap)
            tx1 = tx0 + tile_w
            d.rounded_rectangle([tx0, ty0, tx1, ty1], radius=self._hs(8), fill=BG_WHITE, outline=BORDER_CARD, width=bw)
            d.text((tx0 + self._hs(8), ty0 + self._hs(5)), lbl, font=f_ui_s, fill=lbl_c)
            d.text((tx0 + self._hs(8), ty0 + self._hs(20)), val, font=f_mono_b, fill=val_c)

        # --- Real-Time Trend Chart (Dynamic right-aligned username legend, zero hardcoding) ---
        span_sec = int(round(max(1, len(total_hist)) * refresh_sec))
        d.text((pad, self._hs(140)), f"实时趋势 (近 {span_sec}s)", font=f_ui, fill=TXT_SUB)

        user_lbl = snap.username.strip() if snap.username else "我的"
        if len(user_lbl) > 12:
            user_lbl = user_lbl[:11] + "…"

        leg_rx = float(card_w - pad)
        u_w = d.textlength(user_lbl, font=f_ui_s)
        d.text((leg_rx - u_w, self._hs(141)), user_lbl, font=f_ui_s, fill=CLR_COBALT)
        leg_rx -= u_w + self._hs(4)
        dot_d = self._hs(6)
        d.ellipse([leg_rx - dot_d, self._hs(145), leg_rx, self._hs(145) + dot_d], fill=CLR_COBALT)
        leg_rx -= dot_d + self._hs(10)

        tot_lbl = "整机"
        t_w = d.textlength(tot_lbl, font=f_ui_s)
        d.text((leg_rx - t_w, self._hs(141)), tot_lbl, font=f_ui_s, fill=TXT_SUB)
        leg_rx -= t_w + self._hs(4)
        d.ellipse([leg_rx - dot_d, self._hs(145), leg_rx, self._hs(145) + dot_d], fill=tier_line)

        _draw_dual_sparkline(
            card,
            (pad, self._hs(158), card_w - pad, self._hs(208)),
            list(total_hist),
            list(my_hist),
            total_color=tier_line,
        )
        d.text((card_w - pad - self._hs(31), self._hs(161)), "100%", font=f_mono_s, fill=TXT_FAINT)
        d.text((card_w - pad - self._hs(25), self._hs(180)), "50%", font=f_mono_s, fill=TXT_FAINT)

        # --- Memory & Load White Cards ---
        half_w = (cw - self._hs(8)) // 2
        ry0 = self._hs(216)
        ry1 = self._hs(262)

        d.rounded_rectangle([pad, ry0, pad + half_w, ry1], radius=self._hs(8), fill=BG_WHITE, outline=BORDER_CARD, width=bw)
        d.text((pad + self._hs(9), ry0 + self._hs(5)), "内存 RAM", font=f_ui_s, fill=TXT_MUTED)
        mp_txt = f"{snap.mem_pct:.1f}%"
        mpb = d.textbbox((0, 0), mp_txt, font=f_mono_s)
        d.text((pad + half_w - self._hs(9) - (mpb[2] - mpb[0]), ry0 + self._hs(5)), mp_txt, font=f_mono_s, fill=CLR_COBALT)
        d.text((pad + self._hs(9), ry0 + self._hs(20)), f"{snap.mem_used_gb:.0f} / {snap.mem_total_gb:.0f} GB", font=f_mono, fill=TXT_MAIN)
        mbar_x0 = pad + self._hs(9)
        mbar_x1 = pad + half_w - self._hs(9)
        mbar_y0 = ry1 - self._hs(8)
        mbar_y1 = ry1 - self._hs(4)
        d.rounded_rectangle([mbar_x0, mbar_y0, mbar_x1, mbar_y1], radius=self._hs(2), fill=CLR_TRACK)
        mw = max(self._hs(3), int(round((mbar_x1 - mbar_x0) * max(0.0, min(1.0, snap.mem_pct / 100.0)))))
        d.rounded_rectangle([mbar_x0, mbar_y0, min(mbar_x1, mbar_x0 + mw), mbar_y1], radius=self._hs(2), fill=CLR_COBALT)

        lx0 = pad + half_w + self._hs(8)
        d.rounded_rectangle([lx0, ry0, card_w - pad, ry1], radius=self._hs(8), fill=BG_WHITE, outline=BORDER_CARD, width=bw)
        d.text((lx0 + self._hs(9), ry0 + self._hs(5)), "负载 Load", font=f_ui_s, fill=TXT_MUTED)
        run_txt = f"运行 {snap.procs_run}"
        rb = d.textbbox((0, 0), run_txt, font=f_ui_s)
        d.text((card_w - pad - self._hs(9) - (rb[2] - rb[0]), ry0 + self._hs(5)), run_txt, font=f_ui_s, fill=CLR_EMERALD_DARK)
        for col_idx, (lval, llbl) in enumerate([(snap.load1, "1m"), (snap.load5, "5m"), (snap.load15, "15m")]):
            cx = lx0 + self._hs(9) + col_idx * self._hs(57)
            d.text((cx, ry0 + self._hs(19)), f"{lval:.1f}", font=f_mono, fill=TXT_MAIN)
            d.text((cx, ry0 + self._hs(33)), llbl, font=f_mono_s, fill=TXT_FAINT)

        # --- Bottom Workload Section Header (EDA Progress OR General Active Processes) ---
        py0 = self._hs(271)
        sec_user = snap.username or "当前用户"
        if is_proc_mode:
            d.text((pad, py0), f"我的活跃进程 ({sec_user})", font=self.fonts.get("ui_b", 10), fill=TXT_SUB)
            pill_txt = f"活跃×{snap.total_sim_jobs}"
            pw = d.textlength(pill_txt, font=f_ui_s) + self._hs(12)
            px0 = card_w - pad - pw
            d.rounded_rectangle(
                [px0, py0 - self._hs(1), card_w - pad, py0 + self._hs(15.5)],
                radius=self._hs(5),
                fill=BG_BLUE_SOFT,
                outline=BORDER_BLUE,
                width=bw,
            )
            d.text((px0 + self._hs(6), py0 + self._hs(0.5)), pill_txt, font=f_ui_s, fill=CLR_COBALT_DARK)
        else:
            d.text((pad, py0), f"我的仿真进度 ({sec_user})", font=self.fonts.get("ui_b", 10), fill=TXT_SUB)
            cur_rx = float(card_w - pad)
            if snap.calibre_cnt > 0:
                c_txt = f"Cal×{snap.calibre_cnt}"
                cur_rx -= d.textlength(c_txt, font=f_ui_s)
                d.text((cur_rx, py0 + self._hs(1)), c_txt, font=f_ui_s, fill=CLR_AMBER_DARK)
                cur_rx -= self._hs(8)
            if snap.virtuoso_cnt > 0:
                v_txt = f"Virt×{snap.virtuoso_cnt}"
                cur_rx -= d.textlength(v_txt, font=f_ui_s)
                d.text((cur_rx, py0 + self._hs(1)), v_txt, font=f_ui_s, fill=CLR_VIOLET)
                cur_rx -= self._hs(8)
            if snap.batch_eta_s is not None and snap.spectre_cnt > 0:
                eta_runs = [
                    ("全完约 ", "ui", 9, CLR_COBALT_DARK),
                    (f"~{fmt_duration(snap.batch_eta_s)}", "mono_b", 9, CLR_COBALT_DARK),
                ]
                pw = self._measure_runs(d, eta_runs) + self._hs(12)
                px0 = cur_rx - pw
                d.rounded_rectangle(
                    [px0, py0 - self._hs(1), cur_rx, py0 + self._hs(15.5)],
                    radius=self._hs(5),
                    fill=BG_BLUE_SOFT,
                    outline=BORDER_BLUE,
                    width=bw,
                )
                self._draw_runs(d, px0 + self._hs(6), py0 + self._hs(0.5), eta_runs)
                cur_rx = px0 - self._hs(8)
            if snap.spectre_cnt > 0:
                s_txt = f"Spectre×{snap.spectre_cnt}"
                cur_rx -= d.textlength(s_txt, font=f_ui_s)
                d.text((cur_rx, py0 + self._hs(1)), s_txt, font=f_ui_s, fill=CLR_COBALT)
            elif snap.virtuoso_cnt == 0 and snap.calibre_cnt == 0:
                idle_t = "空闲待命"
                d.text((card_w - pad - d.textlength(idle_t, font=f_ui_s), py0 + self._hs(1)), idle_t, font=f_ui_s, fill=TXT_FAINT)

        d.line([(pad, self._hs(291)), (card_w - pad, self._hs(291))], fill=DIVIDER, width=bw)

        # --- Workload Cards ---
        cur_y = base_top_h
        if not jobs:
            d.rounded_rectangle(
                [pad, cur_y, card_w - pad, cur_y + self._hs(38)],
                radius=self._hs(8),
                fill=BG_WHITE,
                outline=BORDER_CARD,
                width=bw,
            )
            if snap.connected:
                empty_msg = "当前无活跃仿真或高负载进程（服务器空闲待命）"
            elif snap.error_text:
                empty_msg = snap.error_text
                while len(empty_msg) > 10 and d.textlength(empty_msg, font=f_ui_s) > cw - self._hs(20):
                    empty_msg = empty_msg[:-2] + "…"
            else:
                empty_msg = "等待服务器数据..."
            em_w = d.textlength(empty_msg, font=f_ui_s)
            d.text(((card_w - em_w) / 2.0, cur_y + self._hs(12)), empty_msg, font=f_ui_s, fill=TXT_MUTED)
        else:
            for idx, job in enumerate(jobs):
                if is_proc_mode or job.kind == "process":
                    self._draw_process_card(d, job, pad, cur_y, card_w - pad, job_card_h)
                else:
                    self._draw_eda_job_card(card, d, job, pad, cur_y, card_w - pad, job_card_h)
                cur_y += job_card_h + (job_gap if idx + 1 < len(jobs) else 0)
            if overflow_cnt > 0:
                cur_y += self._hs(6)
                more_txt = (
                    f"另有 {overflow_cnt} 个活跃进程运行中"
                    if is_proc_mode else f"另有 {overflow_cnt} 个并发仿真任务运行中"
                )
                mw_t = d.textlength(more_txt, font=f_ui_s)
                d.text(((card_w - mw_t) / 2.0, cur_y + self._hs(2)), more_txt, font=f_ui_s, fill=TXT_MUTED)

        # --- Footer & Interactive Buttons ---
        fy = card_h - self._hs(32)
        d.line([(pad, fy - self._hs(4)), (card_w - pad, fy - self._hs(4))], fill=DIVIDER, width=bw)
        if snap.local_time > 0:
            ts_str = time.strftime("%H:%M:%S", time.localtime(snap.local_time))
            rtt_str = f" · {snap.rtt_ms:.0f}ms" if snap.connected else ""
            self._draw_runs(
                d,
                pad,
                fy + self._hs(5),
                [("更新 ", "ui", 9, TXT_MUTED), (f"{ts_str}{rtt_str}", "mono", 9, TXT_MUTED)],
            )
        else:
            d.text((pad, fy + self._hs(5)), "等待首次采样...", font=f_ui_s, fill=TXT_MUTED)

        hitboxes_hi: Dict[str, Tuple[int, int, int, int]] = {}
        btns = [("collapse", "收起")]
        if show_pin_btn:
            btns.append(("pin", "取消固定" if pinned else "固定"))
        btns.append(("refresh", "刷新"))
        btns.append(("settings", "设置"))

        bx_right = card_w - pad
        for key, label in btns:
            tb = d.textbbox((0, 0), label, font=f_ui_s)
            btn_w = (tb[2] - tb[0]) + self._hs(14)
            bx0 = bx_right - btn_w
            by0 = fy + self._hs(2)
            by1 = fy + self._hs(24)
            is_active = (key == "pin" and pinned) or (hover_btn == key)
            bg = BG_BTN_HOVER if is_active else BG_BTN
            outline = BORDER_HOVER if is_active else BORDER_CARD
            txt_c = CLR_COBALT_DARK if is_active else TXT_SUB
            d.rounded_rectangle([bx0, by0, bx_right, by1], radius=self._hs(6), fill=bg, outline=outline, width=bw)
            d.text((bx0 + self._hs(7), by0 + self._hs(4)), label, font=f_ui_s, fill=txt_c)
            hitboxes_hi[key] = (spad + bx0, spad + by0, spad + bx_right, spad + by1)
            bx_right = bx0 - self._hs(5)

        ImageDraw.Draw(card).rounded_rectangle(
            [0, 0, card_w - 1, card_h - 1],
            radius=rad,
            outline=BORDER_OUTER,
            width=max(2, int(round(1.1 * self._ss))),
        )

        rounded_card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
        rounded_card.paste(card, (0, 0), mask)
        canvas.alpha_composite(rounded_card, (spad, spad))

        out_w = max(1, int(round(total_w / self._ss)))
        out_h = max(1, int(round(total_h / self._ss)))
        final_img = canvas.resize((out_w, out_h), Image.Resampling.LANCZOS)
        hitboxes_1x = {
            k: (
                int(round(v[0] / self._ss)),
                int(round(v[1] / self._ss)),
                int(round(v[2] / self._ss)),
                int(round(v[3] / self._ss)),
            )
            for k, v in hitboxes_hi.items()
        }
        return RenderResult(image=final_img, hitboxes=hitboxes_1x)
