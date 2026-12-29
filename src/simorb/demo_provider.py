"""Offline high-fidelity dynamic Demo telemetry provider for ``simorb --demo``.

Uses strictly synthetic hostnames, RFC 5737 documentation IPs (192.0.2.x / 198.51.100.x),
and generic demo workloads so users can experience SimOrb safely and export clean screenshots.
"""

from __future__ import annotations

import math
import threading
import time
from typing import Callable, List, Optional, Tuple

from simorb.collector import JobItem, ServerSnapshot
from simorb.spectre_parser import fmt_sim_pair

DEMO_MODES = ("eda", "general")


def build_demo_history(mode: str = "eda", points: int = 48) -> Tuple[List[float], List[float]]:
    """Generate realistic pre-warmed CPU% history curves for immediate visual clarity."""
    n = max(10, int(points))
    total_hist: List[float] = []
    my_hist: List[float] = []
    for i in range(n):
        phase = i * 0.24
        if mode == "general":
            my_v = 31.5 + 3.8 * math.sin(phase * 0.7) + 1.4 * math.cos(phase * 1.3)
            other_v = 18.0 + 4.5 * math.sin(phase * 0.4 + 1.1)
        else:
            my_v = 22.0 + 1.8 * math.sin(phase * 0.6) + 0.9 * math.cos(phase * 1.1)
            other_v = 36.5 + 5.2 * math.sin(phase * 0.45 + 0.8) + 2.1 * math.sin(phase * 1.4)
        tot_v = max(my_v, min(96.0, my_v + other_v))
        total_hist.append(round(tot_v, 1))
        my_hist.append(round(my_v, 1))
    return total_hist, my_hist


