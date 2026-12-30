"""Unit tests for Spectre 23.1 SI prefixes, Maestro job naming, hybrid ETA, and remote probe parity."""

from __future__ import annotations

import math
import pytest

from simorb.collector import REMOTE_PROBE_PY
from simorb.spectre_parser import (
    HybridETAEstimator,
    extract_job_name,
    extract_process_label,
    fmt_si_time,
    fmt_sim_pair,
    parse_si_val,
    parse_spectre_tail_text,
)


class TestSpectreSIPrefixesAndParsing:
    def test_si_val_prefixes(self) -> None:
        assert math.isclose(parse_si_val("569", "u"), 569e-6, rel_tol=1e-9)
        assert math.isclose(parse_si_val("12.5", "m"), 12.5e-3, rel_tol=1e-9)
        assert math.isclose(parse_si_val("31.1", "n"), 31.1e-9, rel_tol=1e-9)
        assert math.isclose(parse_si_val("27.1", ""), 27.1, rel_tol=1e-9)
        assert math.isclose(parse_si_val("4.2", "p"), 4.2e-12, rel_tol=1e-9)

    def test_parse_spectre_micro_percent_line(self) -> None:
        log_chunk = (
            "Transient Analysis `tran': time = (0 s -> 37.8 ms)\n"
            "    tran: time = 214.9 ns    (569 u%), step = 1.224 ns    (3.24 u%)\n"
        )
        res = parse_spectre_tail_text(log_chunk, log_mtime=100.0)
        assert res["stage"] == "tran_init"
        assert math.isclose(float(res["pct"]), 569e-6, rel_tol=1e-6)
        assert math.isclose(float(res["sim_time_s"]), 214.9e-9, rel_tol=1e-6)
        assert math.isclose(float(res["step_s"]), 1.224e-9, rel_tol=1e-6)
        assert math.isclose(float(res["t_stop_s"]), 214.9e-9 / (569e-6 / 100.0), rel_tol=1e-5)

    def test_parse_spectre_normal_percent_and_nano_step(self) -> None:
        log_chunk = "    tran: time = 10.26 ms    (27.1 %), step = 11.76 ps    (31.1 n%)\n"
        res = parse_spectre_tail_text(log_chunk)
        assert res["stage"] == "tran"
        assert math.isclose(float(res["pct"]), 27.1, rel_tol=1e-6)
        assert math.isclose(float(res["sim_time_s"]), 10.26e-3, rel_tol=1e-6)
        assert math.isclose(float(res["step_s"]), 11.76e-12, rel_tol=1e-6)
        assert math.isclose(float(res["step_pct"]), 31.1e-9, rel_tol=1e-6)
        assert fmt_sim_pair(res["sim_time_s"], res["t_stop_s"]) == "10.3 / 37.9 ms"
        assert fmt_si_time(res["step_s"]) == "11.8 ps"

    def test_parse_spectre_milli_percent_line(self) -> None:
        log_chunk = "    tran: time = 500 us      (5.0 m%), step = 100 ps      (1.0 u%)\n"
        res = parse_spectre_tail_text(log_chunk)
        assert res["stage"] == "tran_init"
        assert math.isclose(float(res["pct"]), 0.005, rel_tol=1e-6)

    def test_parse_spectre_completes_overrides_last_tran(self) -> None:
        log_chunk = (
            "    tran: time = 9.95 ms (99.5 %), step = 50 us (0.5 %)\n"
            "spectre completes with 0 errors, 2 warnings, and 0 notices.\n"
        )
        res = parse_spectre_tail_text(log_chunk)
        assert res["stage"] == "done"
        assert res["pct"] == 100.0

    def test_parse_pss_hb_dc_ac_reading(self) -> None:
        assert parse_spectre_tail_text("pss: iteration = 5")["stage"] == "pss"
        assert "5" in str(parse_spectre_tail_text("pss: iteration = 5")["stage_detail"])
        assert parse_spectre_tail_text("hb: iter #3")["stage"] == "pss"
        assert parse_spectre_tail_text("DC Analysis `dcOp'")["stage"] == "dc"
        assert parse_spectre_tail_text("AC Analysis `ac'")["stage"] == "ac"
        assert parse_spectre_tail_text("Reading file: /work/models/nmos.scs")["stage"] == "init"


