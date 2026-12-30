"""Platform-neutral API checks plus ordinary-user Linux integration exercises."""
import ast
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time
from unittest.mock import Mock

import paramiko
import pytest

from simorb import collector, main, session, spectre_parser
from simorb.config import AppConfig, RuntimeCredentials, ServerProfile, load_config, save_config
from simorb.local import LocalProbe
from simorb.probe import REMOTE_PROBE_PY
from simorb.session import Session, Source
from simorb.telemetry import FRAME_LIMIT, ServerSnapshot, decode_frame, parse_snapshot

linux_user = pytest.mark.skipif(
    sys.platform != "linux" or os.geteuid() == 0, reason="Ordinary Linux account required"
)


def config():
    return AppConfig(profiles=[ServerProfile(name="Lab", host="192.0.2.10", username="demo")]).normalize()


def test_portable_program_uses_real_parser_and_fits_bootstrap():
    ast.parse(REMOTE_PROBE_PY, feature_version=(3, 6))
    assert len(base64.b64encode(REMOTE_PROBE_PY.encode())) + 1 <= 131072
    parser = Path(spectre_parser.__file__).read_text("utf-8").partition("# Client compatibility API")[0]
    assert REMOTE_PROBE_PY.startswith(parser)
    assert REMOTE_PROBE_PY.count("class HybridETAEstimator") == 1
    assert "parse_spectre_tail_text(chunk, st.st_mtime)" in REMOTE_PROBE_PY
    assert "cmdline" not in REMOTE_PROBE_PY


def test_snapshot_shared_by_ssh_and_local():
    cfg = config()
    frame = json.dumps({"static": {"uid": 22}, "total_pct": 12, "sim_jobs": [
        {"pid": 11, "comm": "spectre", "stage": "tran_init", "pct": 0.000569},
    ]})
    local = parse_snapshot(frame, expected_uid=22)
    remote = collector.SSHMetricsCollector(cfg, lambda _: None)._parse_line(cfg.profiles[0], frame, 3)
    assert remote.sim_jobs == local.sim_jobs and local.sim_jobs[0].pct == 0.000569
    assert remote.rtt_ms == 3 and local.rtt_ms == 0
    with pytest.raises(ValueError):
        parse_snapshot(frame, expected_uid=23)
    with pytest.raises(ValueError):
        decode_frame(" " * FRAME_LIMIT + "{}")


def test_linux_cli_rejects_ambiguous_sources(monkeypatch):
    monkeypatch.setattr(main, "LINUX_DESKTOP", True)
    for args in (["--local", "--profile", "Lab"], ["--demo", "--ssh"],
                 ["--check", "--config"], ["--demo", "--check"], ["--local", "--ssh"]):
        with pytest.raises(SystemExit) as exc:
            main.cli_main(args)
        assert exc.value.code == 2


def test_ssh_self_check_sets_interval_before_connection(monkeypatch):
    from simorb import linux_app

    monkeypatch.setattr(main, "LINUX_DESKTOP", True)
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    monkeypatch.setattr(linux_app, "load_config", config)
    monkeypatch.setattr(linux_app, "desktop_font", lambda: None)
    monkeypatch.setattr(linux_app.tk, "Tk", Mock())
    monkeypatch.setattr(linux_app, "TelemetryRenderer", Mock())
    ssh = Mock()
    ssh.return_value.is_running.return_value = False
    monkeypatch.setattr(session, "SSHMetricsCollector", ssh)

    def check(root, renderer, active, expect_analog):
        assert active.cfg.refresh_interval == 0.5
        ssh.return_value.start.assert_called_once()
        ssh.return_value.set_interval.assert_not_called()
        return 0

    monkeypatch.setattr(linux_app, "check", check)
    assert main.cli_main(["--check", "--ssh"]) == 0
    ssh.return_value.stop.assert_called_once()


def test_switch_discards_old_callbacks_and_does_not_dial_by_default(monkeypatch):
    cfg = config()
    ssh = Mock()
    ssh.return_value.is_running.return_value = False
    local = Mock()
    local.return_value.receive.return_value = ServerSnapshot(connected=True, total_pct=33)
    monkeypatch.setattr(session, "SSHMetricsCollector", ssh)
    monkeypatch.setattr(session, "LocalProbe", local)
    s = Session(cfg, RuntimeCredentials())
    s.activate(Source.LOCAL)
    assert s.poll().total_pct == 33
    ssh.assert_not_called()
    s.activate(Source.SSH, "Lab")
    local.return_value.close.assert_called_once()
    post = ssh.call_args.args[1]
    post(ServerSnapshot(connected=True, total_pct=25))
    post(ServerSnapshot(connected=True, total_pct=42))
    assert s.poll().total_pct == 42
    s.activate(Source.DEMO)
    ssh.return_value.stop.assert_called_once()
    post(ServerSnapshot(connected=True, total_pct=77))
    assert s.poll().is_demo
    s.activate(Source.LOCAL)
    assert s.poll().total_pct == 33
    s.stop()
    assert s.poll() is None
    assert local.return_value.close.call_count == 2


