"""Deterministic failure, bounded state and old X11 format regressions."""
import os
import random
import stat
import struct
import sys
import threading
from unittest.mock import Mock, call

import paramiko
from PIL import Image
import pytest

from scripts import audit_leaks as audit
from simorb import collector as ssh, linux_x11
from simorb.config import AppConfig, ServerProfile
from simorb.linux_app import Desktop
from simorb.linux_windows import Windows
from simorb.linux_x11 import pixels
from simorb.probe import REMOTE_PROBE_PY
from simorb.renderer import FontCache
from simorb.spectre_parser import HybridETAEstimator


def collector():
    profile = ServerProfile(name="Test", host="192.0.2.10", username="demo")
    return ssh.SSHMetricsCollector(AppConfig(profiles=[profile]).normalize(), Mock())


@pytest.mark.parametrize("error", [
    EOFError(), ConnectionResetError(), TimeoutError(), ConnectionRefusedError(),
    paramiko.SSHException("Channel closed."),
    paramiko.SSHException("Error reading SSH protocol banner"),
])
def test_network_backoff_survives_refresh(error):
    worker = collector()
    worker._connect_and_start_probe = Mock(side_effect=error)
    waits = []

    def wait(timeout):
        waits.append(timeout)
        worker.trigger_refresh()
        if len(waits) == 7:
            worker.stop()

    worker._reconnect_evt.wait = wait
    worker._run_loop()
    assert waits == [1, 2, 4, 8, 16, 30, 30]
    assert worker._connect_and_start_probe.call_count == 7


@pytest.mark.parametrize("error", [
    PermissionError(), FileNotFoundError(), ValueError(), ssh._ProbeUnavailable(),
    paramiko.PasswordRequiredException(), paramiko.AuthenticationException(),
    paramiko.BadHostKeyException("node.example.com", Mock(), Mock()),
    paramiko.SSHException("Host not found in known_hosts"),
    paramiko.SSHException("Unexpected protocol"), RuntimeError(),
])
def test_terminal_failure_does_not_reauthenticate_on_refresh(error):
    worker = collector()
    worker._connect_and_start_probe = Mock(side_effect=error)
    worker._wake_evt.wait = Mock()

    def poke():
        if worker._wake_evt.wait.call_count == 3:
            worker.stop()
        else:
            worker.trigger_refresh()

    worker._wake_evt.wait.side_effect = poke
    worker._reconnect_evt.wait = Mock(side_effect=AssertionError("unexpected retry"))
    worker._run_loop()
    worker._connect_and_start_probe.assert_called_once()
    assert worker._wake_evt.wait.call_args_list == [call()] * 3


def test_retry_requires_two_good_frames_to_reset(monkeypatch):
    worker = collector()
    channel = Mock()
    channel.exit_status_ready.return_value = False
    worker._connect_and_start_probe = Mock(return_value=channel)
    worker._wait_for_tick = Mock(return_value=True)
    frame = '{"static":{},"total_pct":10}'
    monkeypatch.setattr(ssh, "_frame", Mock(side_effect=[
        EOFError(), frame, EOFError(), frame, frame, EOFError(),
    ]))
    waits = []

    def record(timeout):
        waits.append(timeout)
        if len(waits) >= 3:
            worker.stop()

    worker._reconnect_evt.wait = record
    worker._run_loop()
    assert waits == [1, 2, 1]
    assert channel.sendall.call_args_list == [call(b"\n")] * 3


def test_manual_reconnect_and_stop_interrupt_backoff():
    worker = collector()
    pending = [threading.Event(), threading.Event()]
    waits = []
    real_wait = worker._reconnect_evt.wait
    worker._connect_and_start_probe = Mock(side_effect=EOFError())

    def wait(timeout):
        waits.append(timeout)
        pending[len(waits) - 1].set()
        return real_wait(30)

    worker._reconnect_evt.wait = wait
    worker.start()
    try:
        assert pending[0].wait(2)
        worker.trigger_reconnect()
        assert pending[1].wait(2)
    finally:
        worker.stop()
    assert not worker.is_running()
    assert waits == [1, 1]


def test_idle_ping_and_idempotent_close(monkeypatch):
    worker = collector()
    worker.set_interval(30)
    worker._wake_evt.wait = Mock(return_value=False)
    channel = worker._channel = Mock(closed=False)
    client = worker._client = Mock()
    monkeypatch.setattr(ssh, "time", Mock(monotonic=Mock(side_effect=[0, 0, 10, 20, 30])))
    assert worker._wait_for_tick(channel)
    worker.stop()
    worker.stop()
    assert channel.sendall.call_args_list == [call(b"ping\n"), call(b"ping\n"), call(b"q\n")]
    channel.close.assert_called_once()
    client.close.assert_called_once()


def test_exec_avoids_file_wrappers_on_shutdown():
    client = Mock()
    channel = client.get_transport.return_value.open_session.return_value
    assert ssh._exec(client, "probe", 8) is channel
    channel.exec_command.assert_called_once_with("probe")
    client.exec_command.assert_not_called()
    channel.makefile.assert_not_called()


def test_missing_server_extension_keeps_core_x_connection(monkeypatch):
    x = linux_x11.X11.__new__(linux_x11.X11)
    x.request = Mock(side_effect=[bytes(32), None, bytes(8) + b"\x01" + bytes(23)])
    library = Mock()
    monkeypatch.setattr(linux_x11, "optional", library)
    for _ in range(2):
        assert x.extension(b"RANDR", "libxcb-randr.so.0") is None
    library.assert_not_called()
    assert x.extension(b"SHAPE", "libxcb-shape.so.0") is library.return_value
    library.assert_called_once_with("libxcb-shape.so.0")
    x.request.assert_called_with("query_extension", 5, b"SHAPE")


