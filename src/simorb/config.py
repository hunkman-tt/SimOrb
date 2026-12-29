"""Configuration, multi-server profiles, and %APPDATA%\\SimOrb persistence.

Security invariants:
- Zero hardcoded internal IPs, hostnames, usernames, or private key paths.
- Runtime passwords and key passphrases live strictly in memory (RuntimeCredentials)
  and are NEVER serialized to settings.json or error logs.
"""

from __future__ import annotations

import io
import re
import json
import tempfile
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

AUTH_METHODS = ("auto", "key", "agent", "password")
_FORBIDDEN_PERSIST_KEYS = {"password", "passphrase", "secret", "token"}


def get_data_dir() -> Path:
    """Return per-user writable data directory (defaults to %APPDATA%\\SimOrb on Windows)."""
    override = os.environ.get("SIMORB_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA", "").strip()
        if base:
            return Path(base) / "SimOrb"
        return Path.home() / "AppData" / "Roaming" / "SimOrb"
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    if xdg:
        return Path(xdg) / "simorb"
    return Path.home() / ".config" / "simorb"


def get_settings_path() -> Path:
    return get_data_dir() / "settings.json"


def get_icon_path() -> Path:
    return get_data_dir() / "app.ico"


def get_wake_port_path() -> Path:
    return get_data_dir() / ".wake_port"


def get_error_log_path() -> Path:
    return get_data_dir() / "last_error.log"


def get_user_fonts_dir() -> Path:
    return get_data_dir() / "fonts"


def default_ssh_config_path() -> Path:
    return Path.home() / ".ssh" / "config"


def default_known_hosts_path() -> Path:
    return Path.home() / ".ssh" / "known_hosts"


def _expand_user_path(raw: str) -> str:
    val = (raw or "").strip()
    if not val:
        return ""
    return os.path.expanduser(os.path.expandvars(val))


def list_ssh_config_hosts(ssh_config_path: Optional[Path] = None) -> List[str]:
    """Return concrete (non-wildcard) Host aliases defined in ~/.ssh/config."""
    path = ssh_config_path or default_ssh_config_path()
    if not path.is_file():
        return []
    hosts: List[str] = []
    seen = set()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            low = line.lower()
            if low.startswith("host ") or low.startswith("host\t"):
                tokens = line.split()[1:]
                for tok in tokens:
                    if tok.startswith("#"):
                        break
                    if any(ch in tok for ch in ("*", "?", "!")):
                        continue
                    if tok not in seen:
                        seen.add(tok)
                        hosts.append(tok)
    except Exception:
        return []
    return hosts


