"""Persistent read-only SSH collector for Linux server telemetry + EDA / general job tracking.

Safety & compliance:
- Strictly read-only: reads /proc/stat, /proc/loadavg, /proc/meminfo, /proc/cpuinfo,
  and /proc/<pid>/* plus tail(<=10KB) of spectre.out ONLY for processes owned by the
  authenticated SSH user (os.getuid()).
- Never inspects, opens, or interacts with any other user's processes.
- Remote probe automatically exits on stdin EOF or idle timeout (25s), preventing orphans.
- Supports SSH keys (including passphrase-protected keys), ~/.ssh/config, SSH Agent,
  and runtime memory-only passwords without writing credentials to disk.
"""

from __future__ import annotations

import base64
import logging
import re
import socket
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Tuple

import paramiko

from simorb.config import AppConfig, RuntimeCredentials, ServerProfile
from simorb.probe import REMOTE_PROBE_PY
from simorb.telemetry import (
    FRAME_LIMIT, JobItem, ServerSnapshot, SimJobItem, decode_frame as _decode_frame, parse_snapshot,
)

# Keep transport traces (including peer-supplied banners) out of application logs.
_transport_log = logging.getLogger("simorb.ssh_transport")
_transport_log.addHandler(logging.NullHandler())
_transport_log.propagate = False


class _ProbeUnavailable(Exception):
    pass


def _retryable(exc: Exception) -> bool:
    """Retry transport loss only. Unknown SSH errors require human review."""
    if isinstance(exc, (FileNotFoundError, PermissionError, IsADirectoryError, ValueError)):
        return False
    if isinstance(exc, (paramiko.AuthenticationException, paramiko.BadHostKeyException,
                        paramiko.PasswordRequiredException)):
        return False
    if type(exc) is paramiko.SSHException:
        return str(exc).lower().startswith((
            "error reading ssh protocol banner", "ssh session not active",
            "no existing session", "timeout opening channel", "socket is closed",
            "server connection dropped", "channel closed", "eof in transport thread",
        ))
    return isinstance(exc, (OSError, EOFError))


def _friendly_ssh_error(exc: Exception) -> Tuple[str, str]:
    """Map Paramiko/socket exceptions to concise Chinese status badges & readable messages."""
    if isinstance(exc, _ProbeUnavailable):
        return "采集失败", "远端探针启动失败，请检查 Python 3 和执行权限"
    if isinstance(exc, (ValueError, FileNotFoundError, PermissionError)):
        return "配置错误", "请检查主机、密钥及 known_hosts 文件与权限"
    if isinstance(exc, paramiko.PasswordRequiredException):
        return "需密钥口令", "私钥已加密，请在连接设置中输入内存口令或启用 SSH Agent"
    if isinstance(exc, paramiko.BadHostKeyException):
        return "指纹不匹配", "主机指纹变更或与 known_hosts 不一致"
    if isinstance(exc, paramiko.AuthenticationException):
        return "认证失败", "SSH 认证被拒绝，请检查用户名、私钥、SSH Agent 或密码"
    if isinstance(exc, paramiko.SSHException):
        msg = str(exc)
        if "not found in known_hosts" in msg.lower() or "unknown" in msg.lower():
            return "未知主机", "严格指纹校验已开启：主机不在 known_hosts 中"
        return "SSH 错误", "SSH 握手或通道异常"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "连接超时", "连接远端服务器超时，请检查主机地址、端口与网络可达性"
    if isinstance(exc, socket.gaierror):
        return "解析失败", "无法解析主机名，请检查主机地址或 ~/.ssh/config"
    if isinstance(exc, ConnectionRefusedError):
        return "拒绝连接", "目标主机拒绝 SSH 连接，请确认端口与 sshd 服务状态"
    return "连接异常", "无法完成安全连接或读取数据"


def _frame(channel, limit=FRAME_LIMIT, timeout=12.0):
    """Bound elapsed time and aggregate stdout/stderr, even for trickle input."""
    deadline = time.monotonic() + timeout
    data = bytearray()
    errors = 0
    while time.monotonic() < deadline:
        if channel.recv_stderr_ready():
            errors += len(channel.recv_stderr(4096))
            if errors > 8192:
                raise ValueError("Excess stderr")
        if channel.recv_ready():
            chunk = channel.recv(min(4096, limit + 1 - len(data)))
            if not chunk:
                raise EOFError()
            data.extend(chunk)
            if len(data) > limit:
                raise ValueError("Oversize frame")
            if b"\n" in chunk:
                if data.count(b"\n") != 1 or not data.endswith(b"\n"):
                    raise ValueError("Unexpected data")
                return data.decode("utf-8")
        elif channel.closed or channel.eof_received:
            raise EOFError()
        else:
            time.sleep(0.01)
    raise TimeoutError()


