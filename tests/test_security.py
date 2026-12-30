"""Offline privacy and failure-path regression tests, with synthetic data only."""
import base64
import hashlib
import json
import os
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import Mock

import paramiko
import pytest

from scripts import audit_leaks as audit, download_fonts as fonts
from simorb import collector as ssh, config, startup
from simorb.settings_dialog import SettingsDialog
from simorb.spectre_parser import extract_process_label

MARKER = "SIMULATED_VALUE"


def profile(tmp_path):
    file = tmp_path / "trust"
    file.touch()
    return config.ServerProfile(host="192.0.2.10", username="demo", known_hosts_path=str(file))


def test_legacy_strict_and_independent_trust(tmp_path, monkeypatch):
    p = profile(tmp_path)
    p.strict_host_key = False
    client = Mock()
    monkeypatch.setattr(paramiko, "SSHClient", lambda: client)
    load = Mock()
    monkeypatch.setattr(ssh, "_load_trust", load)
    ssh.open_ssh_client(p)
    assert isinstance(client.set_missing_host_key_policy.call_args.args[0], paramiko.RejectPolicy)
    client.load_system_host_keys.assert_not_called()
    load.assert_called_once_with(client, Path(p.known_hosts_path))
    assert config.ServerProfile(strict_host_key=False).strict_host_key


@pytest.mark.parametrize("error", [OSError, ValueError])
def test_bad_store_stops_before_auth(tmp_path, monkeypatch, error):
    client = Mock()
    monkeypatch.setattr(ssh, "_load_trust", Mock(side_effect=error(MARKER)))
    monkeypatch.setattr(paramiko, "SSHClient", lambda: client)
    with pytest.raises(ValueError):
        ssh.open_ssh_client(profile(tmp_path))
    client.connect.assert_not_called()
    client.close.assert_called_once()


@pytest.mark.parametrize("mode", ["agent", "auto", "password", "key"])
def test_auth_separation(tmp_path, monkeypatch, mode):
    p = profile(tmp_path)
    p.auth_method = mode
    p.key_filename = str(tmp_path / "test-key")
    Path(p.key_filename).touch()
    client = Mock()
    monkeypatch.setattr(paramiko, "SSHClient", lambda: client)
    ssh.open_ssh_client(p, MARKER, MARKER)
    args = client.connect.call_args.kwargs
    assert ("password" in args) == (mode == "password")
    assert ("passphrase" in args) == (mode in {"auto", "key"})
    assert args["allow_agent"] == (mode in {"agent", "auto"})


def test_target_change_clears_secret(tmp_path):
    p = profile(tmp_path)
    store = config.RuntimeCredentials()
    store.set(p.credential_key(), MARKER)
    p.port += 1
    assert store.get(p.credential_key()) == ("", "")
    form = SettingsDialog.__new__(SettingsDialog)
    form._syncing_form = False
    form._selected_idx = 0
    form._draft_secrets = {0: (MARKER, "")}
    form._password = Mock()
    form._passphrase = Mock()
    form._target_changed()
    form._password.set.assert_called_once_with("")
    form._passphrase.set.assert_called_once_with("")
    assert form._draft_secrets[0] == ("", "")


def test_import_only_declarative(tmp_path, monkeypatch):
    path = tmp_path / "config"
    path.write_text("Host sample\n  User demo\nMatch exec ignored\n  Port 9999\n", "utf-8")
    run = Mock(side_effect=AssertionError("Unexpected external command"))
    monkeypatch.setattr(subprocess, "Popen", run)
    result = config.resolve_ssh_config_host("sample", path)
    run.assert_not_called()
    assert result["username"] == "demo" and "port" not in result


def test_general_names_ignore_arguments():
    for flag in ("--password", "--token", "-m", "-f", "-c", "--other"):
        assert extract_process_label("python3", ["python3", flag, MARKER]) == "python3"
    assert "cmdline" not in ssh.REMOTE_PROBE_PY


def test_errors_are_fixed_messages():
    for error in (RuntimeError, paramiko.SSHException, FileNotFoundError, ValueError):
        assert MARKER not in str(ssh._friendly_ssh_error(error(MARKER)))


def test_setup_failure_closes_client(monkeypatch):
    client = Mock()
    client.get_transport.return_value.open_session.return_value.exec_command.side_effect = TimeoutError()
    monkeypatch.setattr(ssh, "open_ssh_client", lambda *args, **kwargs: client)
    collector = ssh.SSHMetricsCollector(config.AppConfig(), lambda snap: None)
    with pytest.raises(TimeoutError):
        collector._connect_and_start_probe(config.ServerProfile())
    client.close.assert_called_once()
    assert collector._client is None


def test_frame_limits():
    channel = Mock(closed=False, eof_received=False)
    channel.recv_stderr_ready.return_value = False
    channel.recv_ready.return_value = True
    channel.recv.return_value = b"x" * 10
    with pytest.raises(ValueError):
        ssh._frame(channel, limit=8)
    channel.recv_stderr_ready.return_value = True
    channel.recv_stderr.return_value = b"x" * 4096
    channel.recv.return_value = b"x"
    with pytest.raises(ValueError):
        ssh._frame(channel)
    with pytest.raises(TimeoutError):
        ssh._frame(channel, timeout=0)