def resolve_ssh_config_host(
    host_alias: str,
    ssh_config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Look up HostName, User, Port, IdentityFile, and UserKnownHostsFile from SSH config."""
    alias = (host_alias or "").strip()
    if not alias:
        return {}
    path = ssh_config_path or default_ssh_config_path()
    if not path.is_file():
        return {}
    if not re.fullmatch(r"[\w.:%-]+", alias):
        raise ValueError("Invalid host alias")
    try:
        import paramiko

        # Only forward declarative directives. Never pass Match/Include to lookup.
        allowed = {"host", "hostname", "user", "port", "identityfile", "userknownhostsfile"}
        lines = []
        conditional = False
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            key = re.split(r"[\s=]+", line.strip(), maxsplit=1)[0].lower()
            if key == "match":
                conditional = True
            elif key == "host":
                conditional = False
            if key in allowed and not conditional:
                lines.append(line)
        ssh_conf = paramiko.SSHConfig()
        ssh_conf.parse(io.StringIO("\n".join(lines)))
        lookup = ssh_conf.lookup(alias)
        result: Dict[str, Any] = {}
        if lookup.get("hostname"):
            result["host"] = str(lookup["hostname"]).strip()
        if lookup.get("user"):
            result["username"] = str(lookup["user"]).strip()
        if lookup.get("port"):
            try:
                result["port"] = int(lookup["port"])
            except ValueError:
                pass
        identities = lookup.get("identityfile")
        if identities:
            first_id = identities[0] if isinstance(identities, list) else str(identities)
            result["key_filename"] = _expand_user_path(first_id)
        kh = lookup.get("userknownhostsfile")
        if kh:
            first_kh = kh[0] if isinstance(kh, list) else str(kh)
            if first_kh and first_kh.lower() != "/dev/null":
                result["known_hosts_path"] = _expand_user_path(first_kh)
        return result
    except Exception:
        raise ValueError("Invalid SSH configuration") from None


@dataclass
class ServerProfile:
    """Single remote Linux server connection profile (credentials never stored here)."""

    name: str = ""
    host: str = ""
    port: int = 22
    username: str = ""
    auth_method: str = "auto"  # auto | key | agent | password
    key_filename: str = ""
    ssh_config_host: str = ""
    ssh_config_path: str = ""
    known_hosts_path: str = ""
    strict_host_key: bool = True
    enable_eda_plugin: bool = True

    def __post_init__(self) -> None:
        self.name = str(self.name or "").strip()
        self.host = str(self.host or "").strip()
        self.username = str(self.username or "").strip()
        self.ssh_config_host = str(self.ssh_config_host or "").strip()
        self.ssh_config_path = str(self.ssh_config_path or "").strip()
        self.key_filename = str(self.key_filename or "").strip()
        self.known_hosts_path = str(self.known_hosts_path or "").strip()
        try:
            self.port = max(1, min(65535, int(self.port)))
        except (TypeError, ValueError):
            self.port = 22
        if self.auth_method not in AUTH_METHODS:
            self.auth_method = "auto"
        self.strict_host_key = True  # Migrate legacy permissive profiles.
        self.enable_eda_plugin = bool(self.enable_eda_plugin)

    def display_name(self) -> str:
        return self.name or self.ssh_config_host or self.host or "未命名服务器"

    def effective_ssh_config_path(self) -> Path:
        if self.ssh_config_path:
            return Path(_expand_user_path(self.ssh_config_path))
        return default_ssh_config_path()

    def effective_known_hosts_path(self) -> Path:
        if self.known_hosts_path:
            return Path(_expand_user_path(self.known_hosts_path))
        return default_known_hosts_path()

    def resolved(self) -> "ServerProfile":
        """Return a copy with ~/.ssh/config defaults applied where fields are blank."""
        ssh_defaults: Dict[str, Any] = {}
        alias = self.ssh_config_host or self.host
        if self.ssh_config_host and not (self.host and self.username):
            ssh_defaults = resolve_ssh_config_host(alias, self.effective_ssh_config_path())

        host = self.host or str(ssh_defaults.get("host", ""))
        if self.ssh_config_host and ssh_defaults.get("host") and self.host == self.ssh_config_host:
            host = str(ssh_defaults["host"])
        username = self.username or str(ssh_defaults.get("username", ""))
        port = self.port
        if port == 22 and ssh_defaults.get("port"):
            port = int(ssh_defaults["port"])
        key_file = _expand_user_path(self.key_filename) or str(ssh_defaults.get("key_filename", ""))
        known_hosts = _expand_user_path(self.known_hosts_path) or str(ssh_defaults.get("known_hosts_path", ""))

        return ServerProfile(
            name=self.name or self.ssh_config_host or host,
            host=host,
            port=port,
            username=username,
            auth_method=self.auth_method,
            key_filename=key_file,
            ssh_config_host=self.ssh_config_host,
            ssh_config_path=self.ssh_config_path,
            known_hosts_path=known_hosts,
            strict_host_key=self.strict_host_key,
            enable_eda_plugin=self.enable_eda_plugin,
        )

    def credential_key(self) -> str:
        return json.dumps([self.display_name(), self.host, self.port, self.username,
                           self.auth_method, self.key_filename, self.known_hosts_path,
                           self.ssh_config_host, self.ssh_config_path])

    def is_configured(self) -> bool:
        return bool(self.host and self.username)


class RuntimeCredentials:
    """In-memory-only credential store (never serialized to disk or logs)."""

    def __init__(self) -> None:
        self._store: Dict[str, Tuple[str, str]] = {}

    def set(self, profile_key: str, password: str = "", passphrase: str = "") -> None:
        key = profile_key.strip()
        if not key:
            return
        if password or passphrase:
            self._store[key] = (password, passphrase)
        else:
            self._store.pop(key, None)

    def get(self, profile_key: str) -> Tuple[str, str]:
        return self._store.get(profile_key.strip(), ("", ""))

    def clear(self, profile_key: Optional[str] = None) -> None:
        if profile_key is None:
            self._store.clear()
        else:
            self._store.pop(profile_key.strip(), None)


@dataclass
class AppConfig:
    """Persistent user preferences and server profile list."""

    active_profile: str = ""
    profiles: List[ServerProfile] = field(default_factory=list)

    # Polling & Frost Porcelain display preferences
    refresh_interval: float = 2.0
    opacity: float = 0.96
    topmost: bool = True
    hover_expand: bool = False
    snap_distance: int = 18
    history_points: int = 60

    # Remembered floating orb coordinates (None -> auto top-right)
    pos_x: Optional[int] = None
    pos_y: Optional[int] = None
    linux_anchor: Optional[list] = None

    def normalize(self) -> "AppConfig":
        self.refresh_interval = max(0.5, min(30.0, float(self.refresh_interval)))
        self.opacity = max(0.45, min(1.0, float(self.opacity)))
        self.history_points = max(20, min(240, int(self.history_points)))
        self.snap_distance = max(0, min(60, int(self.snap_distance)))
        self.topmost = bool(self.topmost)
        self.hover_expand = bool(self.hover_expand)
        anchor = self.linux_anchor
        if not (isinstance(anchor, list) and len(anchor) == 3
                and isinstance(anchor[0], str) and re.fullmatch(r"[0-9a-f]{16}", anchor[0])
                and all(type(n) is int and abs(n) <= 65536 for n in anchor[1:])):
            self.linux_anchor = None

        # Deduplicate profile names while preserving order
        deduped: List[ServerProfile] = []
        seen = set()
        for prof in self.profiles:
            name = prof.display_name()
            if name in seen:
                idx = 2
                while f"{name} ({idx})" in seen:
                    idx += 1
                name = f"{name} ({idx})"
            prof.name = name
            seen.add(name)
            deduped.append(prof)
        self.profiles = deduped

        if self.profiles:
            names = {p.name for p in self.profiles}
            if self.active_profile not in names:
                self.active_profile = self.profiles[0].name
        else:
            self.active_profile = ""
        return self

    def get_active_profile(self) -> Optional[ServerProfile]:
        if not self.profiles:
            return None
        for p in self.profiles:
            if p.name == self.active_profile:
                return p
        return self.profiles[0]

    def has_valid_profile(self) -> bool:
        active = self.get_active_profile()
        return active is not None and active.is_configured()

    def set_active_profile(self, name: str) -> bool:
        for p in self.profiles:
            if p.name == name:
                self.active_profile = p.name
                return True
        return False

    def upsert_profile(self, profile: ServerProfile, old_name: Optional[str] = None) -> None:
        target = (old_name or profile.name).strip()
        for idx, existing in enumerate(self.profiles):
            if existing.name == target:
                self.profiles[idx] = profile
                if self.active_profile == target:
                    self.active_profile = profile.display_name()
                self.normalize()
                return
        self.profiles.append(profile)
        if not self.active_profile:
            self.active_profile = profile.display_name()
        self.normalize()

    def remove_profile(self, name: str) -> bool:
        before = len(self.profiles)
        self.profiles = [p for p in self.profiles if p.name != name]
        self.normalize()
        return len(self.profiles) < before


def _profile_from_dict(raw: Dict[str, Any]) -> ServerProfile:
    valid_fields = set(ServerProfile.__dataclass_fields__.keys())
    clean = {
        k: v
        for k, v in raw.items()
        if k in valid_fields and k.lower() not in _FORBIDDEN_PERSIST_KEYS
    }
    return ServerProfile(**clean)


def load_config(settings_path: Optional[Path] = None) -> AppConfig:
    """Load persisted settings from %APPDATA%\\SimOrb\\settings.json."""
    path = settings_path or get_settings_path()
    cfg = AppConfig()
    if path.is_file():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                profiles_raw = raw.get("profiles")
                if isinstance(profiles_raw, list):
                    cfg.profiles = [
                        _profile_from_dict(item)
                        for item in profiles_raw
                        if isinstance(item, dict)
                    ]
                elif raw.get("host"):
                    # Clean import for legacy flat single-host JSON format
                    cfg.profiles = [
                        ServerProfile(
                            name=str(raw.get("host_alias") or raw.get("host") or "Server 1"),
                            host=str(raw.get("host") or ""),
                            port=int(raw.get("port") or 22),
                            username=str(raw.get("username") or ""),
                            key_filename=str(raw.get("key_filename") or ""),
                            ssh_config_host=str(raw.get("host_alias") or ""),
                            ssh_config_path=str(raw.get("ssh_config_path") or ""),
                            known_hosts_path=str(raw.get("known_hosts_path") or ""),
                        )
                    ]

                if isinstance(raw.get("active_profile"), str):
                    cfg.active_profile = raw["active_profile"]

                scalar_fields = (
                    "refresh_interval",
                    "opacity",
                    "topmost",
                    "hover_expand",
                    "snap_distance",
                    "history_points",
                    "pos_x",
                    "pos_y",
                    "linux_anchor",
                )
                for field_name in scalar_fields:
                    if field_name in raw:
                        setattr(cfg, field_name, raw[field_name])
        except Exception:
            pass
    return cfg.normalize()


def _strip_secrets(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_secrets(v)
            for k, v in obj.items()
            if k.lower() not in _FORBIDDEN_PERSIST_KEYS
        }
    if isinstance(obj, list):
        return [_strip_secrets(v) for v in obj]
    return obj


def save_config(cfg: AppConfig, settings_path: Optional[Path] = None) -> Path:
    """Persist user preferences atomically without ever writing passwords or passphrases."""
    cfg.normalize()
    path = settings_path or get_settings_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = _strip_secrets(asdict(cfg))
    if cfg.linux_anchor is None:
        payload.pop("linux_anchor")
    stream = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8",
                                         suffix=".json.tmp", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            json.dump(payload, stream, indent=2, ensure_ascii=False)
            stream.write("\n")
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path