def _exec(client, command, timeout):
    # Channel.exec_command waits for server acknowledgement independently of recv timeouts.
    guard = threading.Timer(timeout, client.close)
    guard.daemon = True
    guard.start()
    try:
        # Use the channel directly. ChannelStdinFile.__del__ calls shutdown_write
        # even after its transport has been detached by a concurrent stop.
        transport = client.get_transport()
        if transport is None:
            raise EOFError()
        channel = transport.open_session(timeout=timeout)
        channel.settimeout(timeout)
        channel.exec_command(command)
        return channel
    finally:
        guard.cancel()


def _load_trust(client, path):
    # Paramiko's file loader silently skips some malformed or unsupported entries.
    store = client.get_host_keys()
    with path.open(encoding="utf-8-sig") as stream:
        for line in stream:
            fields = line.strip().split()
            if not fields or fields[0].startswith("#"):
                continue
            if len(fields) < 3 or fields[0].startswith("@"):
                raise ValueError("Invalid or unsupported known_hosts record")
            entry = paramiko.hostkeys.HostKeyEntry.from_line(" ".join(fields[:3]))
            if entry is None or not entry.valid:
                raise ValueError("Unsupported host key")
            for name in entry.hostnames:
                current = store.lookup(name)
                kind = entry.key.get_name()
                if current and kind in current and current[kind] != entry.key:
                    raise ValueError("Conflicting host keys")
                store.add(name, kind, entry.key)


def open_ssh_client(
    profile: ServerProfile,
    password: str = "",
    passphrase: str = "",
    timeout: float = 8.0,
) -> paramiko.SSHClient:
    """Create and connect a Paramiko SSHClient honoring profile auth and host-key policies."""
    resolved = profile.resolved()
    if not resolved.host or not resolved.username:
        raise ValueError("服务器主机地址或用户名未配置")

    if not re.fullmatch(r"[\w.:%-]+", resolved.host):
        raise ValueError("Invalid hostname")
    kh = resolved.effective_known_hosts_path()
    if not kh.is_file():
        raise FileNotFoundError("Missing known_hosts")

    connect_kwargs = dict(
        hostname=resolved.host,
        port=resolved.port,
        username=resolved.username,
        timeout=timeout,
        channel_timeout=timeout,
        banner_timeout=timeout,
        auth_timeout=timeout,
        compress=True,
    )

    auth = resolved.auth_method
    key_file = resolved.key_filename if resolved.key_filename else None

    if auth == "password":
        if not password:
            raise paramiko.AuthenticationException("密码登录模式需要在连接设置中输入运行时密码")
        connect_kwargs.update(
            password=password,
            allow_agent=False,
            look_for_keys=False,
        )
    elif auth == "agent":
        connect_kwargs.update(
            allow_agent=True,
            look_for_keys=False,
        )
    elif auth == "key":
        if not key_file or not Path(key_file).is_file():
            raise FileNotFoundError("未找到 SSH 私钥文件")
        connect_kwargs.update(
            key_filename=key_file,
            passphrase=passphrase or None,
            allow_agent=False,
            look_for_keys=False,
        )
    else:
        # auto: prefer explicit key if present, plus SSH Agent and ~/.ssh defaults
        if key_file and Path(key_file).is_file():
            connect_kwargs["key_filename"] = key_file
        if passphrase:
            connect_kwargs["passphrase"] = passphrase
        connect_kwargs.update(
            allow_agent=True,
            look_for_keys=True,
        )

    client = paramiko.SSHClient()
    try:
        client.set_log_channel(_transport_log.name)
        # An explicit file is an independent trust store.
        try:
            _load_trust(client, kh)
        except Exception:
            raise ValueError("Cannot load known_hosts") from None
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        client.connect(**connect_kwargs)
        transport = client.get_transport()
        if transport is not None:
            transport.set_keepalive(15)
        return client
    except Exception:
        client.close()
        raise


