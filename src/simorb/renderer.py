"""Frost Porcelain orb and detail panel, supersampled at twice the display resolution."""

from __future__ import annotations

import os
import sys
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from simorb.config import get_user_fonts_dir
from simorb.telemetry import MAX_SIM_JOBS, JobItem, ServerSnapshot
from simorb.theme import (
    AMBER,
    BAND,
    BLUE,
    BLUE_TEXT,
    BORDER,
    GREEN,
    INK,
    LINE,
    ORANGE,
    RED,
    SLATE,
    SOFT,
    TRACK,
    WARN,
    WHITE,
    server_icon,
)


def load_tier_color(pct: float) -> str:
    if pct < 40:
        return GREEN
    if pct < 75:
        return WARN
    return ORANGE if pct < 90 else RED


def _orb_status(status: str) -> str:
    for token, label in (
        ("配置", "配置"),
        ("认证", "认证"),
        ("口令", "认证"),
        ("指纹", "指纹"),
        ("未知", "指纹"),
        ("重连", "重连"),
        ("超时", "超时"),
        ("拒绝", "拒绝"),
        ("异常", "异常"),
        ("错误", "错误"),
        ("采集", "采集"),
        ("失败", "失败"),
    ):
        if token in status:
            return label
    return "连接"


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

    def __init__(self, render_scale: float = 2.0, font_path: Optional[Path] = None) -> None:
        self.render_scale = max(1.0, render_scale)
        local_dirs, sys_dir = _font_search_dirs()

        reg_cands = [d / "HarmonyOS_Sans_SC_Regular.ttf" for d in local_dirs]
        med_cands = [d / "HarmonyOS_Sans_SC_Medium.ttf" for d in local_dirs]
        bld_cands = [d / "HarmonyOS_Sans_SC_Bold.ttf" for d in local_dirs]

        if sys_dir is not None and sys_dir.is_dir():
            reg_cands.extend(
                [
                    sys_dir / "Noto Sans SC (TrueType).otf",
                    sys_dir / "msyh.ttc",
                    sys_dir / "segoeui.ttf",
                ]
            )
            med_cands.extend(
                [
                    sys_dir / "Noto Sans SC Medium (TrueType).otf",
                    sys_dir / "msyhbd.ttc",
                    sys_dir / "seguisb.ttf",
                ]
            )
            bld_cands.extend(
                [
                    sys_dir / "Noto Sans SC Bold (TrueType).otf",
                    sys_dir / "msyhbd.ttc",
                    sys_dir / "segoeuib.ttf",
                ]
            )

        self._regular = _pick_font_path(reg_cands)
        self._medium = _pick_font_path(med_cands) or self._regular
        self._bold = _pick_font_path(bld_cands) or self._medium
        if font_path is not None:
            self._regular = self._medium = self._bold = str(font_path)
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
        path = {
            "ui": self._regular,
            "ui_b": self._medium,
            "mono": self._regular,
            "mono_b": self._bold,
        }.get(kind, self._regular)
        key = (path, px)
        if key in self._cache:
            return self._cache[key]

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


class _Canvas:
    """Draw in logical coordinates, align text by its visible centre."""

    def __init__(self, renderer: TelemetryRenderer, image: Image.Image) -> None:
        self.f = renderer.fonts
        self.u = renderer._hs
        self.scale = renderer._rscale
        self.image = image
        self.d = ImageDraw.Draw(image)

    def width(self, text, size, face="ui"):
        return self.d.textlength(text, font=self.f.get(face, size)) / self.scale

    def fit(self, text, size, face, width):
        if self.width(text, size, face) <= width:
            return text
        if self.width("…", size, face) > width:
            return ""
        low, high = 0, len(text)
        while high - low > 1:
            mid = (low + high) // 2
            if self.width(text[:mid] + "…", size, face) <= width:
                low = mid
            else:
                high = mid
        return text[:low] + "…"

    def text(self, x, cy, text, size=10, color=INK, face="ui", align="left", limit=None):
        if limit is not None:
            text = self.fit(text, size, face, limit)
        font = self.f.get(face, size)
        length = self.width(text, size, face)
        if align == "right":
            x -= length
        elif align == "center":
            x -= length / 2
        _, top, _, bottom = self.d.textbbox((0, 0), text, font=font)
        self.d.text((self.u(x), self.u(cy) - (top + bottom) / 2), text, font=font, fill=color)
        return x if align == "right" else x + length

    def box(self, x, y, right, bottom, radius, fill, stroke=None, weight=1):
        self.d.rounded_rectangle(
            (self.u(x), self.u(y), self.u(right) - 1, self.u(bottom) - 1),
            radius=self.u(radius),
            fill=fill,
            outline=stroke,
            width=max(1, self.u(weight)),
        )

    def line(self, x, y, right, bottom, color=LINE, weight=1):
        self.d.line(tuple(map(self.u, (x, y, right, bottom))), color, max(1, self.u(weight)))

    def dot(self, x, y, radius, color):
        self.d.ellipse(
            (
                self.u(x - radius),
                self.u(y - radius),
                self.u(x + radius) - 1,
                self.u(y + radius) - 1,
            ),
            fill=color,
        )

    def bar(self, x, y, width, height, ratio, color, total=None):
        # Mask the whole track once to preserve small non-zero segments.
        u = self.u
        w, h = u(width), u(height)
        strip = Image.new("RGBA", (w, h), TRACK)
        for fraction, tone in ((total, AMBER), (ratio, color)):
            if fraction is not None and fraction > 0:
                end = min(w, max(1, round(fraction * w)))
                strip.paste(tone, (0, 0, end, h))
        mask = Image.new("L", (w, h))
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=255)
        self.image.paste(strip, (u(x), u(y)), mask)


