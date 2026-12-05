"""Phase 5: the original Clash Royale as a READ-ONLY game target.

These tests use fake window lists and synthetic pixel arrays to check the plumbing
(window selection, capture, frozen/black detection, recommendation-only mode). They are
NOT evidence about the real game: real-game detection is verified on the user's PC
(docs/phase5_testing_results.md).
"""
from __future__ import annotations

import ast
import threading
import time
from pathlib import Path

import numpy as np
import pytest

from royalevoice.config import Settings
from royalevoice.execution import SIMULATOR_WINDOW_TITLE
from royalevoice.execution.config import ExecutionConfig
from royalevoice.execution.simulator_adapter import SimulatorAdapter, WindowSafetyError
from royalevoice.execution.windows import FakeBackend, WindowInfo
from royalevoice.hud.controller import AppController, HudPreferences
from royalevoice.hud.history import REJECTED
from royalevoice.targets import ORIGINAL, SIMULATOR, get_target, observe_state
from royalevoice.targets.original import (EXECUTION_BLOCKED_REASON, FrozenDetector, OriginalGameFinder,
                                          OriginalGameSource, covered_points)
from royalevoice.targets.windows_enum import WindowRecord
from royalevoice.vision.geometry import Rect
from royalevoice.vision.screen_capture import CaptureError, Frame

ROOT = Path(__file__).resolve().parents[1]


def win(title, handle="10", exe="crosvm.exe", pid=500, client=Rect(200, 100, 600, 1000), minimised=False, fg=True):
    return WindowRecord(handle, title, exe, pid, "cls", client, client, minimised, True, fg)


# ------------------------------------------------------------------ window selection
def test_selects_exact_clash_royale_window_and_names_the_host():
    wins = [win("RoyaleVoice Training Simulator", "1", "python.exe"), win("RoyaleVoice AI", "2", "python.exe"),
            win("Clash Royale Wiki - Google Chrome", "3", "chrome.exe"), win("Clash Royale", "4", "crosvm.exe")]
    sel = OriginalGameFinder(lister=lambda: wins).select()
    assert sel.ok and sel.window.handle == "4"
    assert sel.host["name"] == "google_play_games" and sel.host["verified"] is False


def test_never_selects_the_simulator_or_our_own_window():
    wins = [win(SIMULATOR_WINDOW_TITLE, "1"), win("RoyaleVoice AI", "2")]
    assert OriginalGameFinder(lister=lambda: wins).select().status == "not_running"
    # our own process, even if a window of ours were titled "Clash Royale"
    sel = OriginalGameFinder(lister=lambda: [win("Clash Royale", "9", pid=42)], own_pid=42).select()
    assert sel.status == "not_running"


@pytest.mark.parametrize("wins,status", [
    ([], "not_running"),
    ([win("Clash Royale", "1"), win("Clash Royale", "2", "hd-player.exe")], "ambiguous"),
    ([win("Clash Royale", minimised=True)], "minimised"),
    ([win("Clash Royale", client=Rect(0, 0, 200, 150))], "too_small"),
])
def test_unusable_windows_are_reported_with_a_reason(wins, status):
    sel = OriginalGameFinder(lister=lambda: wins).select()
    assert sel.status == status and not sel.ok and sel.message


def test_google_play_games_title_with_profile_suffix():
    # seen on the user's Windows 11 PC (Stage A, 2026-12-04): crosvm.exe "Clash Royale - SilkenVariant11"
    wins = [win("Clash Royale AI Controller - Google Chrome", "1", "chrome.exe"),
            win("ClashRoyaleVoice - Claude Code - Google Chrome", "2", "chrome.exe"),
            win("Clash Royale - SilkenVariant11", "265142", "crosvm.exe")]
    sel = OriginalGameFinder(lister=lambda: wins).select()
    assert sel.ok and sel.window.handle == "265142" and sel.host["name"] == "google_play_games"


@pytest.mark.parametrize("title,exe", [
    ("Clash Royale - Google Chrome", "chrome.exe"),       # a browser tab, even with the same shape
    ("Clash Royale - something", "something.exe"),        # unknown host: exact title only
    ("Clash Royale - ", "crosvm.exe"),                    # empty suffix
    ("Clash Royale Wiki - x", "crosvm.exe"),
])
def test_suffixed_titles_only_from_known_hosts(title, exe):
    assert OriginalGameFinder(lister=lambda: [win(title, exe=exe)]).select().status == "not_running"


