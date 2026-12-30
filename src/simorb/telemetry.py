"""Transport-neutral snapshots and bounded validation for Linux telemetry."""
from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from typing import List, Optional

from simorb.spectre_parser import MAX_SIM_JOBS

FRAME_LIMIT = 65536


@dataclass
class JobItem:
    """Active user job: either an EDA simulation (Spectre/APS/Calibre) or general Linux process."""

    pid: int
    comm: str
    name: str
    cores: float
    nlwp: int
    rss_mb: float
    elapsed_s: float = 0.0
    kind: str = "eda"            # eda | process
    stage: str = "unknown"       # tran | tran_init | pss | dc | ac | init | done | other | process | unknown
    stage_detail: str = ""
    pct: Optional[float] = None
    sim_time_str: str = ""
    step_str: str = ""
    slow_step: bool = False
    eta_s: Optional[float] = None
    pct_approx: bool = False


# Backwards-friendly alias
SimJobItem = JobItem


@dataclass
class ServerSnapshot:
    """Single point-in-time server telemetry frame (zero hardcoded personal defaults)."""

    connected: bool = False
    status_text: str = "连接中..."
    error_text: str = ""
    rtt_ms: float = 0.0
    local_time: float = 0.0
    is_demo: bool = False

    hostname: str = ""
    host: str = ""
    username: str = ""
    logical_cpus: int = 1
    physical_cores: int = 1
    cpu_model: str = ""

    total_pct: float = 0.0
    iowait_pct: float = 0.0
    total_cores: float = 0.0
    my_cores: float = 0.0
    my_pct: float = 0.0
    other_cores: float = 0.0
    idle_cores: float = 0.0

    load1: float = 0.0
    load5: float = 0.0
    load15: float = 0.0
    procs_run: int = 0
    procs_tot: int = 0

    mem_total_gb: float = 0.0
    mem_used_gb: float = 0.0
    mem_avail_gb: float = 0.0
    mem_pct: float = 0.0

    jobs_mode: str = "idle"      # eda | process | idle
    spectre_cnt: int = 0
    spectre_cores: float = 0.0
    virtuoso_cnt: int = 0
    virtuoso_cores: float = 0.0
    calibre_cnt: int = 0
    calibre_cores: float = 0.0
    batch_eta_s: Optional[float] = None
    total_sim_jobs: int = 0
    sim_jobs: List[JobItem] = field(default_factory=list)


def decode_frame(raw):
    def validate(item, depth=0):
        if depth > 4:
            raise ValueError("Invalid nesting")
        if isinstance(item, dict):
            if len(item) > 64:
                raise ValueError("Oversize object")
            for key, value in item.items():
                validate(key, depth + 1)
                validate(value, depth + 1)
        elif isinstance(item, list):
            if len(item) > (MAX_SIM_JOBS if item is obj.get("sim_jobs") else 8):
                raise ValueError("Oversize list")
            for value in item:
                validate(value, depth + 1)
        elif isinstance(item, str):
            if len(item) > 256 or not item.isprintable():
                raise ValueError("Invalid text")
        elif isinstance(item, (float, int)):
            if abs(item) > 10**15 or not math.isfinite(item):
                raise ValueError("Invalid number")
    if len(raw) > FRAME_LIMIT or isinstance(raw, str) and len(raw.encode("utf-8")) > FRAME_LIMIT:
        raise ValueError("Oversize data")
    try:
        obj = json.loads(raw)
    except RecursionError:
        raise ValueError("Invalid nesting") from None
    if not isinstance(obj, dict):
        raise ValueError("Invalid frame")
    validate(obj)
    return obj