def test_detail_drains_buffered_x_input_before_sleep():
    desktop = Desktop.__new__(Desktop)
    desktop.in_settings = False
    desktop.expanded = True
    desktop.anchor = None
    desktop.root = Mock()
    desktop.session = Mock(paused=True)
    desktop.session.poll.return_value = Mock(connected=False, error_text="")
    desktop.windows = Mock()
    desktop.draw = desktop.windows.draw
    desktop.poll()
    assert desktop.windows.method_calls == [call.refresh(), call.draw(), call.pump()]
    desktop.root.after.assert_called_once_with(100, desktop.poll)
    desktop.expanded = False
    desktop.session.poll.return_value = None
    desktop.poll()
    desktop.root.after.assert_called_with(500, desktop.poll)


def test_x11_watch_is_removed_once():
    desktop = Windows.__new__(Windows)
    desktop.x = Mock()
    desktop.root = Mock()
    desktop.x.lib.xcb_get_file_descriptor.return_value = 11
    desktop.watch()
    assert desktop.root.tk.createfilehandler.call_args.args[0] == 11
    desktop.unwatch()
    desktop.unwatch()
    desktop.root.tk.deletefilehandler.assert_called_once_with(11)


@pytest.mark.parametrize("width", [1, 2, 31, 74, 405])
def test_rgb565_matches_little_endian_reference(width):
    image = Image.frombytes("RGBA", (width, 7), random.Random(47).randbytes(width * 7 * 4))
    expected = bytearray()
    for y in range(7):
        for x in range(width):
            red, green, blue, _ = image.getpixel((x, y))
            packed = (red >> 3) << 11 | (green >> 2) << 5 | (blue >> 3)
            expected.extend(struct.pack("<H", packed))
        expected.extend(bytes((-len(expected)) % 4))
    assert pixels(image, 16, 1) == expected


def test_font_aliases_share_loaded_face():
    fonts = FontCache()
    assert fonts.get("ui", 12) is fonts.get("mono", 12)
    assert len(fonts._cache) == 1


@pytest.mark.skipif(sys.platform != "linux", reason="Linux log descriptors")
def test_log_cache_checks_owner_rotation_and_truncation(tmp_path):
    path = tmp_path / "spectre.out"
    path.write_text("progress", encoding="utf-8")
    parse = Mock(return_value={"pct": 20})
    env = dict(os=os, stat=stat, MY_UID=os.getuid(), HybridETAEstimator=HybridETAEstimator,
               parse_spectre_tail_text=parse)
    start = REMOTE_PROBE_PY.index("def parse_spectre_tail(")
    stop = REMOTE_PROBE_PY.index("def get_static_info(", start)
    exec(REMOTE_PROBE_PY[start:stop], env)
    read = env["parse_spectre_tail"]
    original = HybridETAEstimator()
    state = {"estimator": original}
    for _ in range(50):
        assert read(path, state) == {"pct": 20}
    parse.assert_called_once()
    assert "progress" not in repr(state)
    env["MY_UID"] += 1
    assert read(path, state) is None
    env["MY_UID"] = os.getuid()
    with path.open("a") as stream:
        stream.write("1")
    read(path, state)
    assert state["estimator"] is original
    path.write_text("x", encoding="utf-8")
    read(path, state)
    assert state["estimator"] is not original
    before = state["estimator"]
    rotated = tmp_path / "old"
    path.rename(rotated)
    assert read(path, state) is None
    path.write_text("y", encoding="utf-8")
    read(path, state)
    assert state["estimator"] is not before
    assert parse.call_count == 4
    path.unlink()
    path.symlink_to(rotated)
    assert read(path, state) is None


def test_release_audit_covers_new_files_and_tracked_ignored_files(tmp_path, monkeypatch):
    (tmp_path / "build").mkdir()
    paths = ["sample.py", "build/tracked", "new.md"]
    for name in paths:
        (tmp_path / name).write_text("demo", encoding="utf-8")
    files = Mock(return_value=("\0".join(paths) + "\0").encode())
    monkeypatch.setattr(audit, "git", files)
    assert list(audit.candidate_files(tmp_path)) == [tmp_path / name for name in paths]
    files.assert_called_once_with(tmp_path, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    with pytest.raises(ValueError):
        audit.run_audit(tmp_path, workspace_only=True, candidate=True)
    files.return_value = b"missing\0"
    with pytest.raises(FileNotFoundError):
        list(audit.candidate_files(tmp_path))


def test_audit_distinguishes_numeric_slices_from_addresses():
    code = b"buffer[" + b"1:" + b":2] = data"
    assert not audit.inspect_file("example.py", code, "candidate")
    for line in (b"text = " + repr(code).encode(), b"# " + code, code + b" # " + code):
        assert audit.inspect_file("example.py", line, "candidate")
    assert audit.inspect_file("example.md", code, "candidate")


def test_audit_rejects_more_secrets_without_echoing_them():
    for name in (".ssh/config", "sample.p8", "a/b.ovpn", "sample.der", "known_hosts.old"):
        hits = audit.inspect_file(name, b"", "candidate")
        assert hits and name not in str(hits)
    for value in (b'{"a": 1, "a": 2}', b'[{"client-secret": 123}]',
                  b"-----BEGIN " + b"PGP PRIVATE KEY BLOCK-----", b"pypi-" + b"x" * 24):
        hits = audit.inspect_file("test.json" if value.startswith((b"{", b"[")) else "test", value, "index")
        assert hits and value.decode() not in str(hits)