def test_minimised_google_play_games_window_is_reported():
    sel = OriginalGameFinder(lister=lambda: [win("Clash Royale - SilkenVariant11", minimised=True)]).select()
    assert sel.status == "minimised"


def test_unknown_host_still_matches_by_exact_title():
    sel = OriginalGameFinder(lister=lambda: [win("Clash Royale", exe="something.exe")]).select()
    assert sel.ok and sel.host["name"] == "any"


def test_covered_points():
    r = Rect(0, 0, 100, 100)
    assert covered_points(r, "7", lambda x, y: "7") == []
    hits = covered_points(r, "7", lambda x, y: "99" if x < 50 and y < 50 else "7")
    assert hits == [(20, 20)]


# ------------------------------------------------------------------ capture
def test_frozen_detector():
    d = FrozenDetector(after_s=2.0)
    a = np.zeros((80, 80, 3), np.uint8)
    assert not d.check(a, 0.0) and not d.check(a, 1.0) and d.check(a, 2.1)
    b = a.copy()
    b[::8, ::8] = 255
    assert not d.check(b, 2.2)  # a change resets it


def make_source(wins, frames=None, clock=None):
    frames = frames if frames is not None else (np.random.default_rng(i).integers(30, 220, (1000, 600, 3), np.uint8)
                                                for i in range(10_000))
    grabbed = []

    def grabber(r):
        grabbed.append(r)
        return next(frames)

    src = OriginalGameSource(OriginalGameFinder(lister=lambda: wins), grabber=grabber,
                             top_window_at=lambda x, y: "10", clock=clock or time.time)
    return src, grabbed


def test_source_captures_only_the_game_client_area():
    src, grabbed = make_source([win("Clash Royale", "10", client=Rect(200, 100, 600, 1000))])
    f = src.grab()
    assert grabbed == [Rect(200, 100, 600, 1000)] and f.origin == (200, 100) and f.size == (600, 1000)
    assert f.meta["target"] == "original" and f.meta["covered_points"] == [] and not f.meta["frozen"]


def test_source_never_falls_back_to_the_monitor():
    src, grabbed = make_source([win("RoyaleVoice AI", "2")])
    with pytest.raises(CaptureError, match="not_running"):
        src.grab()
    assert grabbed == []  # nothing captured, in particular not RoyaleVoice's own dashboard


def test_source_flags_frozen_and_black_frames():
    t = [0.0]
    still = np.full((1000, 600, 3), 90, np.uint8)
    src, _ = make_source([win("Clash Royale", "10")], frames=iter([still] * 10), clock=lambda: t[0])
    assert not src.grab().meta["frozen"]
    t[0] = 4.0
    f = src.grab()
    assert f.meta["frozen"]
    st = observe_state(f, now=4.0)
    assert st.connection == "stale"
    black, _ = make_source([win("Clash Royale", "10")], frames=iter([np.zeros((1000, 600, 3), np.uint8)]))
    fb = black.grab()
    assert fb.meta["black"] and observe_state(fb).connection == "no_gameplay"


def test_original_game_state_with_vision_off_recognises_nothing():
    img = np.random.default_rng(1).integers(0, 255, (1000, 600, 3), np.uint8)
    f = Frame(img, time.time(), 1, "window", (200, 100), 2.0, {"target": "original", "foreground": False,
                                                              "covered_points": [(260, 300)]})
    st = observe_state(f, vision=False)
    assert st.target == ORIGINAL and st.screen_status == "not_calibrated" and st.connection == "connected"
    assert st.hand == [] and st.elixir is None and st.positions == {} and st.arena is None
    assert any("Unknown" in i for i in st.issues)
    # with vision on, a picture that isn't a battle is "no_game": still nothing recognised
    st2 = observe_state(f)
    assert st2.screen_status == "no_game" and st2.hand == [] and st2.elixir is None and st2.positions == {}
    assert any("covers part of the game" in i for i in st.issues)
    assert any("not in the foreground" in i for i in st.issues)


