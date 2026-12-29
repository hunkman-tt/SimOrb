"""Offline accelerated Spectre/ETA/telemetry replay. This does not measure GUI uptime."""
from __future__ import annotations

import argparse
import gc
import json
from pathlib import Path
import sys
import time
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from simorb.config import AppConfig, RuntimeCredentials
from simorb.session import Session
from simorb.spectre_parser import HybridETAEstimator, parse_spectre_tail_text
from simorb.telemetry import parse_snapshot


def replay(hours=24):
    """Advance a synthetic clock in two-second steps, including restarts and stalls."""
    session = Session(AppConfig(), RuntimeCredentials())
    estimator = HybridETAEstimator()
    started = time.monotonic()
    frames = hours * 1800
    maximum = estimates = restarts = 0
    baseline = None
    tracemalloc.start()
    try:
        for tick in range(frames):
            step = tick % 1800
            pct = min(step, 1700) / 18
            line = f"tran: time = {step + 1} ns ({pct:.6f} %), step = 50 ps (0.01 %)\n"
            result = parse_spectre_tail_text(line)
            if result["pct"] is None or abs(result["pct"] - pct) > 0.000001:
                raise RuntimeError("Incorrect progress")
            update = estimator.update(result["pct"], (step + 1) * 2, 4, (tick + 1) * 2)
            if tick and step == 0:
                restarts += 1
                if list(estimator.samples) != [((tick + 1) * 2, 0)] or update.eta_s is not None:
                    raise RuntimeError("Previous run leaked across a restart")
            estimates += int(update.eta_s is not None)
            maximum = max(maximum, len(estimator.samples))
            job = dict(pid=101, comm="spectre", pct=result["pct"], stage=result["stage"],
                       elapsed_s=step * 2, eta_s=update.eta_s, slow_step=update.slow_step)
            frame = json.dumps({"static": {"uid": 1000}, "total_pct": 25, "sim_jobs": [job]})
            session.frames.append(parse_snapshot(frame, expected_uid=1000))
            if len(session.frames) != 1 or maximum > 60:
                raise RuntimeError("Unbounded frame or estimator history")
            if tick == 899:
                gc.collect()
                baseline = tracemalloc.get_traced_memory()[0]
        gc.collect()
        retained, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    if not estimates or retained - baseline > 1024 * 1024:
        raise RuntimeError("No ETA estimates or more than 1 MiB retained after warmup")
    return dict(simulated_hours=hours, frames=frames, restarts=restarts, eta_frames=estimates,
                max_samples=maximum, queue_size=len(session.frames), peak_traced_bytes=peak,
                retained_delta_bytes=retained - baseline, wall_seconds=round(time.monotonic() - started, 2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hours", type=int, default=24)
    args = parser.parse_args()
    if not 1 <= args.hours <= 8760:
        parser.error("hours must be in 1..8760")
    print(json.dumps(replay(args.hours)))