def build_demo_snapshot(
    mode: str = "eda",
    tick: int = 0,
    now_ts: Optional[float] = None,
) -> ServerSnapshot:
    """Create a deterministic, realistic synthetic ServerSnapshot for ``eda`` or ``general`` mode."""
    ts = now_ts if now_ts is not None else time.time()
    t = float(tick)

    if mode == "general":
        logical = 64
        physical = 32
        my_cores = round(20.6 + 1.8 * math.sin(t * 0.35), 1)
        other_cores = round(12.4 + 2.4 * math.cos(t * 0.25), 1)
        total_cores = min(float(logical), round(my_cores + other_cores, 1))
        idle_cores = max(0.0, round(logical - total_cores, 1))
        total_pct = round(100.0 * total_cores / logical, 1)
        my_pct = round(100.0 * my_cores / logical, 1)

        train_c = round(14.0 + 1.2 * math.sin(t * 0.4), 1)
        loader_c = round(3.8 + 0.4 * math.cos(t * 0.5), 1)
        build_c = round(2.5 + 0.3 * math.sin(t * 0.6 + 1.0), 1)
        jup_c = 0.3

        procs = [
            JobItem(
                pid=41820,
                comm="python3",
                name="train_diffusion.py",
                cores=train_c,
                nlwp=24,
                rss_mb=18841.6,
                elapsed_s=4320.0 + t * 2.0,
                kind="process",
                stage="process",
                stage_detail="python3",
            ),
            JobItem(
                pid=41835,
                comm="python3",
                name="data_loader_worker.py",
                cores=loader_c,
                nlwp=8,
                rss_mb=4198.4,
                elapsed_s=4315.0 + t * 2.0,
                kind="process",
                stage="process",
                stage_detail="python3",
            ),
            JobItem(
                pid=42910,
                comm="cc1plus",
                name="cc1plus",
                cores=build_c,
                nlwp=4,
                rss_mb=1260.0,
                elapsed_s=248.0 + t * 2.0,
                kind="process",
                stage="process",
                stage_detail="cc1plus",
            ),
            JobItem(
                pid=39104,
                comm="python3",
                name="jupyter-lab",
                cores=jup_c,
                nlwp=6,
                rss_mb=640.0,
                elapsed_s=13520.0 + t * 2.0,
                kind="process",
                stage="process",
                stage_detail="python3",
            ),
        ]

        return ServerSnapshot(
            connected=True,
            status_text="已连接",
            rtt_ms=14.0,
            local_time=ts,
            is_demo=True,
            hostname="hpc-node-02",
            host="198.51.100.24",
            username="alex",
            logical_cpus=logical,
            physical_cores=physical,
            cpu_model="AMD EPYC 9354 32-Core Processor",
            total_pct=total_pct,
            iowait_pct=0.8,
            total_cores=total_cores,
            my_cores=my_cores,
            my_pct=my_pct,
            other_cores=other_cores,
            idle_cores=idle_cores,
            load1=round(total_cores + 1.4, 1),
            load5=round(total_cores - 0.6, 1),
            load15=round(total_cores - 2.1, 1),
            procs_run=26,
            procs_tot=612,
            mem_total_gb=256.0,
            mem_used_gb=118.4,
            mem_avail_gb=137.6,
            mem_pct=46.3,
            jobs_mode="process",
            total_sim_jobs=len(procs),
            sim_jobs=procs,
        )

    # Default: EDA / Cadence Spectre + Maestro demo scenario
    logical = 128
    physical = 64
    pct_ldo = min(99.2, 68.4 + (t * 0.35) % 28.0)
    pct_pll = min(96.0, 41.2 + (t * 0.08) % 18.0)

    t_stop_ldo = 10.0e-3
    t_now_ldo = t_stop_ldo * (pct_ldo / 100.0)
    eta_ldo = max(15.0, (100.0 - pct_ldo) * 11.4)

    t_stop_pll = 10.0e-6
    t_now_pll = t_stop_pll * (pct_pll / 100.0)
    eta_pll = max(60.0, (100.0 - pct_pll) * 18.5)

    my_cores = round(28.4 + 1.4 * math.sin(t * 0.3), 1)
    other_cores = round(47.2 + 3.6 * math.sin(t * 0.22 + 0.7), 1)
    total_cores = min(float(logical), round(my_cores + other_cores, 1))
    idle_cores = max(0.0, round(logical - total_cores, 1))
    total_pct = round(100.0 * total_cores / logical, 1)
    my_pct = round(100.0 * my_cores / logical, 1)

    jobs = [
        JobItem(
            pid=28412,
            comm="spectre",
            name="TB_LDO_TRAN#1",
            cores=16.0,
            nlwp=16,
            rss_mb=4300.8,
            elapsed_s=840.0 + t * 2.0,
            kind="eda",
            stage="tran",
            stage_detail="瞬态仿真",
            pct=round(pct_ldo, 1),
            sim_time_str=fmt_sim_pair(t_now_ldo, t_stop_ldo),
            step_str="2.45 ns",
            slow_step=False,
            eta_s=round(eta_ldo, 1),
        ),
        JobItem(
            pid=28489,
            comm="spectre",
            name="TB_PLL_LOCK#4",
            cores=8.0,
            nlwp=8,
            rss_mb=2662.4,
            elapsed_s=1260.0 + t * 2.0,
            kind="eda",
            stage="tran",
            stage_detail="瞬态仿真",
            pct=round(pct_pll, 1),
            sim_time_str=fmt_sim_pair(t_now_pll, t_stop_pll),
            step_str="8.40 ps",
            slow_step=True,
            eta_s=round(eta_pll, 1),
        ),
        JobItem(
            pid=29105,
            comm="spectre",
            name="bandgap_mc_pss",
            cores=4.0,
            nlwp=4,
            rss_mb=1843.2,
            elapsed_s=312.0 + t * 2.0,
            kind="eda",
            stage="pss",
            stage_detail=f"PSS 迭代 #{4 + (int(t) // 4) % 3}",
            pct=None,
            sim_time_str="",
            step_str="",
            slow_step=False,
            eta_s=None,
        ),
    ]

    return ServerSnapshot(
        connected=True,
        status_text="已连接",
        rtt_ms=12.0,
        local_time=ts,
        is_demo=True,
        hostname="sim-node-01",
        host="192.0.2.10",
        username="alex",
        logical_cpus=logical,
        physical_cores=physical,
        cpu_model="AMD EPYC 9554 64-Core Processor",
        total_pct=total_pct,
        iowait_pct=0.5,
        total_cores=total_cores,
        my_cores=my_cores,
        my_pct=my_pct,
        other_cores=other_cores,
        idle_cores=idle_cores,
        load1=round(total_cores + 2.3, 1),
        load5=round(total_cores - 1.1, 1),
        load15=round(total_cores - 3.4, 1),
        procs_run=34,
        procs_tot=948,
        mem_total_gb=512.0,
        mem_used_gb=238.0,
        mem_avail_gb=274.0,
        mem_pct=46.5,
        jobs_mode="eda",
        spectre_cnt=3,
        spectre_cores=28.0,
        virtuoso_cnt=1,
        virtuoso_cores=0.4,
        calibre_cnt=0,
        calibre_cores=0.0,
        batch_eta_s=round(max(eta_ldo, eta_pll), 1),
        total_sim_jobs=len(jobs),
        sim_jobs=jobs,
    )


class DemoMetricsCollector:
    """Offline synthetic collector matching the SSHMetricsCollector interface."""

    def __init__(
        self,
        on_snapshot: Callable[[ServerSnapshot], None],
        mode: str = "eda",
        interval: float = 2.0,
    ) -> None:
        self._on_snapshot = on_snapshot
        self._mode = mode if mode in DEMO_MODES else "eda"
        self._interval = max(0.5, min(30.0, float(interval)))
        self._paused = False
        self._tick = 0
        self._lock = threading.Lock()
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def get_demo_mode(self) -> str:
        with self._lock:
            return self._mode

    def set_demo_mode(self, mode: str) -> None:
        if mode not in DEMO_MODES:
            return
        with self._lock:
            self._mode = mode
            self._tick = 0
        self._wake_evt.set()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, name="simorb-demo", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        self._wake_evt.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)

    def set_interval(self, seconds: float) -> None:
        with self._lock:
            self._interval = max(0.5, min(30.0, float(seconds)))
        self._wake_evt.set()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = bool(paused)
        self._wake_evt.set()

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def trigger_refresh(self) -> None:
        self._wake_evt.set()

    def trigger_reconnect(self) -> None:
        self._wake_evt.set()

    def _run_loop(self) -> None:
        while not self._stop_evt.is_set():
            with self._lock:
                paused = self._paused
                interval = self._interval
                mode = self._mode
                tick = self._tick
                if not paused:
                    self._tick += 1

            if not paused:
                self._on_snapshot(build_demo_snapshot(mode=mode, tick=tick))

            self._wake_evt.wait(timeout=interval if not paused else 1.0)
            self._wake_evt.clear()