def _header(c: _Canvas, s: ServerSnapshot, refresh: float, paused: bool) -> None:
    c.image.alpha_composite(server_icon(c.u(31)), (c.u(17), c.u(13)))
    active = s.connected and not paused
    state = "已暂停" if paused else (f"每 {refresh:g} 秒更新" if active else s.status_text or "连接中")
    if s.is_demo:
        state = "演示 · " + state
    left = c.text(392, 20, state, 10, GREEN if active else WARN, "ui_b", "right", 117)
    c.dot(left - 8, 20, 3, "#0C9673" if active else AMBER)
    host = s.hostname or s.host or "SimOrb"
    end = c.text(58, 20, host, 14, INK, "mono_b", limit=left - 80)
    if s.host and s.host != host and c.width(s.host, 10) <= left - end - 28:
        c.text(end + 8, 20, s.host, 10, SOFT)
    model = s.cpu_model.removesuffix(" Processor").removesuffix(f" {s.physical_cores}-Core")
    meta = [
        s.username,
        model,
        f"{s.physical_cores} 核 / {s.logical_cpus} 线程" if s.connected else "",
    ]
    c.text(58, 39, "  ·  ".join(filter(None, meta)) or "等待首次采样", 10, SOFT, limit=334)
    c.line(18, 56, 392, 56)


def _allocation(c: _Canvas, s: ServerSnapshot) -> None:
    c.text(18, 74, "空闲核数", 10, SOFT, "ui_b")
    end = c.text(17, 98, _fmt_cores(s.idle_cores), 24, INK, "mono_b", limit=95)
    suffix = f" / {s.logical_cpus}"
    if end + c.width(suffix, 11) < 139:
        c.text(end + 2, 102, suffix, 11, SOFT)
    c.line(144, 71, 144, 109)
    for x, label, value, tone, marker in (
        (164, "总占用", s.total_cores, INK, None),
        (247, "我的", s.my_cores, BLUE_TEXT, BLUE),
        (329, "其他", s.other_cores, INK, AMBER),
    ):
        if marker:
            c.box(x, 71, x + 7, 78, 2, marker)
        c.text(x + (12 if marker else 0), 74.5, label, 10, SOFT, "ui_b")
        size = 16 if c.width(_fmt_cores(value), 16, "mono_b") < 64 else 12
        c.text(x, 100, _fmt_cores(value), size, tone, "mono_b", limit=64)
    n = max(s.logical_cpus, 1)
    c.bar(18, 121, 374, 7, s.my_cores / n, BLUE, (s.my_cores + s.other_cores) / n)