@pytest.mark.parametrize("extra", [{"load": ["nan"]}, {"total_pct": 101}, {"sim_jobs": [{}] * 10},
                                   {"load": [0] * 9},
                                   {"static": {"hostname": "x" * 257}}, {"total_pct": float("inf")}])
def test_bad_snapshots(extra):
    collector = ssh.SSHMetricsCollector(config.AppConfig(), lambda snap: None)
    with pytest.raises(ValueError):
        collector._parse_line(config.ServerProfile(), json.dumps({"static": {}, "total_pct": 0, **extra}), 1)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux procfs")
def test_linux_probe_eof_and_tick():
    payload = base64.b64encode(ssh.REMOTE_PROBE_PY.encode()) + b"\n"
    code = ("import signal,sys,base64;signal.alarm(25);ns={};"
            "exec(base64.b64decode(sys.stdin.readline(131072)).decode(),ns,ns)")
    result = subprocess.run([sys.executable, "-I", "-B", "-S", "-u", "-c", code],
                            input=payload + b"ping\n\n", capture_output=True, timeout=10, check=True)
    frames = result.stdout.decode().splitlines()
    assert len(frames) == 2
    assert all(ssh._decode_frame(line)["static"]["uid"] == os.getuid() for line in frames)


def test_shortcut_uses_literal_data(tmp_path, monkeypatch):
    target = "Demo's ’ ($sample)"
    link = tmp_path / "demo.lnk"
    link.touch()
    run = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(startup, "_system_powershell", lambda: tmp_path / "powershell.exe")
    monkeypatch.setattr(startup, "resolve_launch_command", lambda: (target, "", target))
    monkeypatch.setattr(subprocess, "run", run)
    with monkeypatch.context() as ctx:
        ctx.setattr(sys, "platform", "win32")
        assert startup.create_shortcut(link, tmp_path / "icon")
    assert target not in run.call_args.args[0][-1]
    assert run.call_args.kwargs["env"]["SIMORB_TARGET"] == target