def test_unknown_profile_never_silently_connects(monkeypatch):
    ssh = Mock()
    monkeypatch.setattr(session, "SSHMetricsCollector", ssh)
    s = Session(config(), RuntimeCredentials())
    with pytest.raises(ValueError):
        s.activate(Source.SSH, "missing")
    ssh.assert_not_called()
    assert s.paused


def test_refuse_overlap_while_previous_connection_closes(monkeypatch):
    ssh = Mock()
    ssh.return_value.is_running.return_value = True
    monkeypatch.setattr(session, "SSHMetricsCollector", ssh)
    s = Session(config(), RuntimeCredentials())
    s.activate(Source.SSH)
    with pytest.raises(TimeoutError):
        s.activate(Source.SSH)
    assert ssh.call_count == 1 and s.paused


def test_no_ssh_fallback_after_local_failure(monkeypatch):
    ssh = Mock()
    monkeypatch.setattr(session, "SSHMetricsCollector", ssh)
    monkeypatch.setattr(session, "LocalProbe", Mock(side_effect=PermissionError("SENSITIVE")))
    s = Session(config(), RuntimeCredentials())
    s.activate(Source.LOCAL)
    snap = s.poll()
    assert not snap.connected and "SENSITIVE" not in snap.error_text
    assert s.failed and s.paused and s.poll() is None
    ssh.assert_not_called()


def test_estimator_retains_new_history_after_restart():
    est = spectre_parser.HybridETAEstimator()
    for t, pct in enumerate([90.0, 0.01, 1.0, 2.0, 3.0]):
        est.update(pct, 95 + t, 2, t)
    assert len(est.samples) == 4
    assert est.last_pct == 3.0
    assert est.tran_first_t == 1


@pytest.mark.parametrize("last, stage", [
    ("AC Analysis", "ac"), ("DC Analysis", "dc"), ("pss: iteration = 2", "pss"),
    ("Transient Analysis", "tran_init"), ("spectre completes with 0 errors.", "done"),
])
def test_newest_analysis_supersedes_old_progress(last, stage):
    tail = "tran: time = 2 ms (20 %)\n" + last
    assert spectre_parser.parse_spectre_tail_text(tail)["stage"] == stage


def test_bound_frame_size_by_bytes_and_handle_bad_numbers():
    with pytest.raises(ValueError):
        decode_frame('{"x":"' + "测" * 240 + '"}' + ' ' * (FRAME_LIMIT - 500))
    with pytest.raises(ValueError):
        decode_frame('{"x":' + '9' * 400 + '}')
    with pytest.raises(ValueError):
        parse_snapshot('{"static":{},"total_pct":true}')
    with pytest.raises(ValueError):
        parse_snapshot('{"static":{},"total_pct":15,"mem_pct":null}')


@linux_user
@pytest.mark.parametrize("row, stage, pct, eta", [
    ("tran: time = 214.9 ns (569 u%), step = 1.224 ns (3.24 u%)", "tran_init", 569e-6, None),
    ("2 ms / 8 ms (25%) time spent: 00:01:00 time left: 00:02:45", "tran", 25, 165),
    ("Transient Analysis\n......9...\nOpening file: ./output\n...8\ntime left: 00:02:15", "tran", 20, 135),
])
def test_local_eda_sampling_deadline_and_child_reap(tmp_path, monkeypatch, row, stage, pct, eta):
    monkeypatch.setenv("SIMORB_EDA_PLUGIN", "0")
    monkeypatch.setenv("SIMORB_DATA_DIR", str(tmp_path / "data"))
    log = tmp_path / "spectre.out"
    log.write_text(row + "\n")
    contents = log.read_bytes()
    fixture = (
        "import sys\n"
        "with open('spectre.out','rb') as stream:\n"
        "    with open('/proc/self/comm','w') as name: name.write('spectre')\n"
        "    print('ready', flush=True)\n"
        "    sys.stdin.read(1)\n"
    )
    with subprocess.Popen([sys.executable, "-IBS", "-c", fixture], cwd=tmp_path,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE) as task:
        try:
            assert task.stdout.readline() == b"ready\n"
            probe = LocalProbe()
            try:
                for _ in range(2):
                    probe.request()
                    while (snap := probe.receive()) is None:
                        time.sleep(0.01)
                    job = next(job for job in snap.sim_jobs if job.pid == task.pid)
                    assert job.stage == stage
                    assert job.pct == pytest.approx(pct)
                    assert job.eta_s == eta
                probe.heartbeat = 0
                assert probe.receive() is None
                probe.request()
                probe.deadline = 0
                with pytest.raises(TimeoutError):
                    probe.receive()
            finally:
                probe.close()
            assert probe.proc.poll() is not None
        finally:
            task.stdin.close()
            task.wait(timeout=4)
    assert log.read_bytes() == contents
    assert not (tmp_path / "data").exists()


