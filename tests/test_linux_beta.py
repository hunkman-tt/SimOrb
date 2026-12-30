"""Headless coverage for X11 desktop policy, geometry and native pixel formats."""
from __future__ import annotations

import json
import os
import struct
import sys
import time
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from simorb.config import AppConfig, load_config, save_config
from simorb.linux_app import Desktop
from simorb.linux_layout import Screen, card_position, nearest, remember, restore
from simorb.linux_windows import Windows
from simorb.linux_x11 import Surface, Tray, X11, bands, pixels
from simorb.probe import REMOTE_PROBE_PY
from simorb.renderer import TelemetryRenderer
from simorb.telemetry import MAX_SIM_JOBS, ServerSnapshot

ORB = (74, 74)
PRIMARY = Screen("0" * 16, 0, 0, 1024, 768)
OTHER = Screen("1" * 16, 1024, 0, 1280, 900)


def test_low_cpu_high_rss_does_not_abort_shared_probe():
    # Execute the actual sampling function with synthetic /proc counters.
    code = REMOTE_PROBE_PY
    procs = {1: ("bash", 12, 1, 1, 99), 2: ("solver", 12, 1, 1, 80),
             3: ("small", 12, 1, 1, 79)}
    ns = dict(time=time, MAX_SIM_JOBS=MAX_SIM_JOBS, prev_t=0, prev_busy=0, prev_total=0, prev_iow=0,
              prev_procs=procs, HZ=100, logical_cpus=4, ENABLE_EDA=True,
              static_info={}, job_cache={}, read_cpu_stat=lambda: (1, 4, 0),
              read_my_procs=lambda: procs, read_uptime=lambda: 100,
              read_loadavg=lambda: (0, 0, 0, 0, 3), read_meminfo=lambda: (8, 1, 7, 12.5))
    exec(code[code.index("IGNORED_IDLE_COMMS ="):code.index("@contextmanager")], ns)
    exec(code[code.index("def sample_once()"):code.index("sys.stdout.write")], ns)
    for _ in range(2):
        frame = ns["sample_once"]()
        assert frame["jobs_mode"] == "process"
        assert [item["name"] for item in frame["sim_jobs"]] == ["solver"]


def test_monitor_anchor_survives_restart_unplug_and_reorder(tmp_path):
    cfg = AppConfig()
    pos = (2200, 791)
    remember(cfg, OTHER, pos, ORB)
    path = save_config(cfg, tmp_path / "prefs")
    cfg = load_config(path)
    assert restore(cfg, [OTHER, PRIMARY], ORB) == pos
    assert restore(cfg, [PRIMARY], ORB) == (920, 659)
    resized = Screen(OTHER.key, -800, 40, 800, 600)
    assert restore(cfg, [PRIMARY, resized], ORB) == (-104, 531)
    assert restore(cfg, [PRIMARY, OTHER], ORB) == pos
    assert load_config(path).linux_anchor == cfg.linux_anchor


@pytest.mark.parametrize("anchor", [[], {}, ["invalid", 1, 1], ["a"*16, 3, True],
                                    ["0"*16, 1000000, 0], ["0"*16, [], 1]])
def test_invalid_anchor_never_persists_arbitrary_values(tmp_path, anchor):
    prefs = tmp_path / "prefs"
    prefs.write_text(json.dumps(dict(linux_anchor=anchor, pos_x="bad", pos_y=2)))
    cfg = load_config(prefs)
    assert cfg.linux_anchor is None
    assert restore(cfg, [PRIMARY], ORB) == (939, 101)
    save_config(cfg, prefs)
    assert "linux_anchor" not in json.loads(prefs.read_text())


def test_legacy_position_gap_snap_work_area_and_small_screen():
    left = Screen(OTHER.key, -1400, 50, 1100, 760)
    screens = [PRIMARY, left]
    cfg = AppConfig(pos_x=-220, pos_y=180)
    assert nearest(screens, (-220, 180), ORB) == left
    assert restore(cfg, screens, ORB) == (-374, 180)
    assert left.clamp((-385, 51), ORB, 18) == (-376, 52)
    assert PRIMARY.work_area((0, 28, 2400, 740)).default(ORB) == (939, 129)
    assert PRIMARY.work_area((0, 0, 0, 0)) == PRIMARY
    assert Screen(OTHER.key, 0, 0, 64, 64).default(ORB) == (0, 0)


@pytest.mark.parametrize("orb", [(1024, 0), (1800, 730), (2170, 455), (1260, 375)])
def test_card_prefers_space_inside_current_screen(orb):
    size = 430, 540
    x, y = card_position(OTHER, orb, ORB, size)
    assert 1024 <= x <= 2304 - size[0] and 0 <= y <= 900 - size[1]
    assert x >= orb[0]+64 or x+430 <= orb[0]+10 or y >= orb[1]+64 or y+540 <= orb[1]+10