def test_font_integrity_and_duplicate(tmp_path, monkeypatch):
    archive = tmp_path / "sample.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for i in range(3):
            z.writestr(f"{i}/HarmonyOS_SansSC_Bold.ttf", b"OTTOdemo")
    dest = tmp_path / "out"
    with pytest.raises(ValueError, match="Unverified"):
        fonts.extract_from_zip(archive, dest)
    monkeypatch.setattr(fonts, "ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    with pytest.raises(ValueError, match="Invalid font entry"):
        fonts.extract_from_zip(archive, dest)
    assert not dest.exists()


def test_redacted_audit():
    addr = "_".join(map(str, [10, 3, 4, 5]))
    for value in (addr, "box_" + addr, ".".join(["8"] * 4), "2001" + ":db8:" + ":1",
                  "demo" + "@example.com", "Z" + ":/demo", "ghp_" + "x" * 32,
                  json.dumps({"password": MARKER})):
        hits = audit.inspect_file("sample", value.encode(), "index")
        assert hits and value not in str(hits)
    assert not audit.inspect_file("sample", b"192.0.2.10 127.0.0.1", "history")
    for name in ("test.log", "id_rsa", "demo.p12", "settings.json.tmp", ".env.dev"):
        assert audit.inspect_file(name, b"", "index")


def test_png_no_trailing_data():
    data = (audit.ROOT / "docs/images/demo_hero.png").read_bytes()
    assert audit.png_ok(data) and not audit.png_ok(data + b"extra")


def test_git_error_fails_closed(monkeypatch):
    monkeypatch.setattr(audit, "git", Mock(side_effect=OSError()))
    with pytest.raises(OSError):
        list(audit.git_objects(audit.ROOT, ()))


def test_release_permissions_and_pins():
    import re
    workflows = audit.ROOT / ".github/workflows"
    for path in workflows.glob("*.yml"):
        text = path.read_text("utf-8")
        for action in re.findall(r"uses: (\S+)", text):
            if action == "./.github/workflows/ci.yml" and path.name == "release.yml":
                continue  # A local reusable workflow runs at the caller's exact commit.
            assert re.fullmatch(r"[\w/-]+@[a-f0-9]{40}", action)
        assert "contents: write" not in text.split("  publish:")[0]
        if path.name == "ci.yml":
            assert "persist-credentials: false" in text and "--require-hashes" in text
            assert "scripts/check_distribution.py linux" in text
            assert "scripts/check_distribution.py windows" in text
        else:
            assert "uses: ./.github/workflows/ci.yml" in text and "needs: build" in text
            assert "github.event_name == 'push'" in text
            assert "flags=(--prerelease --latest=false)" in text and "flags=(--latest)" in text
            assert "cat linux.sha256 windows.sha256 | cmp - SHA256SUMS.txt" in text

def test_malformed_host_keys_rejected(tmp_path):
    path = tmp_path / "trust"
    path.write_text("invalid-record", "utf-8")
    with pytest.raises(ValueError):
        ssh._load_trust(paramiko.SSHClient(), path)


def test_load_verified_public_host_key(tmp_path):
    key = paramiko.RSAKey.generate(2048)
    path = tmp_path / "trust"
    path.write_text("node.example.com " + key.get_name() + " " + key.get_base64(), "utf-8")
    client = paramiko.SSHClient()
    ssh._load_trust(client, path)
    assert client.get_host_keys().check("node.example.com", key)


def test_auth_failure_waits_for_manual_reconnect(tmp_path):
    p = profile(tmp_path)
    cfg = config.AppConfig(profiles=[p], active_profile=p.display_name())
    collector = ssh.SSHMetricsCollector(cfg, lambda snap: None)
    collector._connect_and_start_probe = Mock(side_effect=paramiko.AuthenticationException())
    collector._wake_evt.wait = Mock(side_effect=lambda: collector._stop_evt.set())
    collector._run_loop()
    collector._connect_and_start_probe.assert_called_once()
    collector._wake_evt.wait.assert_called_once_with()


def test_probe_filters_identity_and_file_type():
    import contextlib
    from types import SimpleNamespace
    code = ssh.REMOTE_PROBE_PY
    ns = {"contextmanager": contextlib.contextmanager, "MY_UID": 100, "os": Mock()}
    exec(code[code.index("@contextmanager"):code.index("def discover_spectre_log")], ns)
    ns["os"].stat.return_value = SimpleNamespace(st_uid=200)
    with pytest.raises(PermissionError):
        with ns["owned_proc"](42):
            pytest.fail("Other UID accepted")
    ns["os"].open.assert_not_called()
    ns["proc_text"] = Mock(return_value="Uid: 100 200 100 100")
    with pytest.raises(PermissionError):
        ns["checked_stat"](1)
    assert ns["proc_text"].call_count == 1


def test_startup_log_does_not_copy_exception(tmp_path, monkeypatch):
    from simorb import main
    from types import SimpleNamespace
    monkeypatch.setattr(main, "LINUX_DESKTOP", False)
    monkeypatch.setattr(main, "_acquire_single_instance", lambda *args: object())
    monkeypatch.setattr(main, "_release_single_instance", lambda *_: None)
    monkeypatch.setattr(main, "get_error_log_path", lambda: tmp_path / "error")
    monkeypatch.setitem(sys.modules, "simorb.app", SimpleNamespace(SimOrbApp=Mock(side_effect=RuntimeError(MARKER))))
    assert main.cli_main(["--demo"]) == 1
    assert MARKER not in (tmp_path / "error").read_text("utf-8")


def test_history_and_index_are_scanned_separately(tmp_path, monkeypatch):
    def fake_git(root, command, *args):
        if command == "cat-file":
            return {"revision": b"author demo <demo" + b"@example.com>",
                    "draft": b"ghp_" + b"x" * 32, "old": b"good"}[args[-1]]
        return {"rev-parse": b"false", "ls-files": b"100644 draft 0\tfile\0",
                "for-each-ref": b"refs/heads/main", "rev-list": b"revision",
                "ls-tree": b"100644 blob old\tfile\0"}[command]
    monkeypatch.setattr(audit, "git", fake_git)
    hits = list(audit.git_objects(tmp_path, ()))
    assert any("history" in hit and "email" in hit for hit in hits)
    assert any("index" in hit and "token" in hit for hit in hits)


def test_loopback_ssh_pinned_identity(tmp_path):
    # Local, ephemeral protocol fixture. No shell or command execution.
    import socket
    import threading

    requested = threading.Event()
    done = threading.Event()
    key = paramiko.RSAKey.generate(2048)

    class Fixture(paramiko.ServerInterface):
        def check_auth_password(self, username, password):
            if username == "demo" and password == MARKER:
                return paramiko.AUTH_SUCCESSFUL
            return paramiko.AUTH_FAILED

        def check_channel_request(self, kind, chanid):
            return paramiko.OPEN_SUCCEEDED if kind == "session" else paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

        def check_channel_exec_request(self, channel, command):
            if not command.startswith(b"python3 -I -B -S ") or MARKER.encode() in command:
                return False
            requested.set()
            return True

    with socket.socket() as server:
        server.settimeout(6)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        p = profile(tmp_path)
        p.host, p.port, p.auth_method = "127.0.0.1", port, "password"
        Path(p.known_hosts_path).write_text(f"[127.0.0.1]:{port} {key.get_name()} {key.get_base64()}", "utf-8")

        def serve():
            with server.accept()[0] as sock, paramiko.Transport(sock) as transport:
                transport.add_server_key(key)
                transport.start_server(server=Fixture())
                channel = transport.accept(6)
                if channel and requested.wait(6):
                    channel.sendall(json.dumps({"sys": "Linux"}).encode() + b"\n")
                    done.wait(6)

        worker = threading.Thread(target=serve, daemon=True)
        worker.start()
        try:
            ok, message = ssh.test_ssh_connection(p, MARKER, timeout=5)
            assert ok and requested.is_set() and MARKER not in message
        finally:
            done.set()
            worker.join(timeout=8)
        assert not worker.is_alive()