def test_ssh_connection(
    profile: ServerProfile,
    password: str = "",
    passphrase: str = "",
    timeout: float = 8.0,
) -> Tuple[bool, str]:
    """Run a fast read-only SSH & python3 availability check for the Settings dialog."""
    client: Optional[paramiko.SSHClient] = None
    t0 = time.perf_counter()
    try:
        client = open_ssh_client(profile, password=password, passphrase=passphrase, timeout=timeout)
        # Some login shells remove single quotes from a quoted -c argument.
        probe_cmd = (
            'python3 -I -B -S -c "import signal;signal.alarm(8);import json,os,platform,socket;'
            'print(json.dumps(dict(host=socket.gethostname(),cpus=os.cpu_count() or 1,'
            'py=platform.python_version(),sys=platform.system())))"'
        )
        channel = _exec(client, probe_cmd, timeout)
        info = _decode_frame(_frame(channel, 4096, timeout))
        if info.get("sys") != "Linux":
            return False, "远端系统不兼容，需要 Linux /proc"
        if "py" in info and tuple(map(int, info["py"].split(".")[:2])) < (3, 6):
            return False, "远端需要 Python 3.6 或更新版本"
        return True, f"连接成功 · Linux · {(time.perf_counter() - t0) * 1000:.0f} ms"
    except Exception as exc:
        short, detail = _friendly_ssh_error(exc)
        return False, f"{short}：{detail}"
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


