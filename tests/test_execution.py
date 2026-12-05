"""Phase 3: simulator execution, safety, controls, confirmation, logging.

Real parts: Phase 1 parser/validator/VoiceEngine, the simulator's game logic, renderer
and mouse handler, the Phase 2 vision pipeline (pixels only), Phase 3 code.
Fakes: the desktop/mouse (FakeBackend, see tests/virtual_sim.py) and, for the voice test,
the speech recogniser (scripted text instead of Whisper). The live test with real mouse
input into the real simulator window is tests/test_live_execution.py.
"""

from __future__ import annotations

import ast
import json
import time
from pathlib import Path

import numpy as np
import pytest

from royalevoice.app import build_pipeline
from royalevoice.config import Settings
from royalevoice.execution import SIMULATOR_WINDOW_TITLE
from royalevoice.execution.config import ExecutionConfig
from royalevoice.execution.exec_log import ExecutionLogger
from royalevoice.execution.runtime import Runtime
from royalevoice.execution.simulator_adapter import SimulatorAdapter
from royalevoice.execution.windows import FakeBackend, Win32Backend, WindowInfo, XdotoolBackend
from royalevoice.game.game_state import GameStateStore
from royalevoice.vision.geometry import Rect
from royalevoice.vision.pipeline import VisionPipeline, VisionService
from royalevoice.vision.screen_capture import ScreenCapture
from virtual_sim import VirtualSimulator

ROOT = Path(__file__).resolve().parents[1]
SIM = WindowInfo("sim", SIMULATOR_WINDOW_TITLE, Rect(100, 40, 540, 960))


# ======================================================================= window safety
def test_identifies_exact_simulator_window():
    a = SimulatorAdapter(FakeBackend([SIM]))
    assert a.identify() == SIM
    assert a.check()["ok"] is True


@pytest.mark.parametrize("title", ["Clash Royale", "RoyaleVoice Training Simulator - copy",
                                   "royalevoice training simulator", " RoyaleVoice Training Simulator", "Notepad"])
def test_refuses_windows_with_any_other_title(title):
    other = WindowInfo("w", title, Rect(100, 40, 540, 960))
    b = FakeBackend([other])
    res = SimulatorAdapter(b).play((370, 700), (300, 400))
    assert res.status == "refused" and res.code == "window_not_found"
    assert b.presses == [] and b.moves == []


def _refused(backend, slot=(370, 700), target=(300, 400)):
    res = SimulatorAdapter(backend, input_delay_s=0).play(slot, target)
    assert res.status == "refused", res
    return res


def test_refuses_two_simulator_windows():
    b = FakeBackend([SIM, WindowInfo("sim2", SIMULATOR_WINDOW_TITLE, Rect(700, 40, 540, 960))])
    assert _refused(b).code == "multiple_windows" and b.presses == []


def test_refuses_point_outside_window():
    b = FakeBackend([SIM])
    assert _refused(b, target=(50, 400)).code == "point_outside_window" and b.presses == []


def test_refuses_when_another_window_covers_the_point():
    cover = WindowInfo("popup", "Some dialog", Rect(250, 300, 200, 200))
    b = FakeBackend([cover, SIM], focus="sim")
    assert _refused(b, target=(300, 400)).code == "window_covered"
    assert all(p[0] != "popup" for p in b.presses)


def test_app_lying_over_the_simulator_is_handled_by_bringing_the_simulator_forward():
    # User's PC: the command was typed in the app, so the app was in front of part of the
    # simulator. The simulator is activated (raised) before the covered-point check.
    class Raising(FakeBackend):
        def activate(self, handle):
            w = next(w for w in self.windows if w.handle == handle)
            self.windows.remove(w)
            self.windows.insert(0, w)
            return super().activate(handle)

    app = WindowInfo("app", "RoyaleVoice AI", Rect(0, 0, 1920, 1000))
    b = Raising([app, SIM], focus="app")
    res = SimulatorAdapter(b, input_delay_s=0).play((370, 700), (300, 400))
    assert res.status == "executed", res
    assert [p[0] for p in b.presses] == ["sim", "sim"]


