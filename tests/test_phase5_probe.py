"""Phase 5 Stage A probe (scripts/phase5_probe.py), exercised on Linux with fake window lists.

These tests check the probe's own logic and output files. They are NOT a Windows result:
the Win32 window enumeration and the real game are only exercised on the user's PC.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from royalevoice.targets.windows_enum import WindowRecord
from royalevoice.vision.geometry import Rect

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "scripts" / "phase5_probe.py"


def load_probe():
    spec = importlib.util.spec_from_file_location("phase5_probe", PROBE)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def run(probe, monkeypatch, tmp_path, wins, *args):
    monkeypatch.setattr(probe, "list_windows", lambda: wins)
    monkeypatch.setattr(sys, "argv", ["phase5_probe.py", "--out", str(tmp_path / "out"), *args])
    code = probe.main()
    return code, json.loads((tmp_path / "out" / "probe.json").read_text(encoding="utf-8"))


def test_no_game_window_reports_the_reason_and_captures_nothing(monkeypatch, tmp_path):
    probe = load_probe()
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "frame_007.png").write_bytes(b"old")  # from an earlier run
    wins = [WindowRecord("1", "RoyaleVoice AI", "python.exe", 5, None, Rect(0, 0, 900, 700), Rect(0, 0, 900, 700)),
            WindowRecord("2", "BlueStacks App Player", "HD-Player.exe", 6, None, Rect(0, 0, 900, 700),
                         Rect(0, 0, 900, 700))]
    code, rep = run(probe, monkeypatch, tmp_path, wins)
    assert code == 1
    assert rep["app_selection"]["status"] == "not_running" and rep["chosen_window"] is None
    assert "no usable Clash Royale window" in rep["note"]
    assert [h["title"] for h in rep["hint_matches"]] == ["BlueStacks App Player"]  # RoyaleVoice excluded
    assert "BlueStacks (Android emulator)" in rep["hint_matches"][0]["why"]
    assert list((tmp_path / "out").glob("frame_*.png")) == []  # stale screenshots removed, none taken


def test_minimised_game_is_reported_not_captured(monkeypatch, tmp_path):
    probe = load_probe()
    w = WindowRecord("9", "Clash Royale", "crosvm.exe", 7, None, Rect(-32000, -32000, 160, 28),
                     Rect(-32000, -32000, 0, 0), minimised=True)
    code, rep = run(probe, monkeypatch, tmp_path, [w])
    assert code == 1 and rep["app_selection"]["status"] == "minimised"
    assert "capture" not in rep and not (tmp_path / "out" / "frame_000.png").exists()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for screen capture (run under xvfb-run)")
def test_captures_only_the_client_area_and_flags_a_black_picture(monkeypatch, tmp_path):
    probe = load_probe()
    client = Rect(40, 60, 320, 480)  # an empty Xvfb screen region: black
    w = WindowRecord("9", "Clash Royale", "crosvm.exe", 7, None, Rect(30, 30, 340, 520), client)
    code, rep = run(probe, monkeypatch, tmp_path, [w])
    assert code == 0 and rep["chosen_by"] == "app_finder" and rep["app_selection"]["status"] == "ok"
    assert rep["app_selection"]["host"]["name"] == "google_play_games"
    shot = rep["capture"]["screenshots"][0]
    assert shot["file"] == "frame_000.png" and shot["size"] == [320, 480]
    assert shot["looks_black"] is True
    assert isinstance(rep["capture"]["frames_identical_over_1s"], bool) and len(rep["capture"]["grab_ms"]) == 3
    assert rep["partly_off_screen"] is False
    assert (tmp_path / "out" / "frame_000.png").stat().st_size > 0


def test_probe_has_no_input_path():
    src = PROBE.read_text()
    tree = ast.parse(src)
    for node in ast.walk(tree):
        mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        for m in mods:
            assert not any(b in m.split(".") for b in ("execution", "pyautogui", "pynput", "adb", "win32api")), m
    for word in ("SendInput", "mouse_event", "SetCursorPos", "keybd_event", "PostMessage", "SendMessage", "xdotool click"):
        assert word not in src