@pytest.mark.parametrize("disconnect", [False, True], ids=["steady", "partial-frame-reconnect"])
def test_ssh_stream_pinned_and_explicit_stop(tmp_path, disconnect):
    """A loopback server only compares bytes. No execution of client commands."""
    marker = "SESSION_ONLY"
    key = paramiko.RSAKey.generate(2048)
    ready, closed = threading.Event(), threading.Event()
    seen = []
    errors = []

    class Server(paramiko.ServerInterface):
        def check_auth_password(self, username, password):
            if username == "demo" and password == marker:
                return paramiko.AUTH_SUCCESSFUL
            return paramiko.AUTH_FAILED

        def check_channel_request(self, kind, chanid):
            if kind == "session" and chanid == 0:
                return paramiko.OPEN_SUCCEEDED
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_exec_request(self, channel, command):
            if not command.startswith(b"python3 -I -B -S -u ") or b"SESSION_ONLY" in command:
                return False
            ready.set()
            return True

    with socket.socket() as listener:
        listener.settimeout(8)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        trust = tmp_path / "trust"
        trust.write_text(f"[127.0.0.1]:{port} {key.get_name()} {key.get_base64()}\n", "utf-8")
        profile = ServerProfile(name="Test", host="127.0.0.1", port=port, username="demo",
                                auth_method="password", known_hosts_path=str(trust))
        cfg = AppConfig(profiles=[profile], refresh_interval=0.5).normalize()
        credentials = RuntimeCredentials()
        credentials.set(profile.credential_key(), password=marker)
        path = save_config(cfg, tmp_path / "prefs")
        assert "SESSION_ONLY" not in path.read_text("utf-8")
        if sys.platform == "linux":
            assert path.stat().st_mode & 0o077 == 0

        def serve():
            try:
                if disconnect:
                    with listener.accept()[0] as conn, paramiko.Transport(conn) as transport:
                        transport.add_server_key(key)
                        transport.start_server(server=Server())
                        channel = transport.accept(6)
                        assert channel and ready.wait(6)
                        channel.settimeout(6)
                        assert channel.makefile("rb").readline(131072) == base64.b64encode(REMOTE_PROBE_PY.encode()) + b"\n"
                        dropped = time.monotonic()
                        channel.sendall(b'{"static":{')
                        channel.close()
                        ready.clear()
                with listener.accept()[0] as conn, paramiko.Transport(conn) as transport:
                    if disconnect:
                        assert time.monotonic() - dropped >= 0.85
                    transport.add_server_key(key)
                    transport.start_server(server=Server())
                    channel = transport.accept(6)
                    assert channel and ready.wait(6)
                    channel.settimeout(6)
                    stream = channel.makefile("rb")
                    assert stream.readline(131072) == base64.b64encode(REMOTE_PROBE_PY.encode()) + b"\n"
                    for count in (10, 20):
                        if count == 20:
                            assert stream.readline(16) == b"\n"
                        frame = {"static": {"logical_cpus": 4}, "total_pct": count}
                        channel.sendall(json.dumps(frame).encode() + b"\n")
                    assert stream.readline(16) in (b"q\n", b"")
                    closed.set()
            except Exception as exc:
                errors.append(exc)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        s = Session(load_config(path), credentials)
        try:
            s.activate(Source.SSH, "Test")
            deadline = time.monotonic() + 8
            while len(seen) < 2 and time.monotonic() < deadline and not errors:
                snap = s.poll()
                if snap and snap.connected:
                    seen.append(snap.total_pct)
                time.sleep(0.01)
            s.activate(Source.DEMO)
            assert s.poll().is_demo
        finally:
            s.stop()
            worker.join(timeout=8)
        assert not errors and closed.is_set()
        assert seen == [10, 20]