def test_refuses_when_simulator_cannot_be_made_foreground():
    other = WindowInfo("ed", "Editor", Rect(1000, 0, 200, 200))
    b = FakeBackend([SIM, other], focus="ed", activation_works=False)
    assert _refused(b).code == "window_not_foreground" and b.presses == []


def test_activates_simulator_then_clicks():
    other = WindowInfo("ed", "Editor", Rect(1000, 0, 200, 200))
    b = FakeBackend([SIM, other], focus="ed")
    res = SimulatorAdapter(b, input_delay_s=0).play((370, 700), (300, 400))
    assert res.executed and [p[0] for p in b.presses] == ["sim", "sim"]


def test_refuses_on_dpi_cursor_mismatch():
    b = FakeBackend([SIM], cursor_offset=(37, 21))  # e.g. 125% scaling not handled
    assert _refused(b).code == "cursor_mismatch" and b.presses == []


def test_adapter_and_config_only_accept_the_simulator_title():
    with pytest.raises(ValueError):
        SimulatorAdapter(FakeBackend([SIM]), title="Clash Royale")
    cfg = ExecutionConfig(window_title="Clash Royale")
    assert cfg.window_title == SIMULATOR_WINDOW_TITLE and cfg.warnings


def test_config_defaults_off_and_never_loosens_thresholds(tmp_path):
    assert ExecutionConfig().enabled is False
    p = tmp_path / "execution.json"
    p.write_text(json.dumps({"enabled": True, "max_state_age_s": 5, "min_card_confidence": 0.01,
                             "confirm_timeout_s": 1.0, "bogus": 1}))
    cfg = ExecutionConfig.load(p)
    assert cfg.enabled and cfg.confirm_timeout_s == 1.0
    assert cfg.max_state_age_s == 1.0 and cfg.min_card_confidence == 0.35
    assert len(cfg.warnings) == 3
    t = ExecutionConfig(min_card_confidence=0.6).thresholds()
    assert t.min_card_confidence == 0.6 and t.max_state_age_s == 1.0


def test_executor_refuses_to_exist_when_execution_disabled():
    from royalevoice.execution.executor import ActionExecutor

    with pytest.raises(PermissionError):
        ActionExecutor(SimulatorAdapter(FakeBackend([SIM])), GameStateStore(), ExecutionConfig(), ExecutionLogger())


class FakeUser32:
    """Stands in for ctypes.windll.user32 so the Win32 code paths run on any OS."""

    def __init__(self, windows, fg, scale=1.0):
        self.w = windows  # hwnd -> (title, (x, y, w, h), visible)
        self.fg = fg
        self.scale = scale
        self.cursor = (0, 0)
        self.events = []

    def EnumWindows(self, cb, lp):
        for h in self.w:
            cb(h, lp)
        return 1

    def IsWindowVisible(self, h):
        return self.w[h][2]

    def IsIconic(self, h):
        return False

    def GetWindowTextLengthW(self, h):
        return len(self.w[h][0])

    def GetWindowTextW(self, h, buf, n):
        buf.value = self.w[h][0][: n - 1]
        return len(buf.value)

    def GetClientRect(self, h, ref):
        r = ref._obj
        r.left, r.top, r.right, r.bottom = 0, 0, self.w[h][1][2], self.w[h][1][3]
        return 1

    def ClientToScreen(self, h, ref):
        # like Windows for a DPI-unaware window seen by a DPI-aware caller: client points are
        # scaled by the window's stretch factor, then offset (GetClientRect is NOT scaled)
        k = getattr(self, "stretch", {}).get(h, 1.0)
        ref._obj.x = self.w[h][1][0] + round(ref._obj.x * k)
        ref._obj.y = self.w[h][1][1] + round(ref._obj.y * k)
        return 1

    def SetCursorPos(self, x, y):
        self.cursor = (int(x * self.scale), int(y * self.scale))
        return 1

    def GetCursorPos(self, ref):
        ref._obj.x, ref._obj.y = self.cursor
        return 1

    def WindowFromPoint(self, pt):
        for h, (_, (x, y, w, hh), vis) in self.w.items():
            if vis and x <= pt.x < x + w and y <= pt.y < y + hh:
                return h
        return 0

    def GetAncestor(self, h, flag):
        return h

    def GetForegroundWindow(self):
        return self.fg

    def SetForegroundWindow(self, h):
        self.fg = h
        return 1

    def mouse_event(self, flags, *a):
        self.events.append((flags, self.cursor))