def test_orb_shape_excludes_shadow_and_corners():
    img = TelemetryRenderer().render_orb(ServerSnapshot(), False, False, False).image
    rects = list(struct.iter_unpack("=hhHH", bands(img)))
    assert 1 < len(rects) < img.height

    def hit(px, py):
        return any(x <= px < x+w and y <= py < y+h for x, y, w, h in rects)

    assert hit(37, 37) and not hit(3, 3) and not hit(37, 70)
    assert not hit(12, 12) and hit(37, 12)


def test_argb_premultiplication_vnc_padding_and_opaque_bgr():
    img = Image.new("RGBA", (1, 1), (255, 0, 0, 128))
    assert pixels(img, 32, 0.5) == bytes((0, 0, 64, 64))
    assert pixels(img, 16, 1.0) == bytes((0, 248, 0, 0))
    assert pixels(img, 24, 1.0)[:3] == bytes((0, 0, 255))


def test_stale_virtual_screen_after_resize():
    x = X11.__new__(X11)
    x.lib, x.conn = Mock(), None
    x.lib.xcb_connection_has_error.return_value = 0
    x.root, x.randr15 = 1, True
    x._randr_screens = lambda: [PRIMARY, OTHER]
    x.request = lambda *_: bytes(16) + struct.pack("=HH", 800, 600)
    x.property32 = lambda *_: ()
    assert x.screens() == [Screen(PRIMARY.key, 0, 0, 800, 600)]


@pytest.mark.skipif(sys.platform != "linux" or not os.getenv("SIMORB_TEST_X11"),
                    reason="Requires a dedicated X11 test display")
def test_live_display_can_shape_and_repaint_orb():
    x = X11()
    try:
        assert x.screens() and x.shape_version >= (1, 1)
        surface = Surface(x, "SimOrb")
        image = TelemetryRenderer().render_orb(ServerSnapshot(), False, False, False).image
        surface.move((24, 24))
        for cycle in range(2):
            surface.paint(image, 0.96)
            geo = x.request("get_geometry", surface.wid)
            assert struct.unpack_from("=hhHH", geo, 12) == (24, 24, 74, 74)
            kind = 2 if surface.depth == 32 else 0
            shape = x.request("shape_get_rectangles", surface.wid, kind, lib=x.shape)
            assert shape[32:] == bands(image)
            surface.hide()
        surface.close()
        x.request("get_geometry", x.root)
        assert not [event for event in x.events() if event[0] == 0]
    finally:
        x.close()


def test_xembed_requires_viewable_icon_then_revokes_on_manager_exit():
    x = Mock()
    x.owner.return_value = 99
    tray = Tray(x)
    tray.manager, tray.icon, tray.retry = 99, Mock(), float("inf")
    icon = tray.icon
    tree = bytes(12) + struct.pack("=I", 12)
    x.request.side_effect = [tree, bytes(27)]
    tray.update()
    assert not tray.ready
    x.request.side_effect = [tree, bytes(26)+b"\x02", None]
    tray.update()
    assert tray.ready
    x.owner.return_value = 0
    tray.update()
    icon.close.assert_called_once()
    assert not tray.ready and tray.icon is None


def test_no_lost_window_when_panel_goes_away():
    w = Windows.__new__(Windows)
    w.x = w.tray = None
    w.next_check = 0
    w.screens = [PRIMARY]
    w.tk_screens = lambda: [PRIMARY]
    w.app = SimpleNamespace(hidden=True, anchor=None, draw=Mock(),
                            session=SimpleNamespace(cfg=AppConfig(topmost=False)))
    w.refresh()
    w.app.draw.assert_called_once()
    assert not w.app.hidden
    Desktop.hide(SimpleNamespace(windows=w))
    assert not w.docked


def test_pinned_detail_and_hover_delays():
    app = Desktop.__new__(Desktop)
    app.session = SimpleNamespace(cfg=AppConfig(hover_expand=True))
    app.over, app.root = {"orb"}, Mock()
    app.draw = Mock()
    app.popup = app.hover_timer = app.anchor = None
    app.pinned = app.expanded = app.hidden = app.in_settings = False
    app.hover()
    app.root.after.assert_called_once_with(360, app.auto_expand)
    app.auto_expand()
    assert app.expanded
    app.over.clear()
    app.hover()
    app.root.after.assert_called_with(260, app.auto_collapse)
    app.pinned = True
    app.auto_collapse()
    assert app.expanded
    app.pinned = False
    app.auto_collapse()
    assert not app.expanded