class SSHMetricsCollector:
    """Background thread maintaining 1 persistent read-only SSH stream to the active server."""

    def __init__(
        self,
        cfg: AppConfig,
        on_snapshot: Callable[[ServerSnapshot], None],
        credentials: Optional[RuntimeCredentials] = None,
    ) -> None:
        self.cfg = cfg
        self._credentials = credentials or RuntimeCredentials()
        self._on_snapshot = on_snapshot
        self._stop_evt = threading.Event()
        self._wake_evt = threading.Event()
        self._reconnect_evt = threading.Event()
        self._paused = False
        self._interval = cfg.refresh_interval
        self._lock = threading.Lock()
        self._connection_lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self._client: Optional[paramiko.SSHClient] = None
        self._channel: Optional[paramiko.Channel] = None

    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_running():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._run_loop, name="simorb-ssh", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_evt.set()
        self._reconnect_evt.set()
        self._wake_evt.set()
        self._close_connection()
        if self.is_running():
            self._thread.join(timeout=2.0)

    def update_config(self, cfg: AppConfig, credentials: Optional[RuntimeCredentials] = None) -> None:
        with self._lock:
            self.cfg = cfg
            self._interval = max(0.5, min(30.0, float(cfg.refresh_interval)))
            if credentials is not None:
                self._credentials = credentials
        self.trigger_reconnect()

    def set_interval(self, seconds: float) -> None:
        with self._lock:
            self._interval = max(0.5, min(30.0, float(seconds)))
        self._wake_evt.set()

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused
        self._wake_evt.set()

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def trigger_refresh(self) -> None:
        self._wake_evt.set()

    def trigger_reconnect(self) -> None:
        self._close_connection(reconnect=True)

    def _active_profile(self) -> Optional[ServerProfile]:
        with self._lock:
            prof = self.cfg.get_active_profile()
            return prof

    def _emit_status(self, status: str, error: str = "") -> None:
        prof = self._active_profile()
        snap = ServerSnapshot(
            connected=False,
            status_text=status,
            error_text=error,
            local_time=time.time(),
            host=prof.host if prof else "",
            hostname=prof.display_name() if prof else "SimOrb",
            username=prof.username if prof else "",
        )
        self._on_snapshot(snap)

    def _close_connection(self, *, reconnect=False) -> None:
        with self._connection_lock:
            if reconnect:
                self._reconnect_evt.set()
                self._wake_evt.set()
            ch, cli = self._channel, self._client
            self._channel = self._client = None
        if ch is not None:
            try:
                if not ch.closed:
                    ch.settimeout(0.25)
                    ch.sendall(b"q\n")
            except Exception:
                pass
            try:
                ch.close()
            except Exception:
                pass
        if cli is not None:
            try:
                cli.close()
            except Exception:
                pass

    def _connect_and_start_probe(self, profile: ServerProfile):
        self._close_connection()
        password, passphrase = self._credentials.get(profile.credential_key())
        client = open_ssh_client(profile, password=password, passphrase=passphrase, timeout=8.0)
        with self._connection_lock:
            self._client = client
        # Only fixed source and a boolean flag cross the command boundary.
        b64 = base64.b64encode(REMOTE_PROBE_PY.encode("utf-8")).decode("ascii")
        if len(b64) + 1 > 131072:
            raise ValueError("Probe exceeds bootstrap limit")
        eda_flag = "1" if profile.enable_eda_plugin else "0"
        remote_cmd = (
            f'python3 -I -B -S -u -c "import signal;signal.alarm(25);import base64,os,sys;os.environ.update(SIMORB_EDA_PLUGIN=str({eda_flag}));'
            'ns={};exec(base64.b64decode(sys.stdin.readline(131072)).decode(),ns,ns)"'
        )
        try:
            if self._stop_evt.is_set() or self._reconnect_evt.is_set():
                raise EOFError()
            channel = _exec(client, remote_cmd, 8.0)
            with self._connection_lock:
                if self._client is not client:
                    raise EOFError()
                self._channel = channel
            channel.settimeout(12.0)
            channel.sendall((b64 + "\n").encode("ascii"))
        except Exception:
            self._close_connection()
            raise
        return channel

    def _parse_line(self, profile: ServerProfile, raw_line: str, rtt_ms: float) -> ServerSnapshot:
        return parse_snapshot(raw_line, host=profile.host, label=profile.display_name(),
                              username=profile.username, rtt_ms=rtt_ms)

    def _wait_for_tick(self, channel) -> bool:
        with self._lock:
            interval = self._interval
        end = time.monotonic() + interval
        while not self._stop_evt.is_set() and not self._reconnect_evt.is_set():
            remaining = end - time.monotonic()
            if remaining <= 0 or self._wake_evt.wait(min(10.0, remaining)):
                self._wake_evt.clear()
                return not (self._stop_evt.is_set() or self._reconnect_evt.is_set() or self.is_paused())
            if remaining > 10:
                channel.sendall(b"ping\n")
        return False

    def _run_loop(self) -> None:
        backoff = 1
        while not self._stop_evt.is_set():
            self._wake_evt.clear()
            if self.is_paused():
                if not self._stop_evt.is_set():
                    self._wake_evt.wait()
                continue
            if self._reconnect_evt.is_set():
                backoff = 1
                self._reconnect_evt.clear()
            if self._stop_evt.is_set():
                break
            profile = self._active_profile()
            if profile is None or not profile.is_configured():
                self._emit_status("未配置", "请右键打开「连接设置」配置服务器")
                self._wake_evt.wait(timeout=3.0)
                continue

            self._emit_status("连接中...")
            try:
                sent = time.perf_counter()
                channel = self._connect_and_start_probe(profile)
                frames = 0
                while not self._stop_evt.is_set() and not self._reconnect_evt.is_set():
                    try:
                        line = _frame(channel)
                    except EOFError:
                        if not frames and channel.exit_status_ready() and channel.recv_exit_status() in (1, 2, 126, 127):
                            raise _ProbeUnavailable() from None
                        raise
                    if self._stop_evt.is_set() or self._reconnect_evt.is_set() or self.is_paused():
                        break
                    rtt_ms = (time.perf_counter() - sent) * 1000.0
                    snap = self._parse_line(profile, line, rtt_ms)
                    self._on_snapshot(snap)
                    frames += 1
                    # A flapping server can deliver one frame on every attempt.
                    if frames >= 2:
                        backoff = 1
                    if not self._wait_for_tick(channel):
                        break
                    sent = time.perf_counter()
                    channel.sendall(b"\n")
            except Exception as exc:
                self._close_connection()
                if self._stop_evt.is_set() or self._reconnect_evt.is_set() or self.is_paused():
                    continue
                short, detail = _friendly_ssh_error(exc)
                if not _retryable(exc):
                    self._emit_status(short, detail)
                    while not self._stop_evt.is_set() and not self._reconnect_evt.is_set():
                        self._wake_evt.wait()
                        self._wake_evt.clear()
                    continue
                self._emit_status(f"重连({backoff}s)", detail)
                # Refresh and interval changes must not defeat network backoff.
                self._reconnect_evt.wait(timeout=backoff)
                backoff = min(30, backoff * 2)
            finally:
                self._close_connection()