def _trend(c: _Canvas, s: ServerSnapshot, totals: deque, mine: deque, refresh: float) -> None:
    c.text(18, 151, "CPU 占用", 12, INK, "mono_b")
    pos = 392
    for name, value, tone, solid in (
        ("我的", s.my_pct, BLUE_TEXT, False),
        ("整机", s.total_pct, SLATE, True),
    ):
        pos = c.text(pos, 151, f"{value:.1f}%", 11, tone, "mono_b", "right")
        pos = c.text(pos - 4, 151, name, 10, SOFT, "ui", "right")
        if solid:
            c.dot(pos - 8, 151, 3.2, tone)
        else:
            c.box(pos - 11, 148, pos - 5, 154, 1, tone)
        pos -= 26
    seconds = round(len(totals) * refresh)
    if seconds:
        c.text(84, 151, f"近 {seconds} 秒", 10, SOFT, limit=pos - 84)

    top, base, end = 173, 219, 350
    for y, label in ((top, "100%"), ((top + base) / 2, "50%"), (base, "0%")):
        c.text(392, y, label, 9, SOFT, align="right")
        c.line(18, y, end, y, LINE if y == base else "#E9EEF6", 0.75)
    if len(totals) < 2:
        c.text(184, 196, "正在采集趋势…", 10, SOFT, align="center")
        return
    for data, color, tint, circle in (
        (totals, SLATE, "#EDF2F8", True),
        (mine, BLUE, "#D9E9FF", False),
    ):
        values = list(data)[-len(totals) :]
        if not values:
            continue
        points = [
            (
                c.u(end - i * (end - 18) / (len(totals) - 1)),
                c.u(base - (base - top) * min(100, max(0, v)) / 100),
            )
            for i, v in enumerate(reversed(values))
        ]
        x, y = points[0]
        if len(points) > 1:
            c.d.polygon([(x, c.u(base))] + points + [(points[-1][0], c.u(base))], fill=tint)
            c.d.line(points, fill=color, width=c.u(1.6), joint="curve")
        yy = y / c.scale
        if circle:
            c.dot(end, yy, 4.3, WHITE)
            c.dot(end, yy, 3, color)
        else:
            c.box(end - 4, yy - 4, end + 4, yy + 4, 1, WHITE)
            c.box(end - 3, yy - 3, end + 3, yy + 3, 1, color)


def _system_stats(c: _Canvas, s: ServerSnapshot) -> None:
    c.box(12, 232, 398, 282, 9, BAND)
    c.line(191, 242, 191, 272, "#D9E2EF")
    c.text(22, 246, "内存", 10, SOFT, "ui_b")
    c.text(179, 246, f"{s.mem_pct:.1f}%", 10, INK, "mono_b", "right")
    c.text(22, 265, f"{s.mem_used_gb:.0f} / {s.mem_total_gb:.0f} GB", 11, INK, "mono_b", limit=156)
    c.bar(22, 275, 156, 2.5, s.mem_pct / 100, SLATE)
    c.text(205, 246, "平均负载", 10, SOFT, "ui_b")
    c.text(388, 246, f"{s.procs_run} 个运行中", 10, SOFT, align="right", limit=116)
    for x, val, tag in ((205, s.load1, "1m"), (266, s.load5, "5m"), (326, s.load15, "15m")):
        stop = c.text(x, 266, tag, 9, SOFT)
        c.text(stop + 4, 266, f"{val:.1f}", 10, INK, "mono_b", limit=x + 62 - stop - 4)


def batch_eta_summary(s: ServerSnapshot) -> tuple[str, str]:
    """The probe reports the maximum of available estimates, not a deadline for all jobs."""
    if s.batch_eta_s is None:
        return "", ""
    count = max(s.total_sim_jobs, len(s.sim_jobs))
    known = sum(j.eta_s is not None for j in s.sim_jobs)
    scope = f"{known}/{count} 项可估" if count and count == len(s.sim_jobs) else "已估时任务"
    return scope, "最长约 " + fmt_duration(s.batch_eta_s)


def _jobs_header(c: _Canvas, s: ServerSnapshot, count: int) -> None:
    if s.jobs_mode == "process":
        c.text(18, 303, f"活跃进程  {count}", 12, INK, "mono_b", limit=154)
        for x, label in ((253, "占核"), (320, "内存"), (392, "已运行")):
            c.text(x, 303, label, 10, SOFT, align="right")
        return
    end = c.text(18, 303, "仿真进度", 12, INK, "mono_b")
    right = 392
    scope, estimate = batch_eta_summary(s)
    if estimate:
        right = c.text(right, 303, estimate, 11, BLUE_TEXT, "mono_b", "right")
        right = c.text(right - 7, 303, scope, 10, SOFT, "ui", "right")
    names = (("Spectre", s.spectre_cnt), ("Virt", s.virtuoso_cnt), ("Cal", s.calibre_cnt))
    detail = "  ".join(f"{name} ×{n}" for name, n in names if n)
    c.text(end + 10, 303, detail, 10, SOFT, limit=right - end - 18)


