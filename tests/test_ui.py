"""Offline checks for the shared panel, the floating orb and the native settings form."""

from collections import deque
from dataclasses import replace
from itertools import combinations
import tkinter as tk

import pytest

from simorb import settings_dialog as dialog
from simorb.config import AppConfig
from simorb.demo_provider import build_demo_snapshot
from simorb.renderer import TelemetryRenderer, batch_eta_summary, load_tier_color
from simorb.telemetry import ServerSnapshot
from simorb.theme import GREEN, ORANGE, RED, WARN


def test_partial_eta_and_truncated_batch():
    snap = build_demo_snapshot("eda", tick=2)
    assert batch_eta_summary(snap) == ("2/3 项可估", "最长约 18m")
    snap.total_sim_jobs = 9
    assert batch_eta_summary(snap) == ("已估时任务", "最长约 18m")
    snap.batch_eta_s = None
    assert batch_eta_summary(snap) == ("", "")


@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
def test_orb_transparency_tiers_and_status(scale):
    renderer = TelemetryRenderer(scale=scale)
    assert [load_tier_color(x) for x in (39.9, 40, 75, 90)] == [GREEN, WARN, ORANGE, RED]
    snap = build_demo_snapshot("eda")
    for percent in (0, 9.9, 99.9, 100):
        snap.total_pct = percent
        snap.my_cores = snap.other_cores = percent * snap.logical_cpus / 200
        orb = renderer.render_orb(snap, False, False, False).image
        assert orb.size == renderer.orb_size()
        assert orb.getpixel((0, 0))[3] == 0
        assert orb.getpixel((orb.width // 2, orb.height // 2))[3] == 255
    paused = renderer.render_orb(snap, False, True, False).image
    offline = renderer.render_orb(ServerSnapshot(status_text="认证失败"), False, False, False).image
    assert len({img.tobytes() for img in (orb, paused, offline)}) == 3


@pytest.mark.parametrize("mode", ["general", "eda"])
@pytest.mark.parametrize("scale", [1, 1.25, 1.5, 2])
def test_panel_controls_fit_short_screens(mode, scale):
    renderer = TelemetryRenderer(scale=scale)
    snap = build_demo_snapshot(mode)
    snap.hostname = "demo-node-" * 15
    snap.username = "sample-user-" * 10
    snap.sim_jobs = [replace(snap.sim_jobs[0], name="sample_run_" * 20 + f"#{i}") for i in range(8)]
    snap.total_sim_jobs = 10
    # Exercise a series shorter than the total and the optional pin control.
    limit = renderer.s(575)
    result = renderer.render_detail(
        snap, deque([43, 57]), deque([21]), 2, True, False, show_pin_btn=True, max_height=limit
    )
    assert result.image.width == renderer.s(430)
    assert result.image.height <= limit
    assert set(result.hitboxes) == {"settings", "refresh", "pin", "collapse"}
    for x0, y0, x1, y1 in result.hitboxes.values():
        assert 0 < x0 < x1 < result.image.width
        assert 0 < y0 < y1 < result.image.height
        assert y1 - y0 >= renderer.s(27)
    for a, b in combinations(result.hitboxes.values(), 2):
        assert a[2] < b[0] or b[2] < a[0]


def test_panel_shows_nine_estimated_jobs(monkeypatch):
    import json
    from simorb import renderer
    from simorb.telemetry import parse_snapshot

    jobs = [dict(pid=i, name="run", pct=30, pct_approx=True, stage="tran", eta_s=60)
            for i in range(1, 10)]
    snap = parse_snapshot(json.dumps({"static": {}, "total_pct": 10, "sim_jobs": jobs}))
    labels = []
    draw_text = renderer._Canvas.text

    def record(canvas, x, y, text, *args, **kwargs):
        labels.append(text)
        return draw_text(canvas, x, y, text, *args, **kwargs)

    monkeypatch.setattr(renderer._Canvas, "text", record)
    panel = TelemetryRenderer().render_detail(snap, deque(), deque(), 5, True, False, max_height=900)
    assert panel.image.height <= 900
    assert labels.count("≈30.0%") == 9
    assert sum(label.startswith("剩约") for label in labels) == 9


def test_only_known_progress_has_a_bar(monkeypatch):
    from simorb import renderer

    snap = build_demo_snapshot("eda")
    ratios = []
    monkeypatch.setattr(
        renderer._Canvas, "bar", lambda c, x, y, w, h, ratio, *args: ratios.append(ratio)
    )
    TelemetryRenderer().render_detail(snap, deque(), deque(), 2, False, False)
    # Memory, core allocation and two transient jobs. The PSS task has no percentage.
    assert len(ratios) == 4
    assert ratios[-2:] == pytest.approx([j.pct / 100 for j in snap.sim_jobs if j.pct is not None])


@pytest.fixture
def settings(monkeypatch):
    monkeypatch.setattr(dialog, "list_ssh_config_hosts", lambda: [])
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"Tk display unavailable ({exc})")
    root.withdraw()
    try:
        form = dialog.SettingsDialog(root, AppConfig(), first_run=True)
        root.update()
        yield form
    finally:
        root.destroy()


def test_first_run_auth_and_profile_switch(settings):
    form = settings
    assert form.win.winfo_ismapped()
    form._var_host.set("192.0.2.10")
    form._var_user.set("demo")
    for code, key, secret in [("agent", False, False), ("key", True, True), ("password", False, True)]:
        form._var_auth.set(dialog.AUTH_CODE_TO_LABEL[code])
        form._on_auth_changed()
        form.win.update()
        assert bool(form._entry_key.winfo_ismapped()) == key
        assert bool(form._entry_secret.winfo_ismapped()) == secret
    assert form._entry_secret.cget("show")
    assert not form.win.tk.getboolean(form._entry_secret.cget("exportselection"))
    form._password.set("synthetic")
    form._on_add_profile()
    form.win.update()
    assert not form._password.get()
    form._on_delete_profile()
    form.win.update()
    assert form._password.get() == "synthetic"
    form._var_port.set("70000")
    form._on_save()
    assert not form._closed and form._entry_port.instate(["invalid"])
    assert not form._password.get()
    form._var_port.set("22")
    form._on_save()
    assert form._result.saved
    assert form._result.config.get_active_profile().strict_host_key


def test_connection_feedback_is_scoped_to_target(settings, monkeypatch):
    form = settings
    form._var_host.set("192.0.2.10")
    form._var_user.set("demo")
    monkeypatch.setattr(dialog, "test_ssh_connection", lambda *a, **kw: (True, "sample result"))
    form._on_test_connection()
    assert form._btn_test.instate(["disabled"])
    form._var_host.set("192.0.2.11")
    form.win.after(300, form.win.quit)
    form.win.mainloop()
    assert not form._testing
    assert form._lbl_test_status.cget("text") == dialog.TEST_HINT
    form._on_enter_demo()
    assert form._result.enter_demo and not form._result.saved