def test_win32_backend_logic_with_fake_user32():
    u = FakeUser32({11: ("Clash Royale", (0, 0, 400, 800), True),
                    22: (SIMULATOR_WINDOW_TITLE, (500, 30, 540, 960), True),
                    33: (SIMULATOR_WINDOW_TITLE, (0, 0, 10, 10), False)}, fg=11)
    b = Win32Backend(user32=u)
    wins = b.list_windows(SIMULATOR_WINDOW_TITLE)
    assert [w.handle for w in wins] == [22] and wins[0].rect == Rect(500, 30, 540, 960)
    res = SimulatorAdapter(b, input_delay_s=0).play((700, 800), (650, 400))
    assert res.executed, res
    assert u.fg == 22  # brought forward before input
    assert [f for f, _ in u.events] == [0x2, 0x4, 0x2, 0x4] and {c for _, c in u.events} == {(700, 800), (650, 400)}


def test_win32_dpi_mismatch_is_refused():
    u = FakeUser32({22: (SIMULATOR_WINDOW_TITLE, (500, 30, 540, 960), True)}, fg=22, scale=1.25)
    res = SimulatorAdapter(Win32Backend(user32=u), input_delay_s=0).play((700, 800), (650, 400))
    assert res.code == "cursor_mismatch" and u.events == []


def test_win32_client_rect_of_dpi_unaware_window_is_in_screen_pixels():
    # 125% scaling: pygame's window reports a 441x784 client area, but Windows stretches it
    # to 551x980 on screen. The rect must cover the whole stretched window, not the top 80%.
    u = FakeUser32({22: (SIMULATOR_WINDOW_TITLE, (1300, 40, 441, 784), True)}, fg=22)
    u.stretch = {22: 1.25}
    wins = Win32Backend(user32=u).list_windows(SIMULATOR_WINDOW_TITLE)
    assert wins[0].rect == Rect(1300, 40, 551, 980)


def test_xdotool_backend_matches_titles_exactly():
    names = {"1": "Clash Royale", "2": SIMULATOR_WINDOW_TITLE, "3": SIMULATOR_WINDOW_TITLE + " (2)"}

    def run(args):
        if args[0] == "search":
            return "1\n2\n3\n"
        if args[0] == "getwindowname":
            return names[args[1]] + "\n"
        if args[0] == "getwindowgeometry":
            return "WINDOW=2\nX=370\nY=32\nWIDTH=540\nHEIGHT=960\n"
        return ""

    wins = XdotoolBackend(run=run).list_windows(SIMULATOR_WINDOW_TITLE)
    assert [(w.handle, w.rect) for w in wins] == [("2", Rect(370, 32, 540, 960))]


def test_xdotool_move_to_the_current_position_does_not_wait_for_motion():
    """`mousemove --sync` to where the pointer already is never returns (found in the live HUD
    audit: the right-click that clears a selection after STOP timed out)."""
    calls = []

    def run(args):
        calls.append(args)
        return "X=1730\nY=834\nWINDOW=5\n" if args[0] == "getmouselocation" else ""

    b = XdotoolBackend(run=run)
    b.move(1730, 834)
    assert not any(a[0] == "mousemove" for a in calls)
    b.move(1622, 454)
    assert calls[-1] == ["mousemove", "--sync", "1622", "454"]


