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
        start = REMOTE_PROBE_PY.index("SI_SCALE = {")
        end = REMOTE_PROBE_PY.index("@contextmanager")
        header_code = "import os, re\n" + REMOTE_PROBE_PY[start:end]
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