def parse_snapshot(raw_line: str, *, host: str = "", label: str = "", username: str = "",
                   rtt_ms: float = 0.0, expected_uid: Optional[int] = None) -> ServerSnapshot:
    """Decode a complete probe frame without touching SSH or desktop state."""
    d = decode_frame(raw_line)
    if not isinstance(d.get("static"), dict) or type(d.get("total_pct")) not in (float, int):
        raise ValueError("Invalid snapshot")
    if not 0 <= d["total_pct"] <= 100:
        raise ValueError("Invalid utilization")
    st = d.get("static", {})
    if expected_uid is not None and (type(st.get("uid")) is not int or st["uid"] != expected_uid):
        raise ValueError("Unexpected local user")
    load = d.get("load", [0.0, 0.0, 0.0])
    eda = d.get("eda", {})
    entries = d.get("sim_jobs", [])
    if not isinstance(entries, list) or not isinstance(load, list) or not isinstance(eda, dict):
        raise ValueError("Invalid snapshot shape")
    for block in (st, eda, *entries):
        if not isinstance(block, dict):
            raise ValueError("Invalid record")
    text_keys = {"hostname", "cpu_model", "comm", "name", "stage", "kind",
                 "stage_detail", "sim_time_str", "step_str", "jobs_mode"}
    for block in (d, st, eda, *entries):
        for key, value in block.items():
            if block is d and key in ("static", "load", "eda", "sim_jobs"):
                continue
            if key in text_keys:
                if not isinstance(value, str):
                    raise ValueError("Invalid text field")
            elif value is None and key in {"pct", "eta_s", "batch_eta_s"}:
                continue
            elif not isinstance(value, (int, float)):
                raise ValueError("Invalid numeric field")
    if not 1 <= (st.get("logical_cpus") or 1) <= 1048576:
        raise ValueError("Invalid CPU count")
    for entry in entries:
        if type(entry.get("pid")) is not int or entry["pid"] < 1:
            raise ValueError("Invalid process ID")
        if entry.get("pct") is not None and not 0 <= entry["pct"] <= 100:
            raise ValueError("Invalid job percentage")
    if any(not isinstance(v, (int, float)) for v in load):
        raise ValueError("Invalid load")
    jobs = [
        JobItem(
            pid=int(p["pid"]),
            comm=str(p.get("comm", "")),
            name=str(p.get("name") or p.get("comm") or "job"),
            cores=float(p.get("cores", 0.0)),
            nlwp=int(p.get("nlwp", 1)),
            rss_mb=float(p.get("rss_mb", 0.0)),
            elapsed_s=float(p.get("elapsed_s", 0.0)),
            kind=str(p.get("kind", "eda")),
            stage=str(p.get("stage", "unknown")),
            stage_detail=str(p.get("stage_detail", "")),
            pct=float(p["pct"]) if p.get("pct") is not None else None,
            sim_time_str=str(p.get("sim_time_str", "")),
            step_str=str(p.get("step_str", "")),
            slow_step=bool(p.get("slow_step", False)),
            eta_s=float(p["eta_s"]) if p.get("eta_s") is not None else None,
            pct_approx=bool(p.get("pct_approx", False)),
        )
        for p in d.get("sim_jobs", [])
    ]
    batch_eta_raw = eda.get("batch_eta_s")
    logical_cpus = max(1, int(st.get("logical_cpus") or 1))
    physical_cores = max(1, int(st.get("physical_cores") or max(1, logical_cpus // 2)))

    return ServerSnapshot(
        connected=True,
        status_text="已连接",
        error_text="",
        rtt_ms=rtt_ms,
        local_time=time.time(),
        hostname=str(st.get("hostname") or label),
        host=host,
        username=username,
        logical_cpus=logical_cpus,
        physical_cores=physical_cores,
        cpu_model=str(st.get("cpu_model") or ""),
        total_pct=float(d.get("total_pct", 0.0)),
        iowait_pct=float(d.get("iowait_pct", 0.0)),
        total_cores=float(d.get("total_cores", 0.0)),
        my_cores=float(d.get("my_cores", 0.0)),
        my_pct=float(d.get("my_pct", 0.0)),
        other_cores=float(d.get("other_cores", 0.0)),
        idle_cores=float(d.get("idle_cores", 0.0)),
        load1=float(load[0]) if len(load) > 0 else 0.0,
        load5=float(load[1]) if len(load) > 1 else 0.0,
        load15=float(load[2]) if len(load) > 2 else 0.0,
        procs_run=int(d.get("procs_run", 0)),
        procs_tot=int(d.get("procs_tot", 0)),
        mem_total_gb=float(d.get("mem_total_gb", 0.0)),
        mem_used_gb=float(d.get("mem_used_gb", 0.0)),
        mem_avail_gb=float(d.get("mem_avail_gb", 0.0)),
        mem_pct=float(d.get("mem_pct", 0.0)),
        jobs_mode=str(d.get("jobs_mode") or ("eda" if jobs else "idle")),
        spectre_cnt=int(eda.get("spectre_cnt", 0)),
        spectre_cores=float(eda.get("spectre_cores", 0.0)),
        virtuoso_cnt=int(eda.get("virtuoso_cnt", 0)),
        virtuoso_cores=float(eda.get("virtuoso_cores", 0.0)),
        calibre_cnt=int(eda.get("calibre_cnt", 0)),
        calibre_cores=float(eda.get("calibre_cores", 0.0)),
        batch_eta_s=float(batch_eta_raw) if batch_eta_raw is not None else None,
        total_sim_jobs=int(eda.get("total_sim_jobs", len(jobs))),
        sim_jobs=jobs,
    )