# ======================================================================= executor rig
class Rig:
    def __init__(self, tmp_path, elixir=10.0, **kw):
        self.sim = VirtualSimulator()
        self.sim.game.elixir.value = elixir
        self.store = GameStateStore()
        self.service = VisionService(ScreenCapture(self.sim, fps=25), VisionPipeline(), self.store)
        self.log_path = tmp_path / "execution.jsonl"
        cfg = ExecutionConfig(enabled=True, log_path=str(self.log_path), **kw)
        self.pipe = build_pipeline(Settings(user_dir=str(tmp_path)))
        self.adapter = SimulatorAdapter(self.sim.backend, input_delay_s=cfg.input_delay_s)
        self.rt = Runtime(self.pipe, self.store, self.service, cfg, self.adapter)
        self.ex = self.rt.executor
        assert self.rt.start()
        self.wait_hand()

    def wait_hand(self, timeout=3.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = self.store.snapshot()
            if st.connected and len(st.hand) == 4 and all(st.hand_names) and st.rotation.get("cards_seen"):
                return st
            time.sleep(0.03)
        raise AssertionError("vision never saw the hand")

    def say(self, text, wait=True, timeout=15):
        self.rt.handle_text(text)
        if wait:
            assert self.rt.wait_idle(timeout)

    def events(self, kind=None):
        recs = [json.loads(line) for line in self.log_path.read_text().splitlines()]
        return [r for r in recs if kind is None or r["event"] == kind]

    def played(self):
        return [d.card for d in self.sim.game.deployments]


@pytest.fixture
def rig(tmp_path):
    rigs = []

    def make(**kw):
        r = Rig(tmp_path, **kw)
        rigs.append(r)
        return r

    yield make
    for r in rigs:
        r.rt.stop()


def test_valid_command_is_played_and_confirmed_by_vision(rig):
    r = rig()
    assert r.sim.truth()["hand"] == ["The Log", "Knight", "Fireball", "Musketeer"]
    r.say("Fireball the left bridge")
    a = r.events("action")
    assert [(x["card"], x["result"], x["confirmation"]) for x in a] == [("Fireball", "executed", "confirmed")]
    assert a[0]["slot"] == 2 and a[0]["confirmation_detail"]["evidence"]["change"]["slot"] == 2
    d = r.sim.game.deployments[0]
    assert d.card == "Fireball" and abs(d.x - 120) < 15 and 334 < d.y < 380  # just past the river at the left bridge
    assert r.sim.truth()["hand"][2] != "Fireball"


@pytest.mark.parametrize("text,status", [
    ("Valkyrie in the middle", "card_unavailable"),
    ("Knight on the enemy king tower", "not_executable"),  # Phase 1 already refuses a troop on the enemy side
])
def test_rejections_send_no_input(rig, text, status):
    r = rig()
    r.say(text)
    rej = r.events("rejected")
    assert rej and rej[0]["validation"] == status
    assert r.sim.backend.presses == [] and r.played() == []


def test_insufficient_elixir_sends_no_input(rig):
    r = rig(elixir=1.0)
    r.say("Fireball the right bridge")
    assert r.events("rejected")[0]["validation"] == "insufficient_elixir"
    assert r.sim.backend.presses == [] and r.played() == []


def test_unknown_position_when_arena_not_mapped(rig):
    r = rig()
    r.ex.pause()  # hold it, then break the mapping before it runs
    r.say("Knight left bridge", wait=False)
    orig = r.service.pipeline.mapper.map

    def no_positions(layout, origin):  # vision can no longer map arena positions
        m = orig(layout, origin)
        m.positions = {}
        return m

    r.service.pipeline.mapper.map = no_positions
    time.sleep(0.3)
    r.ex.resume()
    assert r.rt.wait_idle(10)
    acts = r.events("action")
    assert acts and acts[-1]["result"] == "rejected" and acts[-1]["validation"] == "unknown_position"
    assert r.sim.backend.presses == []


def test_stale_state_is_rejected(rig):
    r = rig()
    r.service.stop()  # no more frames
    time.sleep(1.2)
    r.say("Knight left bridge")
    ev = r.events("rejected") + r.events("action")
    assert ev and ev[0]["validation"] in ("stale_state", "simulator_disconnected")
    assert r.sim.backend.presses == []


def test_disconnected_simulator_is_rejected(rig):
    r = rig()
    r.service.stop()
    r.store.mark("disconnected", "capture failed")
    r.say("Knight left bridge")
    assert r.events("rejected")[0]["validation"] == "simulator_disconnected"
    assert r.sim.backend.presses == []


def test_sequence_in_dispatch_order_with_fresh_slots(rig):
    r = rig()
    r.say("Knight left bridge and Fireball right bridge then The Log center")
    acts = r.events("action")
    assert [(a["card"], a["result"], a["confirmation"]) for a in acts] == [
        ("Knight", "executed", "confirmed"), ("Fireball", "executed", "confirmed"), ("The Log", "executed", "confirmed")]
    assert r.played() == ["Knight", "Fireball", "The Log"]
    # each action was validated on a frame captured after the previous one was confirmed
    assert acts[0]["state_frame"] < acts[1]["state_frame"] < acts[2]["state_frame"]
    assert acts[1]["hand"][1] != "Knight"  # Knight's slot already showed its replacement


def test_projected_elixir_blocks_later_command(rig):
    r = rig(elixir=5.2)
    r.say("Knight left bridge and Fireball right bridge")  # 3 + 4 > 5.2
    plan = [e for e in r.events() if e["event"] in ("planned", "rejected")]
    assert ("Fireball", "insufficient_elixir", True) in [(e["card"], e["validation"], e["projected"]) for e in plan]
    assert r.played() == ["Knight"]


def test_next_card_projected_into_hand(rig):
    r = rig()
    r.say("Knight left bridge then Valkyrie center")  # Valkyrie is the NEXT card
    assert r.played() == ["Knight", "Valkyrie"]


def test_stop_during_execution_aborts_and_discards(rig):
    r = rig(input_delay_s=0.6)
    r.say("Knight left bridge and Fireball right bridge", wait=False)
    deadline = time.time() + 5
    while not r.sim.backend.presses and time.time() < deadline:
        time.sleep(0.01)
    r.rt.handle_text("stop")  # between "select card" and "place card"
    assert r.rt.wait_idle(5)
    assert r.played() == []
    assert r.sim.truth()["selected"] is None  # the selection was cleared
    ctrl = r.events("control")[0]
    assert ctrl["control"] == "stop" and ctrl["discarded"] == ["b1.1"]
    assert r.events("action")[-1]["result"] == "aborted"
    assert r.ex.paused and r.ex.pending == []


def test_cancel_one_card_and_cancel_all(rig):
    r = rig()
    r.ex.pause()
    r.say("Knight left bridge and Fireball right bridge", wait=False)
    r.rt.handle_text("cancel the fireball")
    assert [a.card for a in r.ex.pending] == ["Knight"]
    r.ex.resume()
    assert r.rt.wait_idle(10)
    assert r.played() == ["Knight"]
    r.ex.pause()
    r.say("Fireball left bridge", wait=False)
    r.rt.handle_text("cancel")
    assert r.ex.pending == []


def test_pause_holds_and_resume_revalidates(rig):
    r = rig()
    r.rt.handle_text("pause")
    r.say("Knight left bridge", wait=False)
    time.sleep(0.6)
    assert r.sim.backend.presses == [] and [a.card for a in r.ex.pending] == ["Knight"]
    t_resume = time.time()
    r.rt.handle_text("resume")
    assert r.rt.wait_idle(10)
    act = r.events("action")[-1]
    assert act["result"] == "executed" and act["confirmation"] == "confirmed"
    assert r.store.snapshot().frame_timestamp > t_resume


def test_pause_between_clicks_undoes_selection_and_requeues(rig):
    r = rig(input_delay_s=0.6)
    r.say("Knight left bridge", wait=False)
    deadline = time.time() + 5
    while not r.sim.backend.presses and time.time() < deadline:
        time.sleep(0.01)
    r.rt.handle_text("pause")
    time.sleep(0.8)
    assert r.played() == [] and r.sim.truth()["selected"] is None
    assert [a.card for a in r.ex.pending] == ["Knight"]
    r.rt.handle_text("resume")
    assert r.rt.wait_idle(10)
    assert r.played() == ["Knight"]


def test_duplicate_phrase_and_action_are_not_executed_twice(rig):
    r = rig()
    cmds = __import__("royalevoice.integration.phase1_adapter", fromlist=["x"]).commands_from_phase1(
        r.pipe.interpret("Knight left bridge"))
    assert r.ex.submit(cmds, "Knight left bridge", key="utt:1.000:knight") is not None
    assert r.ex.submit(cmds, "Knight left bridge", key="utt:1.000:knight") is None
    assert r.rt.wait_idle(10)
    done = next(a for a in r.events("action") if a["result"] == "executed")
    from royalevoice.execution.executor import PlannedAction

    with r.ex._cond:  # force the same action id through the queue again
        r.ex._queue.append(PlannedAction(done["action_id"], "b1", 0, "Knight", "left_bridge", "again", {}))
        r.ex._cond.notify_all()
    assert r.rt.wait_idle(10)
    assert r.played() == ["Knight"]
    assert r.events("action")[-1]["failure_reason"] == "duplicate_action"


def test_confirmation_timeout_is_reported_not_retried(rig):
    r = rig(confirm_timeout_s=0.8)
    r.sim.ignore_input = True  # clicks get lost
    r.say("Knight left bridge and Fireball right bridge")
    acts = r.events("action")
    assert acts[0]["result"] == "executed" and acts[0]["confirmation"] == "confirmation_timeout"
    assert len(r.sim.backend.presses) == 2  # select + place once, never repeated
    assert r.events("skipped")[0]["card"] == "Fireball"  # rest of the phrase dropped


def test_window_moved_after_frame_is_refused(rig):
    r = rig()
    r.ex.pause()
    r.say("Knight left bridge", wait=False)
    moved = WindowInfo("sim-1", SIMULATOR_WINDOW_TITLE, Rect(300, 40, 540, 960))
    r.sim.backend.windows = [moved]  # the window moved; frames still come from the old place
    r.ex.resume()
    assert r.rt.wait_idle(10)
    assert r.events("action")[-1]["failure_reason"] == "window_changed"
    assert r.sim.backend.presses == []


def test_voice_failure_stops_execution(rig):
    r = rig()
    r.ex.pause()
    r.say("Knight left bridge", wait=False)
    r.rt.on_voice_error(OSError("microphone unplugged"))
    assert r.ex.pending == [] and r.ex.paused
    r.say("Fireball right bridge", wait=False)
    time.sleep(0.5)
    assert r.sim.backend.presses == []
    assert r.events("voice_failure") and r.events("control")[-1]["control"] == "stop"


def test_correction_after_card_was_played_is_rejected(rig):
    r = rig()
    r.say("Knight left bridge")
    r.say("no, right bridge")
    rej = r.events("rejected")
    assert rej and rej[-1]["failure_reason"] == "correction_after_execution"
    assert r.played() == ["Knight"]


def test_execution_log_has_required_fields(rig):
    r = rig()
    r.say("Fireball left bridge")
    a = r.events("action")[0]
    for k in ("timestamp", "source_text", "card", "position", "slot", "elixir_available", "validation",
              "result", "confirmation", "failure_reason", "state_frame", "execution"):
        assert k in a, k
    assert a["source_text"] == "Fireball left bridge" and a["position"] == "left_bridge"
    assert r.events("phrase")[0]["commands"][0]["card"] == "Fireball"


def test_mode_a_runtime_never_clicks(tmp_path):
    sim = VirtualSimulator()
    store = GameStateStore()
    svc = VisionService(ScreenCapture(sim, fps=25), VisionPipeline(), store)
    rt = Runtime(build_pipeline(Settings(user_dir=str(tmp_path))), store, svc,
                 ExecutionConfig(log_path=str(tmp_path / "x.jsonl")))
    try:
        assert rt.mode == "recommend" and rt.executor is None
        rt.start()
        time.sleep(0.3)
        out = rt.handle_text("Knight left bridge")
        assert out["recommendations"][0]["execute"] is False
        assert sim.backend.presses == []
    finally:
        rt.stop()


def test_voice_engine_to_simulator(rig, parser, validator):
    """Phase 1 VoiceEngine (real VAD, parser, validator; scripted recogniser instead of Whisper)."""
    from royalevoice.voice.engine import VoiceEngine
    from royalevoice.voice.sources import FileSource
    from tests_helpers_voice import ScriptedRecognizer, noise, tone

    r = rig()
    audio = np.concatenate([noise(0.5), tone(0.9), noise(1.0)])
    eng = VoiceEngine(FileSource(audio=audio, realtime=False),
                      ScriptedRecognizer(["Knight left bridge then Fireball right bridge"]),
                      parser, validator, Settings())
    r.rt.attach_voice(eng)
    eng.start()
    assert eng.wait_until_idle(10)
    assert r.rt.wait_idle(15)
    eng.stop()
    assert r.played() == ["Knight", "Fireball"]
    assert [a["confirmation"] for a in r.events("action")] == ["confirmed", "confirmed"]
    assert r.events("phrase")[0]["source"] == "voice"
    assert r.events("voice_failure") == []


def test_recommendation_and_vision_code_never_import_execution():
    for pkg in ("integration", "vision", "game", "voice", "intelligence"):
        for f in (ROOT / "royalevoice" / pkg).glob("*.py"):
            tree = ast.parse(f.read_text())
            for node in ast.walk(tree):
                mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else []
                assert not any("execution" in m for m in mods), f"{f} imports {mods}"


def test_execution_runtime_never_reads_simulator_state():
    for f in (ROOT / "royalevoice" / "execution").glob("*.py"):
        src = f.read_text()
        assert "simulator.game" not in src and "ground_truth" not in src and "from ..simulator" not in src, f


def test_win32_activate_retries_when_windows_refuses_the_first_request():
    u = FakeUser32({22: (SIMULATOR_WINDOW_TITLE, (500, 30, 540, 960), True)}, fg=99)
    calls = {"n": 0}

    def refuse_once(h):  # Windows' foreground lock: the first request from the thread is refused
        calls["n"] += 1
        if calls["n"] > 1:
            u.fg = h
        return 1

    u.SetForegroundWindow = refuse_once
    u.BringWindowToTop = lambda h: 1
    u.GetWindowThreadProcessId = lambda h, p: 0
    assert Win32Backend(user32=u).activate(22) and u.fg == 22


def test_win32_activate_never_taps_alt_into_another_program():
    u = FakeUser32({22: (SIMULATOR_WINDOW_TITLE, (500, 30, 540, 960), True)}, fg=99)
    u.SetForegroundWindow = lambda h: 0  # always refused
    u.BringWindowToTop = lambda h: 1
    u.GetWindowThreadProcessId = lambda h, p: 0  # foreground belongs to another process
    keys = []
    u.keybd_event = lambda *a: keys.append(a)
    assert not Win32Backend(user32=u).activate(22)
    assert keys == []
