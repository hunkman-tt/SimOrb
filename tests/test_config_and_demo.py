"""Unit tests for sanitized config persistence, ~/.ssh/config parsing, and Demo rendering."""

from __future__ import annotations

import json
from collections import deque
from pathlib import Path

from simorb.collector import ServerSnapshot
from simorb.config import (
    AppConfig,
    RuntimeCredentials,
    ServerProfile,
    list_ssh_config_hosts,
    load_config,
    resolve_ssh_config_host,
    save_config,
)
from simorb.demo_provider import build_demo_history, build_demo_snapshot
from simorb.main import export_demo_shots
from simorb.renderer import TelemetryRenderer


class TestSanitizedConfigAndSSHConfig:
    def test_fresh_config_has_zero_hardcoded_defaults(self, tmp_path: Path, monkeypatch) -> None:
        monkeypatch.setenv("SIMORB_DATA_DIR", str(tmp_path))
        cfg = load_config()
        assert cfg.profiles == []
        assert cfg.active_profile == ""
        assert cfg.has_valid_profile() is False

        snap = ServerSnapshot()
        assert snap.host == ""
        assert snap.hostname == ""
        assert snap.username == ""
        assert snap.logical_cpus == 1

    def test_multi_profile_roundtrip_and_no_secret_persistence(self, tmp_path: Path) -> None:
        settings_file = tmp_path / "settings.json"
        cfg = AppConfig(
            active_profile="Cluster A",
            profiles=[
                ServerProfile(
                    name="Cluster A",
                    host="192.0.2.10",
                    port=2222,
                    username="engineer",
                    auth_method="key",
                    key_filename="~/.ssh/id_ed25519",
                    strict_host_key=True,
                    enable_eda_plugin=True,
                ),
                ServerProfile(
                    name="HPC Node B",
                    host="198.51.100.24",
                    port=22,
                    username="researcher",
                    auth_method="password",
                    strict_host_key=False,
                    enable_eda_plugin=False,
                ),
            ],
            refresh_interval=3.0,
            opacity=0.92,
        )
        creds = RuntimeCredentials()
        marker = "ephemeral-memory-only-password"
        creds.set("HPC Node B", password=marker)

        save_config(cfg, settings_file)
        raw_text = settings_file.read_text(encoding="utf-8")
        assert "ephemeral-memory-only-password" not in raw_text
        raw_json = json.loads(raw_text)
        for p in raw_json["profiles"]:
            assert "password" not in p
            assert "passphrase" not in p

        reloaded = load_config(settings_file)
        assert reloaded.has_valid_profile() is True
        assert reloaded.active_profile == "Cluster A"
        assert len(reloaded.profiles) == 2
        assert reloaded.profiles[0].port == 2222
        assert reloaded.profiles[0].strict_host_key is True
        assert reloaded.profiles[1].enable_eda_plugin is False
        assert reloaded.refresh_interval == 3.0

    def test_ssh_config_parsing_skips_wildcards(self, tmp_path: Path) -> None:
        ssh_cfg = tmp_path / "config"
        ssh_cfg.write_text(
            "Host *\n"
            "  ServerAliveInterval 30\n\n"
            "Host eda-sim-01\n"
            "  HostName 192.0.2.55\n"
            "  User alice\n"
            "  Port 2202\n"
            "  IdentityFile ~/.ssh/id_ed25519\n\n"
            "Host hpc-*\n"
            "  User ignored\n",
            encoding="utf-8",
        )
        hosts = list_ssh_config_hosts(ssh_cfg)
        assert hosts == ["eda-sim-01"]

        resolved = resolve_ssh_config_host("eda-sim-01", ssh_cfg)
        assert resolved["host"] == "192.0.2.55"
        assert resolved["username"] == "alice"
        assert resolved["port"] == 2202
        assert resolved["key_filename"].endswith("id_ed25519")


class TestDemoProviderAndRenderer:
    def test_demo_snapshots_use_rfc5737_doc_ips(self) -> None:
        eda = build_demo_snapshot("eda", tick=3)
        gen = build_demo_snapshot("general", tick=3)
        assert eda.is_demo is True
        assert eda.host.startswith("192.0.2.")
        assert eda.jobs_mode == "eda"
        assert eda.spectre_cnt == 3
        assert eda.batch_eta_s is not None and eda.batch_eta_s > 0

        assert gen.is_demo is True
        assert gen.host.startswith("198.51.100.")
        assert gen.jobs_mode == "process"
        assert gen.spectre_cnt == 0
        assert len(gen.sim_jobs) >= 3

    def test_renderer_orb_and_both_detail_modes(self) -> None:
        renderer = TelemetryRenderer(scale=1.0)

        # EDA mode detail + orb
        snap_eda = build_demo_snapshot("eda", tick=1)
        th, mh = build_demo_history("eda", points=30)
        orb_res = renderer.render_orb(snap_eda, expanded=False, paused=False, hovered=False)
        assert orb_res.image.mode == "RGBA"
        assert orb_res.image.size == renderer.orb_size()

        det_eda = renderer.render_detail(
            snap=snap_eda,
            total_hist=deque(th, maxlen=60),
            my_hist=deque(mh, maxlen=60),
            refresh_sec=2.0,
            pinned=True,
            paused=False,
        )
        assert det_eda.image.mode == "RGBA"
        assert det_eda.image.width > 400
        assert {"collapse", "refresh", "settings"}.issubset(det_eda.hitboxes.keys())

        # General Linux process mode + long username legend check
        snap_gen = build_demo_snapshot("general", tick=1)
        snap_gen.username = "very_long_researcher_name"
        det_gen = renderer.render_detail(
            snap=snap_gen,
            total_hist=deque(th, maxlen=60),
            my_hist=deque(mh, maxlen=60),
            refresh_sec=2.0,
            pinned=False,
            paused=False,
        )
        assert det_gen.image.mode == "RGBA"
        assert det_gen.image.height > 300

        # Disconnected / error state smoke test
        err_snap = ServerSnapshot(
            connected=False,
            status_text="认证失败",
            error_text="SSH 认证被拒绝，请检查私钥或口令",
            hostname="sim-node-01",
            host="192.0.2.10",
            username="alex",
        )
        det_err = renderer.render_detail(
            snap=err_snap,
            total_hist=deque([], maxlen=60),
            my_hist=deque([], maxlen=60),
            refresh_sec=2.0,
            pinned=True,
            paused=False,
        )
        assert det_err.image.mode == "RGBA"

    def test_export_demo_shots_creates_pngs(self, tmp_path: Path) -> None:
        files = export_demo_shots(tmp_path, scale=1.0)
        assert len(files) == 4
        for p in files:
            assert p.is_file()
            assert p.stat().st_size > 4096