class TestSpectreProgressTable:
    def test_progress_uses_explicit_stop_time_and_wall_clock(self) -> None:
        # The rounded percentage cannot reconstruct the precise stop time.
        row = (
            "  125.4 us / 1 ms (12.5%)  # of steps: 300  "
            "time spent: 00:04:18  time left: 27:08:03  CPU: 790%  mem: 220 M"
        )
        res = parse_spectre_tail_text(row)
        assert res["stage"] == "tran"
        assert res["pct"] == 12.5
        assert res["sim_time_s"] == pytest.approx(125.4e-6)
        assert res["t_stop_s"] == pytest.approx(1e-3)
        assert res["step_s"] is None and res["step_pct"] is None
        assert res["eta_s"] == 27 * 3600 + 8 * 60 + 3

    def test_wrapped_clock_and_si_percent_before_warmup(self) -> None:
        res = parse_spectre_tail_text(
            "500ns / 10ms (5 m%)\n  time spent: 00:00:02\n  Time Left: 1:02:03\n"
        )
        assert res["pct"] == pytest.approx(0.005)
        assert res["stage"] == "tran" and res["eta_s"] == 3723

    @pytest.mark.parametrize("clock", ["", "--:--:--", "00:60:00", "00:10:64", "00:01:2", "00:00:123"])
    def test_missing_or_malformed_time_does_not_reuse_older_estimate(self, clock: str) -> None:
        res = parse_spectre_tail_text(
            "1 ms / 10 ms (10%) time left: 00:40:00\n"
            f"2 ms / 10 ms (20%) time spent: 00:02:00 time left: {clock}\n"
        )
        assert res["pct"] == 20 and res["eta_s"] is None

    def test_latest_progress_wins_across_formats_and_analysis_boundaries(self) -> None:
        table = "2 ms / 10 ms (20%) time left: 00:10:30\n"
        classic = "tran: time = 3 ms (30 %), step = 1 us (10 m%)\n"
        assert parse_spectre_tail_text(classic + table)["eta_s"] == 630
        latest = parse_spectre_tail_text(table + classic)
        assert latest["pct"] == 30 and latest["eta_s"] is None
        assert latest["step_s"] == pytest.approx(1e-6)
        assert parse_spectre_tail_text(table + "AC Analysis")["stage"] == "ac"
        assert parse_spectre_tail_text(table + "Transient Analysis")["pct"] == 0
        assert parse_spectre_tail_text(table + "spectre completes with 0 errors.")["stage"] == "done"
        assert parse_spectre_tail_text("time left: 00:05:30 CPU: 60%")["pct"] is None

    def test_compact_ruler_preserves_split_markers_and_clock(self) -> None:
        row = ("Transient Analysis\n  ......\r\n9......8...\n"
               "Opening file: ./output\n...7.\n time spent: 00:00:45\n time left: 00:01:23")
        res = parse_spectre_tail_text(row, 42)
        assert res["stage"] == "tran" and res["pct_approx"]
        assert res["pct"] == pytest.approx(30 + 10 / 7)
        assert res["eta_s"] == 83 and res["log_mtime"] == 42
        assert res["sim_time_s"] is None
        assert parse_spectre_tail_text(row + "\n..")["eta_s"] is None
        assert parse_spectre_tail_text(row + "\nAC Analysis")["stage"] == "ac"
        assert parse_spectre_tail_text(row + "\nTransient Analysis\n......9")["pct"] == 10
        assert parse_spectre_tail_text(row + "\nspectre completes with 0 errors.")["pct"] == 100
        assert parse_spectre_tail_text(row + "\ntran: time = 4 ms (40 %)")["pct"] == 40

    def test_compact_ruler_truncated_tail_and_last_tick(self) -> None:
        assert parse_spectre_tail_text("..4......3")["pct"] == 70
        assert parse_spectre_tail_text("......4")["pct"] is None
        assert 98 < parse_spectre_tail_text("...2......1......")["pct"] < 100

    @pytest.mark.parametrize("noise", ["...", "......9...7", "1.25", "files......9", "......1", "9......7"])
    def test_no_spurious_compact_progress(self, noise: str) -> None:
        assert parse_spectre_tail_text("Transient Analysis\n" + noise)["stage"] == "tran_init"
        assert parse_spectre_tail_text("DC Analysis\n......9......8")["stage"] == "dc"

    def test_probe_prefers_native_eta_and_keeps_estimator_ready(self) -> None:
        # Exercise the remote job mapping on any platform, without reading /proc.
        ns = {"job_cache": {}, "discover_spectre_log": lambda *_: ("spectre.out", "")}
        exec(REMOTE_PROBE_PY[:REMOTE_PROBE_PY.index("from contextlib import contextmanager")], ns)
        start = REMOTE_PROBE_PY.index("def update_sim_job(")
        exec(REMOTE_PROBE_PY[start:REMOTE_PROBE_PY.index("time.sleep(", start)], ns)

        def sample(row, elapsed):
            ns["parse_spectre_tail"] = lambda *_: ns["parse_spectre_tail_text"](row)
            return ns["update_sim_job"](1, "spectre", 10, 2, 4, 100, elapsed, 50 + elapsed)

        early = sample("1 us / 1 ms (0.1%) time left: 01:00:00", 2)
        assert early["stage"] == "tran" and early["eta_s"] == 3600
        live = sample("0.3 ms / 1 ms (30%) time left: 00:04:01", 30)
        assert live["eta_s"] == 241 and live["sim_time_str"] == "0.30 / 1.00 ms"
        assert len(ns["job_cache"][(1, 10)]["estimator"].samples) == 2
        fallback = sample("0.4 ms / 1 ms (40%) time left: --:--:--", 40)
        assert 0 < fallback["eta_s"] < 100
        classic = sample("tran: time = 0.5 ms (50 %)", 50)
        assert 0 < classic["eta_s"] < 100
        assert sample("0.999 ms / 1 ms (99.9%) time left: 00:00:00", 99)["eta_s"] == 0
        dots = "Transient Analysis\n......9......8"
        assert sample(dots + " time left: 00:00:00", 100)["eta_s"] == 0
        assert sample(dots + "\ntime left: 00:01:23", 120)["eta_s"] == 83
        sparse = sample(dots, 250)
        assert sparse["pct_approx"] and sparse["eta_s"] == 1000
        assert not sparse["slow_step"]


