"""The app opens the simulator beside itself and on top, so screen capture always sees it."""
from __future__ import annotations

import subprocess

from royalevoice.config import Settings
from royalevoice.hud.app import side_by_side
from royalevoice.hud.controller import AppController


class R:  # stand-in for QRect (no Qt needed)
    def __init__(self, x, y, w, h):
        self._v = (x, y, w, h)

    def x(self): return self._v[0]
    def y(self): return self._v[1]
    def width(self): return self._v[2]
    def height(self): return self._v[3]


def test_side_by_side_layout_on_a_1080p_laptop():
    (sx, sy, sw, sh), (ax, ay, aw, ah) = side_by_side(R(0, 0, 1920, 1032))  # 1080p minus the taskbar
    assert sy + sh <= 1032 and sx + sw <= 1920  # fully on screen, above the taskbar
    assert abs(sw / sh - 540 / 960) < 0.01  # simulator keeps its shape
    assert ax + aw <= sx  # the app never overlaps the simulator
    assert side_by_side(None) == (None, None)


def test_open_simulator_passes_position_and_on_top(tmp_path, monkeypatch):
    seen = {}

    class P:
        def __init__(self, cmd, **kw):
            seen["cmd"] = cmd

        def poll(self):
            return None

    monkeypatch.setattr(subprocess, "Popen", P)
    c = AppController(Settings(user_dir=str(tmp_path)), user_dir=tmp_path)
    c.simulator_placement = (1372, 32, 540, 960)
    assert c.open_simulator()
    cmd = seen["cmd"]
    assert cmd[-9:] == ["--x", "1372", "--y", "32", "--width", "540", "--height", "960", "--on-top"]


def test_simulator_start_error_is_shown_once(tmp_path):
    import sys

    c = AppController(Settings(user_dir=str(tmp_path)), user_dir=tmp_path)
    real = subprocess.Popen

    def fake(cmd, **kw):  # a simulator that fails at start-up
        return real([sys.executable, "-c", "import sys; print('boom: no display'); sys.exit(3)"], **kw)

    subprocess.Popen = fake
    try:
        assert c.open_simulator()
    finally:
        subprocess.Popen = real
    c._sim_proc.wait(10)
    msg = c.simulator_exit_error()
    assert "boom: no display" in msg and "simulator.log" in msg
    assert c.simulator_exit_error() is None


def test_simulator_window_is_shrunk_to_fit_a_scaled_screen():
    from royalevoice.simulator.main import fit_to_area

    # 1080p at 125% scaling: the simulator sees a 1536x816 work area
    w, h, (x, y) = fit_to_area(540, 960, None, (0, 0, 1536, 816))
    assert y + h <= 816 and x + w <= 1536 and y >= 40  # all on screen, title bar too
    assert abs(w / h - 540 / 960) < 0.01
    assert fit_to_area(405, 720, (1100, 60), (0, 0, 1536, 816)) == (405, 720, (1100, 60))  # already fits
    assert fit_to_area(540, 960, None, None) == (540, 960, None)  # not Windows: unchanged