def _process(c: _Canvas, j: JobItem, y: int) -> None:
    c.text(18, y + 13, j.name, 11, INK, "mono_b", limit=173)
    comm = f"   {j.comm}" if j.comm != j.name else ""
    c.text(18, y + 30, f"PID {j.pid}   ·   {j.nlwp} 线程{comm}", 10, SOFT, limit=172)
    c.text(253, y + 21, f"{j.cores:.1f}", 12, BLUE_TEXT, "mono_b", "right", 57)
    c.text(320, y + 21, _fmt_mem_mb(j.rss_mb), 11, INK, "ui_b", "right", 62)
    c.text(392, y + 21, fmt_duration(j.elapsed_s), 11, INK, "ui", "right", 65)


def _simulation(c: _Canvas, j: JobItem, y: int, height: int) -> None:
    slow, done = j.slow_step, j.stage == "done"
    tone = GREEN if done else WARN if slow else BLUE_TEXT
    known = done or (j.pct is not None and j.stage in ("tran", "tran_init"))
    compact = known and height < 59
    title_y = y + (12 if compact else 14)
    right = 392
    if known:
        pct = 100 if done else j.pct
        label = "100%" if done else "<0.1%" if 0 < pct < 0.1 else f"{pct:.1f}%"
        if j.pct_approx and not done:
            label = "≈" + label
        right = c.text(right, title_y, label, 12, tone, "mono_b", "right")
        if j.sim_time_str:
            right = c.text(right - 10, title_y, j.sim_time_str, 10, SOFT, "ui", "right", 94)
        c.bar(18, title_y + (11 if compact else 13), 374, 4.5, pct / 100, GREEN if done else AMBER if slow else BLUE)
    else:
        phase = j.stage_detail or {"init": "初始化", "pss": "PSS", "dc": "DC", "ac": "AC"}.get(
            j.stage, "运行中"
        )
        right = c.text(right, y + 14, phase, 11, SLATE, "ui_b", "right", 142)

    if slow:
        label = ("慢步长  " + j.step_str).strip()
        if c.width(label, 9, "ui_b") > 85:
            label = "慢步长"
        right -= 10
        w = c.width(label, 9, "ui_b") + 12
        c.box(right - w, title_y - 9, right, title_y + 9, 5, "#FFF0D6")
        c.text(right - w + 6, title_y, label, 9, WARN, "ui_b")
        right -= w
    pid = f"#{j.pid}"
    space = right - c.width(pid, 9) - 31
    name = j.name
    base, mark, point = name.rpartition("#")
    if mark and point.isdigit() and c.width(name, 11, "mono_b") > space:
        # Keep the sweep point that distinguishes otherwise identical runs.
        suffix = mark + point
        if c.width(suffix, 11, "mono_b") < space / 2:
            name = c.fit(base, 11, "mono_b", space - c.width(suffix, 11, "mono_b") - 1) + suffix
    name_end = c.text(18, title_y, name, 11, INK, "mono_b", limit=space)
    c.text(name_end + 5, title_y, pid, 9, SOFT)
    if done:
        tail = "已完成"
    elif j.eta_s is not None:
        tail = f"剩约 {fmt_duration(j.eta_s)}"
    elif j.stage == "tran_init":
        tail = "估算中"
    else:
        tail = "暂无估时"
        tone = SOFT
    cy = y + height - (12 if compact else 14)
    left = c.text(392, cy, tail, 10, tone, "mono_b" if known else "ui", "right")
    resources = f"{j.cores:.1f} 核   ·   {j.nlwp} 线程   ·   {_fmt_mem_mb(j.rss_mb)}"
    elapsed = f"已用 {fmt_duration(j.elapsed_s)}"
    if not done and j.eta_s is not None:
        projected = elapsed + f" / 约 {fmt_duration(j.elapsed_s + j.eta_s)}"
        if c.width(resources, 10) + c.width(projected, 10) <= left - 42:
            elapsed = projected
    left = c.text(left - 10, cy, elapsed, 10, SOFT, "ui", "right")
    c.text(18, cy, resources, 10, SOFT, limit=left - 30)