class TestMaestroAndJobNaming:
    def test_maestro_lib_cell_view_point(self) -> None:
        path = "/demo/sim/results/maestro/Interactive.14/3/analogLib:TB_LDO_TRAN:1/psf/spectre.out"
        assert extract_job_name(path, "", "spectre") == "TB_LDO_TRAN#3"

    def test_maestro_plain_test_name_point(self) -> None:
        path = "/scratch/results/maestro/ExplorerRun.2/12/pll_lock_tb/psf/spectre.out"
        assert extract_job_name(path, "", "spectre") == "pll_lock_tb#12"

    def test_batch_directory_skips_generic_names(self) -> None:
        path = "/work/runs/bandgap_corner_ss_m40c/psf/spectre.out"
        assert extract_job_name(path, "", "spectre") == "bandgap_corner_ss_m40c"

    def test_fallback_to_comm(self) -> None:
        assert extract_job_name("", "", "spectre") == "spectre"


class TestHybridETAAndSlowStep:
    def test_early_stage_returns_no_eta(self) -> None:
        est = HybridETAEstimator()
        u = est.update(pct=0.2, elapsed_s=3.0, pcores=8.0, now_mono=100.0)
        assert u.stage == "tran_init"
        assert u.eta_s is None
        assert u.slow_step is False

    def test_steady_rate_converges_cleanly(self) -> None:
        est = HybridETAEstimator()
        # 1% per second steady simulation: at 40% -> ~60s remaining
        last = None
        for step in range(1, 21):
            t = 100.0 + step * 2.0
            pct = step * 2.0  # 2% .. 40%
            last = est.update(pct=pct, elapsed_s=float(step * 2.0), pcores=16.0, now_mono=t)
        assert last is not None
        assert last.stage == "tran"
        assert last.slow_step is False
        assert last.eta_s is not None
        assert 45.0 <= last.eta_s <= 75.0

    def test_slow_step_detection_and_eta_decay(self) -> None:
        est = HybridETAEstimator()
        # Advance cleanly to 20% over 20s
        for step in range(1, 11):
            est.update(pct=step * 2.0, elapsed_s=float(step * 2.0), pcores=8.0, now_mono=100.0 + step * 2.0)
        normal = est.update(pct=20.0, elapsed_s=22.0, pcores=8.0, now_mono=122.0)
        assert normal.slow_step is False
        assert normal.eta_s is not None

        # Stall at 20.0% for 30 seconds while still burning 8 cores
        stalled = None
        for sec in range(24, 52, 2):
            stalled = est.update(pct=20.0, elapsed_s=float(sec), pcores=8.0, now_mono=100.0 + sec)
        assert stalled is not None
        assert stalled.slow_step is True
        assert stalled.eta_s is not None
        assert stalled.eta_s > normal.eta_s

    def test_second_transient_resets_estimator(self) -> None:
        est = HybridETAEstimator()
        est.update(pct=90.0, elapsed_s=90.0, pcores=8.0, now_mono=200.0)
        reset = est.update(pct=0.2, elapsed_s=95.0, pcores=8.0, now_mono=202.0)
        assert reset.stage == "tran_init"
        assert reset.eta_s is None


