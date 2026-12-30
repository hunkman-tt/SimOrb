"""Pure-Python Cadence Spectre / Maestro log parser, hybrid ETA estimator, and safe process labeler.

This exact module is also sent to Linux as part of the standard-library-only
probe. Keep its syntax and imports compatible with Python 3.6.
"""

import collections
import re
from typing import Deque, Dict, List, NamedTuple, Optional, Tuple

MAX_SIM_JOBS = 9

SI_SCALE: Dict[str, float] = {
    "": 1.0,
    "m": 1e-3,
    "u": 1e-6,
    "n": 1e-9,
    "p": 1e-12,
    "f": 1e-15,
    "a": 1e-18,
    "k": 1e3,
    "K": 1e3,
    "M": 1e6,
    "G": 1e9,
}

# Match Spectre 23.1+ transient progress lines, e.g.:
#   tran: time = 214.9 ns    (569 u%), step = 1.224 ns    (3.24 u%)
#   tran: time = 10.26 ms    (27.1 %), step = 11.76 ps    (31.1 n%)
RE_TRAN = re.compile(
    r"tran:\s*time\s*=\s*([0-9.eE+-]+)\s*([a-zA-Z]*s)\s*"
    r"\(\s*([0-9.eE+-]+)\s*([a-zA-Z]?)\s*%\s*\)"
    r"(?:,\s*step\s*=\s*([0-9.eE+-]+)\s*([a-zA-Z]*s)\s*"
    r"\(\s*([0-9.eE+-]+)\s*([a-zA-Z]?)\s*%\s*\))?"
)
# Other Spectre runs print the actual stop time and a wall-clock estimate:
#   1.2 ms / 10 ms (12%)  # of steps: 150  time spent: 00:00:20  time left: 00:02:26
_NUMBER = r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
RE_TRAN_TABLE = re.compile(
    rf"^\s*({_NUMBER})\s*([afpnumkKMG]?)s\s*/\s*"
    rf"({_NUMBER})\s*([afpnumkKMG]?)s\s*"
    rf"\(\s*({_NUMBER})\s*([afpnum]?)\s*%\s*\)"
)
RE_TIME_LEFT = re.compile(
    r"\btime\s+left\s*:\s*(\d{1,6}):([0-5]\d):([0-5]\d)(?=\s|$|[,;|])", re.I
)
RE_TIME_CONTINUATION = re.compile(r"^\s*time\s+(?:spent|left)\s*:", re.I)
# Compact annotation counts *down* at each decile. The last tick is completion.
_TICKS_PER_DECILE = 7
_DOT_RULER = "".join("......" + str(n) for n in range(9, 0, -1)) + "......"
_DOT_FRAGMENT = re.compile(r"^\s*([.1-9]+)(?:\s+time\s+(?:spent|left)\s*:.*)?\s*$", re.I)
RE_PSS_ITER = re.compile(r"pss:\s*.*?(?:iteration|iter)\s*[=:#]?\s*(\d+)", re.I)
RE_HB_ITER = re.compile(r"\bhb:\s*.*?(?:iteration|iter)\s*[=:#]?\s*(\d+)", re.I)
RE_ANALYSIS_HDR = re.compile(
    r"^\s*(Transient Analysis|DC Analysis|AC Analysis|Periodic Steady-State|Harmonic Balance|"
    r"S-Parameter Analysis|Noise Analysis|Stability Analysis|Monte Carlo)\b",
    re.I,
)
RE_READING = re.compile(r"Reading file:\s*(.+)")
RE_COMPLETES = re.compile(r"spectre completes with|Total time required", re.I)

GENERIC_DIRS = {
    "psf", "netlist", "raw", "log", "logs", "sim", "out", "run", "runs",
    "simulation", "spectre", "work", "tmp", "data", "results", "maestro",
}



def parse_si_val(num_str: str, prefix: str) -> float:
    """Convert a numeric string with an optional SI prefix (e.g. 'u', 'm', 'n') into float."""
    try:
        return float(num_str) * SI_SCALE.get(prefix, 1.0)
    except Exception:
        return 0.0


def fmt_si_time(sec: Optional[float]) -> str:
    """Format seconds into compact SI notation (s, ms, us, ns, ps, fs)."""
    if sec is None or sec <= 0.0:
        return ""
    units = [
        (1.0, "s"),
        (1e-3, "ms"),
        (1e-6, "us"),
        (1e-9, "ns"),
        (1e-12, "ps"),
        (1e-15, "fs"),
    ]
    for scale, u in units:
        if sec >= scale * 0.995:
            val = sec / scale
            if val >= 100.0:
                return f"{val:.0f} {u}"
            if val >= 10.0:
                return f"{val:.1f} {u}"
            return f"{val:.2f} {u}"
    return f"{sec:.2g} s"