def _footer(
    c: _Canvas, s: ServerSnapshot, y: int, hover: str, show_pin: bool, pinned: bool
) -> dict[str, tuple[float, float, float, float]]:
    c.box(0, y, 410, y + 42, 0, BAND)
    c.line(0, y, 410, y)
    actions = [("collapse", "收起")]
    if show_pin:
        actions.append(("pin", "取消固定" if pinned else "固定"))
    actions.extend([("refresh", "刷新"), ("settings", "设置")])
    right, boxes = 399, {}
    for key, label in actions:
        width = max(46, c.width(label, 10, "ui_b") + 18)
        on = hover == key or (key == "pin" and pinned)
        if on or key == "collapse":
            c.box(
                right - width,
                y + 7,
                right,
                y + 35,
                7,
                "#E0EDFF" if on else WHITE,
                "#9ABDF5" if on else "#D4DDE9",
            )
        c.text(
            right - width / 2,
            y + 21,
            label,
            10,
            BLUE_TEXT if on or key == "collapse" else SLATE,
            "ui_b",
            "center",
        )
        boxes[key] = (right - width, y + 7, right, y + 35)
        right -= width + 5
    stamp = (
        time.strftime("%H:%M:%S", time.localtime(s.local_time)) + " 更新" if s.local_time else "等待采样"
    )
    if s.connected and s.rtt_ms:
        stamp += f"   ·   {s.rtt_ms:.0f} ms"
    c.text(18, y + 21, stamp, 10, SOFT, limit=right - 18)
    return boxes