# ------------------------------------------------------------------ recommendation-only target
@pytest.fixture
def original_app(tmp_path):
    game = win("Clash Royale", "10", client=Rect(200, 100, 600, 1000))
    src, _ = make_source([game])
    # an input backend that WOULD reach a "Clash Royale" window if anything tried
    backend = FakeBackend([WindowInfo("10", "Clash Royale", Rect(200, 100, 600, 1000))])
    c = AppController(Settings(user_dir=str(tmp_path)), ExecutionConfig(log_path=str(tmp_path / "x.jsonl")),
                      HudPreferences(game_target=ORIGINAL, execution_on_launch=True, capture_fps=15),
                      source_factory=lambda: src, adapter=SimulatorAdapter(backend), user_dir=tmp_path)
    c.start()
    yield c, backend
    rep = c.shutdown()
    assert rep["threads_left"] == []


def wait(pred, t=5.0):
    end = time.time() + t
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def test_original_target_is_recommendation_only(original_app):
    c, backend = original_app
    assert c.target.key == ORIGINAL and not c.target.execution_allowed
    assert c.mode == "recommend" and c.runtime.executor is None  # even with execution_on_launch=True
    assert c.set_execution(True) == "recommend" and c.runtime.executor is None
    assert wait(lambda: c.snapshot().frame_index > 2)
    assert c.snapshot().target == ORIGINAL and c.target_status()["window"]["status"] == "ok"
    assert c.submit_text("Knight left bridge")
    assert wait(lambda: c.history.latest() is not None and c.history.latest().commands[0].status == REJECTED)
    cmd = c.history.latest().commands[0]
    # the fake window shows no battle: rejected (no battle on screen), and never executed
    assert cmd.validation in ("not_in_gameplay", "simulator_disconnected") and cmd.result == "recommendation only"
    assert backend.presses == []
    assert c.target_status()["execution_note"] == EXECUTION_BLOCKED_REASON


def test_adapter_refuses_the_original_game_window():
    backend = FakeBackend([WindowInfo("10", "Clash Royale", Rect(0, 0, 600, 1000))])
    with pytest.raises(WindowSafetyError):
        SimulatorAdapter(backend).identify()
    assert backend.presses == []
    backend = FakeBackend([WindowInfo("11", "Clash Royale - SilkenVariant11", Rect(0, 0, 600, 1000))])
    with pytest.raises(WindowSafetyError):
        SimulatorAdapter(backend).identify()
    assert backend.presses == []


def test_switching_targets_rebuilds_services_and_turns_execution_off(tmp_path):
    from virtual_sim import VirtualSimulator

    sim = VirtualSimulator()
    sim.game.elixir.value = 10
    game_src, _ = make_source([win("Clash Royale", "10")])
    sources = {SIMULATOR: lambda: sim, ORIGINAL: lambda: game_src}
    c = AppController(Settings(user_dir=str(tmp_path)), ExecutionConfig(log_path=str(tmp_path / "x.jsonl")),
                      HudPreferences(execution_on_launch=True, capture_fps=20),
                      source_factory=lambda: sources[c.prefs.game_target](),
                      adapter=SimulatorAdapter(sim.backend, input_delay_s=0.05), user_dir=tmp_path)
    try:
        c.start()
        assert c.mode == "execute"
        assert c.switch_target(ORIGINAL) == ORIGINAL
        assert c.mode == "recommend" and c.runtime.executor is None and c.target.key == ORIGINAL
        assert wait(lambda: c.snapshot().target == ORIGINAL)
        assert c.switch_target(SIMULATOR) == SIMULATOR
        assert c.mode == "recommend"  # execution is never carried over; the user switches it on again
        assert wait(lambda: c.snapshot().target == SIMULATOR and len(c.snapshot().hand) == 4)
        assert c.set_execution(True) == "execute"
        alive = [t.name for t in threading.enumerate() if t.name in ("rv-executor",) and t.is_alive()]
        assert alive == ["rv-executor"]
    finally:
        assert c.shutdown()["threads_left"] == []


def test_targets_package_has_no_input_path():
    banned = ("execution", "pyautogui", "pynput", "adb", "ppadb", "win32api", "Xlib", "SendInput", "mouse_event",
              "SetCursorPos", "keybd_event", "PostMessage", "SendMessage")
    for f in (ROOT / "royalevoice" / "targets").glob("*.py"):
        src = f.read_text()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert not any(b in m.split(".") for m in mods for b in banned), f"{f}: {mods}"
        for b in banned[6:]:
            assert b not in src, f"{f} mentions {b}"
    assert get_target(ORIGINAL).execution_allowed is False and get_target(SIMULATOR).execution_allowed is True