def fmt_sim_pair(t_now: Optional[float], t_stop: Optional[float]) -> str:
    """Format current/stop simulation time pair using a unified SI unit (e.g. '6.82 / 10.0 ms')."""
    if t_now is None or t_now < 0:
        return ""
    if t_stop is None or t_stop <= 0:
        return fmt_si_time(t_now)
    units = [
        (1.0, "s"),
        (1e-3, "ms"),
        (1e-6, "us"),
        (1e-9, "ns"),
        (1e-12, "ps"),
        (1e-15, "fs"),
    ]
    chosen_s, chosen_u = 1.0, "s"
    for scale, u in units:
        if t_stop >= scale * 0.995:
            chosen_s, chosen_u = scale, u
            break

    def _f(v: float) -> str:
        if v >= 100.0:
            return f"{v:.0f}"
        if v >= 10.0:
            return f"{v:.1f}"
        return f"{v:.2f}"

    return f"{_f(t_now / chosen_s)} / {_f(t_stop / chosen_s)} {chosen_u}"


def extract_job_name(log_path: str, cwd_path: str, comm: str) -> str:
    """Extract readable Maestro ``TB#point`` or batch case directory name from log/cwd path."""
    target = log_path or cwd_path or ""
    if target:
        parts = [p for p in target.replace("\\", "/").split("/") if p]
        # Maestro pattern: .../results/maestro/<History>/<Point>/<TestName>/psf/spectre.out
        for i, p in enumerate(parts):
            if p == "results" and i + 4 < len(parts) and parts[i + 1] == "maestro":
                pt = parts[i + 3]
                test_seg = parts[i + 4]
                if ":" in test_seg:
                    segs = [s for s in test_seg.split(":") if s]
                    tb = segs[1] if len(segs) >= 2 else (segs[0] if segs else comm)
                else:
                    tb = test_seg
                if pt.isdigit():
                    return f"{tb}#{pt}"
                return tb
        dir_parts = parts[:-1] if log_path else parts
        for seg in reversed(dir_parts):
            low = seg.lower()
            if low in GENERIC_DIRS:
                continue
            if seg.startswith("Interactive.") or seg.startswith("ExplorerRun."):
                continue
            return seg
    return comm


def _time_left_s(lines: List[str], idx: int) -> Optional[int]:
    # Bind the clock to this progress row, including a wrapped timing field.
    for pos in range(idx, min(idx + 3, len(lines))):
        if pos > idx and not RE_TIME_CONTINUATION.match(lines[pos]):
            break
        clock = RE_TIME_LEFT.search(lines[pos])
        if clock:
            hours, minutes, seconds = map(int, clock.groups())
            return hours * 3600 + minutes * 60 + seconds
    return None


def _compact_progress(lines: List[str], start: int, log_mtime: float) -> Optional[Dict[str, object]]:
    """Reassemble a transient ruler split by newlines and file-open messages."""
    parts = []
    last = None
    for pos in range(start, len(lines)):
        fragment = _DOT_FRAGMENT.match(lines[pos])
        if fragment:
            parts.append(fragment.group(1))
            last = pos
    marks = "".join(parts)
    # Require a landmark, so ellipses and runs of punctuation are not progress.
    if last is None or not any(ch.isdigit() for ch in marks):
        return None
    offset = _DOT_RULER.find(marks)
    if offset < 0 or (offset and start):
        return None
    # A 10 KiB tail may start partway through a ruler. Without a transient
    # header require two correctly spaced, consecutive descending landmarks.
    if not start and sum(ch.isdigit() for ch in marks) < 2:
        return None
    return {
        "stage": "tran", "stage_detail": "瞬态仿真",
        "pct": (offset + len(marks)) * 10.0 / _TICKS_PER_DECILE,
        "pct_approx": True, "eta_s": _time_left_s(lines, last),
        "sim_time_s": None, "t_stop_s": None, "step_s": None,
        "step_pct": None, "log_mtime": log_mtime,
    }