class TelemetryRenderer:
    """DPI-aware renderer shared by the Windows and Linux frontends."""

    ORB_CANVAS = 74
    ORB_DIAMETER = 56
    DETAIL_CARD_W = 410
    DETAIL_SHADOW_PAD = 10
    MAX_VISIBLE_JOBS = MAX_SIM_JOBS
    SUPERSAMPLE = 2

    def __init__(self, scale: float = 1.0, *, font_path: Optional[Path] = None) -> None:
        self.scale = max(1.0, scale)
        self._ss = self.SUPERSAMPLE
        self._rscale = self.scale * self._ss
        self.fonts = FontCache(render_scale=self._rscale, font_path=font_path)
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

    def render_orb(
        self,
        snap: ServerSnapshot,
        expanded: bool,
        paused: bool,
        hovered: bool,
    ) -> RenderResult:
        """Compose a 56 px face and concentric utilization arcs with a soft outer shadow."""
        size = self._hs(self.ORB_CANVAS)
        pad = (size - self._hs(self.ORB_DIAMETER)) // 2
        active = expanded or hovered
        canvas = Image.new("RGBA", (size, size))
        offset = self._hs(2.5)
        ImageDraw.Draw(canvas).ellipse(
            (pad + 1, pad + offset, size - pad - 2, size - pad + offset - 1),
            fill=(23, 47, 82, 68 if active else 50),
        )
        canvas = canvas.filter(ImageFilter.GaussianBlur(self._hs(3.5)))

        # Another 2x pass for curves. All arcs share the track's exact outer edge.
        face = Image.new("RGBA", (2 * size, 2 * size))
        ring = ImageDraw.Draw(face)

        def bounds(inset: float) -> tuple[int, int, int, int]:
            left = 2 * pad + round(2 * self._rscale * inset)
            right = 2 * size - left - 1
            return left, left, right, right

        ring.ellipse(
            bounds(0),
            fill=WHITE,
            outline="#88B1F9" if active else BORDER,
            width=round(2 * self._rscale * (1.25 if active else 0.85)),
        )
        track = bounds(2.85)
        weight = round(2 * self._rscale * 2.9)
        ring.ellipse(track, outline=TRACK, width=weight)
        if paused:
            ring.arc(track, -90, 270, fill="#ACBDCF", width=weight)
        elif not snap.connected:
            ring.arc(track, -90, 20, fill=AMBER, width=weight)
        else:
            denom = max(1, snap.logical_cpus)
            mine = min(1, max(0, snap.my_cores / denom))
            busy = min(1, mine + max(0, snap.other_cores / denom))
            if busy > mine:
                ring.arc(track, -90 + mine * 360, -90 + busy * 360, fill=AMBER, width=weight)
            if mine:
                ring.arc(track, -90, -90 + mine * 360, fill=BLUE, width=weight)
        canvas.alpha_composite(face.resize((size, size), Image.Resampling.LANCZOS))

        c = _Canvas(self, canvas)
        mid = self.ORB_CANVAS / 2
        if paused or not snap.connected:
            status = "暂停" if paused else _orb_status(snap.status_text)
            c.text(mid, mid, status, 11, SOFT if paused else WARN, "ui_b", "center")
        else:
            pct = max(0.0, min(100.0, snap.total_pct))
            label = "100" if pct >= 99.95 else f"{pct:.1f}"
            # Fit the widest digits including the percent sign without touching the ring.
            gap = 0.8
            suffix = c.width("%", 9, "ui_b")
            font_size = 14
            while font_size > 9 and c.width(label, font_size, "mono_b") + gap + suffix > 41:
                font_size -= 1
            width = c.width(label, font_size, "mono_b") + gap + suffix
            end = c.text(mid - width / 2, mid, label, font_size, load_tier_color(pct), "mono_b")
            c.text(end + gap, mid + 1, "%", 9, SOFT, "ui_b")
        return RenderResult(canvas.resize(self.orb_size(), Image.Resampling.LANCZOS), {})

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
        *,
        max_height: int | None = None,
    ) -> RenderResult:
        jobs = snap.sim_jobs[: self.MAX_VISIBLE_JOBS] if snap.connected else []
        count = max(len(jobs), snap.total_sim_jobs)
        rows = []
        progress_height = 51 if len(jobs) > 6 else 59
        for job in jobs:
            process = snap.jobs_mode == "process" or job.kind == "process"
            height = progress_height if job.stage in ("tran", "tran_init", "done") else 47
            rows.append((job, process, 43 if process else height))
        y = 319 if jobs else 282 if snap.connected else 56
        pad = self.DETAIL_SHADOW_PAD
        footer_y = y + (sum(row[2] for row in rows) if rows else 66)
        # Do not push the buttons below the taskbar on short or high-DPI desktops.
        if max_height is not None:
            while (
                len(rows) > 1
                and self.s(footer_y + (24 if len(rows) < count else 0) + 42 + pad * 2) > max_height
            ):
                footer_y -= rows.pop()[2]
        extra = count - len(rows) if rows else 0
        if extra:
            footer_y += 24
        h = footer_y + 42
        u = self._hs
        panel = Image.new("RGBA", (u(self.DETAIL_CARD_W), u(h)), WHITE)
        c = _Canvas(self, panel)
        _header(c, snap, refresh_sec, paused)
        if snap.connected:
            _allocation(c, snap)
            _trend(c, snap, total_hist, my_hist, refresh_sec)
            _system_stats(c, snap)
        if jobs:
            _jobs_header(c, snap, count)
            for j, process, height in rows:
                c.line(18, y, 392, y)
                if process:
                    _process(c, j, y)
                else:
                    _simulation(c, j, y, height)
                y += height
            if extra:
                c.text(205, y + 10, f"另有 {extra} 项运行中", 10, SOFT, align="center")
        else:
            msg = "当前没有活跃任务" if snap.connected else snap.error_text or "等待服务器数据…"
            c.text(205, y + 33, msg, 11, SOFT if snap.connected else WARN, align="center", limit=372)
        buttons = _footer(c, snap, footer_y, hover_btn, show_pin_btn, pinned)
        bounds = (0, 0, panel.width - 1, panel.height - 1)
        c.d.rounded_rectangle(bounds, radius=u(16), outline=BORDER, width=u(0.8))
        if panel.size not in self._shadow_cache:
            mask = Image.new("L", panel.size)
            ImageDraw.Draw(mask).rounded_rectangle(bounds, radius=u(16), fill=255)
            shadow = Image.new("RGBA", (panel.width + 2 * u(pad), panel.height + 2 * u(pad)))
            ImageDraw.Draw(shadow).rounded_rectangle(
                (u(pad + 1), u(pad + 4), u(pad - 1) + panel.width, u(pad + 2) + panel.height),
                radius=u(16),
                fill=(23, 47, 82, 45),
            )
            if len(self._shadow_cache) >= 2:
                self._shadow_cache.pop(next(iter(self._shadow_cache)))
            self._shadow_cache[panel.size] = (shadow.filter(ImageFilter.GaussianBlur(u(4))), mask)
        shadow, mask = self._shadow_cache[panel.size]
        img = shadow.copy()
        img.paste(panel, (u(pad), u(pad)), mask)
        final = img.resize(
            (self.s(self.DETAIL_CARD_W + pad * 2), self.s(h + pad * 2)), Image.Resampling.LANCZOS
        )
        boxes = {name: tuple(self.s(v + pad) for v in box) for name, box in buttons.items()}
        return RenderResult(final, boxes)