class TestSafeProcessLabelingAndRemoteParity:
    def test_extract_process_label_never_leaks_cli_flags(self) -> None:
        args = ["python3", "-u", "/demo/work/train_vit.py", "--token=supersecret", "--lr", "1e-4"]
        label = extract_process_label("python3", args)
        assert label == "python3"
        assert "supersecret" not in label

    def test_extract_process_label_module_and_native(self) -> None:
        assert extract_process_label("python3", ["python3", "-m", "pytest", "-k", "demo"]) == "python3"
        assert extract_process_label("python3", ["python3", "-c", "print('secret')"]) == "python3"
        assert extract_process_label("hspice", ["hspice", "-i", "top.sp"]) == "hspice"

    def test_remote_probe_script_parses_identically(self) -> None:
        # 1. Verify full remote Linux script compiles with zero syntax errors
        compile(REMOTE_PROBE_PY, "<remote_probe_full>", "exec")

        # 2. Execute pure helper definitions (cross-platform slice) and check parity
        end = REMOTE_PROBE_PY.index("from contextlib import contextmanager")
        header_code = REMOTE_PROBE_PY[:end]
        ns = {}
        exec(compile(header_code, "<remote_probe_helpers>", "exec"), ns, ns)

        assert math.isclose(ns["parse_si_val"]("569", "u"), 569e-6, rel_tol=1e-9)
        assert (
            ns["extract_job_name"](
                "/sim/results/maestro/Interactive.1/7/mylib:TB_BANDGAP:1/psf/spectre.out",
                "",
                "spectre",
            )
            == "TB_BANDGAP#7"
        )
        assert ns["fmt_sim_pair"](6.82e-3, 10.0e-3) == "6.82 / 10.0 ms"