def parse_spectre_tail_text(chunk: str, log_mtime: float = 0.0) -> Dict[str, object]:
    """Parse the trailing chunk (<=10 KB) of a ``spectre.out`` log."""
    lines = chunk.splitlines()
    tran_match = None
    # A new analysis supersedes the previous transient even within one tail.
    for idx in range(len(lines) - 1, -1, -1):
        line = lines[idx]
        tran_match = RE_TRAN_TABLE.match(line) or RE_TRAN.search(line)
        if tran_match:
            break
        header = RE_ANALYSIS_HDR.match(line)
        if header and header.group(1).lower().startswith("transient"):
            compact = _compact_progress(lines, idx + 1, log_mtime)
            if compact:
                return compact
        if header or RE_PSS_ITER.search(line) or RE_HB_ITER.search(line):
            break
        if RE_COMPLETES.search(line):
            return {
                "stage": "done",
                "stage_detail": "收尾写出中",
                "pct": 100.0,
                "sim_time_s": None,
                "t_stop_s": None,
                "step_s": None,
                "step_pct": None,
                "log_mtime": log_mtime,
            }
    else:
        compact = _compact_progress(lines, 0, log_mtime)
        if compact:
            return compact

    if tran_match is not None:
        step_s = None
        step_pct = None
        if tran_match.re is RE_TRAN_TABLE:
            t_num, t_pref, stop_num, stop_pref, p_num, p_pref = tran_match.groups()
            sim_time_s = parse_si_val(t_num, t_pref)
            t_stop_s = parse_si_val(stop_num, stop_pref)
        else:
            t_num, t_unit, p_num, p_pref, s_num, s_unit, sp_num, sp_pref = tran_match.groups()
            sim_time_s = parse_si_val(t_num, t_unit[:-1])
            t_stop_s = None
            if s_num is not None:
                step_s = parse_si_val(s_num, s_unit[:-1])
                step_pct = parse_si_val(sp_num, sp_pref)

        pct = max(0.0, min(100.0, parse_si_val(p_num, p_pref)))
        if t_stop_s is None and pct > 1e-9 and sim_time_s > 0.0:
            t_stop_s = sim_time_s / (pct / 100.0)
        eta_s = _time_left_s(lines, idx)

        return {
            "stage": "tran" if eta_s is not None or pct >= 0.5 else "tran_init",
            "stage_detail": "瞬态仿真",
            "pct": pct,
            "eta_s": eta_s,
            "sim_time_s": sim_time_s,
            "t_stop_s": t_stop_s,
            "step_s": step_s,
            "step_pct": step_pct,
            "log_mtime": log_mtime,
        }

    for idx in range(len(lines) - 1, -1, -1):
        ln = lines[idx]
        mp = RE_PSS_ITER.search(ln)
        if mp:
            return {
                "stage": "pss",
                "stage_detail": f"PSS 迭代 #{mp.group(1)}",
                "pct": None, "sim_time_s": None, "t_stop_s": None,
                "step_s": None, "step_pct": None, "log_mtime": log_mtime,
            }
        mh = RE_HB_ITER.search(ln)
        if mh:
            return {
                "stage": "pss",
                "stage_detail": f"HB 迭代 #{mh.group(1)}",
                "pct": None, "sim_time_s": None, "t_stop_s": None,
                "step_s": None, "step_pct": None, "log_mtime": log_mtime,
            }
        ma = RE_ANALYSIS_HDR.search(ln)
        if ma:
            tag = ma.group(1).lower()
            if "transient" in tag:
                return {
                    "stage": "tran_init", "stage_detail": "瞬态初始化",
                    "pct": 0.0, "sim_time_s": 0.0, "t_stop_s": None,
                    "step_s": None, "step_pct": None, "log_mtime": log_mtime,
                }
            if "periodic" in tag:
                return {
                    "stage": "pss", "stage_detail": "PSS 求解中",
                    "pct": None, "sim_time_s": None, "t_stop_s": None,
                    "step_s": None, "step_pct": None, "log_mtime": log_mtime,
                }
            if "harmonic" in tag:
                return {
                    "stage": "pss", "stage_detail": "HB 求解中",
                    "pct": None, "sim_time_s": None, "t_stop_s": None,
                    "step_s": None, "step_pct": None, "log_mtime": log_mtime,
                }
            if "dc" in tag:
                return {
                    "stage": "dc", "stage_detail": "DC 工作点",
                    "pct": None, "sim_time_s": None, "t_stop_s": None,
                    "step_s": None, "step_pct": None, "log_mtime": log_mtime,
                }
            if "ac" in tag:
                return {
                    "stage": "ac", "stage_detail": "AC 扫描中",
                    "pct": None, "sim_time_s": None, "t_stop_s": None,
                    "step_s": None, "step_pct": None, "log_mtime": log_mtime,
                }
            return {
                "stage": "other", "stage_detail": ma.group(1)[:14],
                "pct": None, "sim_time_s": None, "t_stop_s": None,
                "step_s": None, "step_pct": None, "log_mtime": log_mtime,
            }
        if RE_READING.search(ln):
            return {
                "stage": "init", "stage_detail": "加载网表/模型",
                "pct": None, "sim_time_s": None, "t_stop_s": None,
                "step_s": None, "step_pct": None, "log_mtime": log_mtime,
            }

    return {
        "stage": "init", "stage_detail": "初始化中",
        "pct": None, "sim_time_s": None, "t_stop_s": None,
        "step_s": None, "step_pct": None, "log_mtime": log_mtime,
    }


class ETAUpdate(NamedTuple):
    stage: str
    eta_s: Optional[float]
    slow_step: bool


class HybridETAEstimator:
    """Hybrid overall + 90s sliding-window rate estimator with EMA smoothing and stall detection."""

    def __init__(self) -> None:
        self.samples: Deque[Tuple[float, float]] = collections.deque(maxlen=60)
        self.last_pct: Optional[float] = None
        self.last_move_t: Optional[float] = None
        self.ema_rate: Optional[float] = None
        self.tran_first_t: Optional[float] = None
        self.tran_first_pct: Optional[float] = None

    def update(
        self,
        pct: float,
        elapsed_s: float,
        pcores: float,
        now_mono: float,
    ) -> ETAUpdate:
        if self.tran_first_t is None:
            self.tran_first_t = now_mono
            self.tran_first_pct = pct
            self.last_pct = pct
            self.last_move_t = now_mono

        # Reset estimator if a second transient analysis begins in the same process
        if self.last_pct is not None and pct + 2.0 < self.last_pct:
            self.samples.clear()
            self.last_pct = pct
            self.ema_rate = None
            self.tran_first_t = now_mono
            self.tran_first_pct = pct
            self.last_move_t = now_mono

        if self.last_pct is None or pct > self.last_pct + 1e-6:
            self.last_pct = pct
            self.last_move_t = now_mono

        self.samples.append((now_mono, pct))
        while len(self.samples) > 2 and (now_mono - self.samples[0][0]) > 90.0:
            self.samples.popleft()

        if self.tran_first_pct is not None and self.tran_first_pct < 0.5:
            tran_elapsed = max(1.0, now_mono - self.tran_first_t)
        else:
            setup_est = min(4.0, elapsed_s * 0.15)
            tran_elapsed = max(1.0, elapsed_s - setup_est)

        eta_s: Optional[float] = None
        stage = "tran_init"

        if pct >= 0.5 and elapsed_s >= 6.0:
            r_overall = pct / tran_elapsed
            r_blend = r_overall

            if len(self.samples) >= 3:
                t0_w, p0_w = self.samples[0]
                dt_w = now_mono - t0_w
                dp_w = pct - p0_w
                if dt_w >= 12.0 and dp_w > 0.02:
                    r_recent = dp_w / dt_w
                    r_blend = 0.45 * r_overall + 0.55 * r_recent
                elif dt_w >= 12.0 and dp_w <= 0.005:
                    stall_sec = now_mono - (self.last_move_t if self.last_move_t is not None else now_mono)
                    decay = tran_elapsed / (tran_elapsed + stall_sec)
                    r_blend = r_overall * max(0.25, decay)

            if self.ema_rate is None:
                self.ema_rate = r_blend
            else:
                self.ema_rate = 0.32 * r_blend + 0.68 * self.ema_rate

            eff_rate = max(1e-6, self.ema_rate)
            raw_eta = max(0.0, (100.0 - pct) / eff_rate)
            eta_s = min(raw_eta, 7.0 * 86400.0)
            stage = "tran"

        stall_dur = now_mono - (self.last_move_t if self.last_move_t is not None else now_mono)
        slow_step = bool(pct > 0.5 and pcores >= 0.5 and stall_dur >= 25.0)
        return ETAUpdate(stage=stage, eta_s=eta_s, slow_step=slow_step)


# Client compatibility API
def extract_process_label(comm: str, cmdline_args: List[str]) -> str:
    """Compatibility API. Never infer display names from command arguments."""
    return comm
