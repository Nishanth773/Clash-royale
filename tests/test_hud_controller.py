"""Phase 4: the HUD's AppController wired to the real Phase 1/2/3 modules.

No Qt here. Frames come from the real simulator game rendered off-screen and input goes
through FakeBackend into the simulator's own mouse handler (tests/virtual_sim.py), so the
voice -> parser -> validator -> GameState -> executor -> confirmation chain is the real one.
"""
from __future__ import annotations

import threading
import time

import numpy as np
import pytest

from royalevoice.config import Settings
from royalevoice.execution.config import ExecutionConfig
from royalevoice.execution.simulator_adapter import SimulatorAdapter
from royalevoice.hud.controller import AppController, HudPreferences
from royalevoice.hud.history import CANCELLED, COMPLETED, CONTROL, EXECUTING, PENDING, REJECTED
from tests_helpers_voice import ScriptedRecognizer, noise, tone
from virtual_sim import VirtualSimulator


class HudRig:
    def __init__(self, tmp_path, execute=True, elixir=10.0, voice_texts=None, audio=None,
                 recognizer_error=None, input_delay_s=0.05, **prefs):
        from royalevoice.voice.sources import FileSource

        self.sim = VirtualSimulator()
        self.sim.game.elixir.value = elixir
        self.voice_texts = voice_texts or []
        self.recognizer_calls = 0

        def rec_factory(settings, pipe):
            self.recognizer_calls += 1
            if recognizer_error:
                raise recognizer_error
            return ScriptedRecognizer(self.voice_texts)

        def audio_factory(settings):
            a = audio if audio is not None else np.concatenate([noise(0.4), tone(0.9), noise(1.0)])
            return FileSource(audio=a, realtime=False)

        prefs.setdefault("capture_fps", 20)
        self.c = AppController(Settings(user_dir=str(tmp_path)),
                               ExecutionConfig(log_path=str(tmp_path / "exec.jsonl"), input_delay_s=input_delay_s),
                               HudPreferences(execution_on_launch=execute, **prefs),
                               source_factory=lambda: self.sim,
                               adapter=SimulatorAdapter(self.sim.backend, input_delay_s=input_delay_s),
                               recognizer_factory=rec_factory, audio_source_factory=audio_factory,
                               user_dir=tmp_path)
        self.c.start()
        self.wait_hand()

    def wait_hand(self, timeout=4.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            st = self.c.snapshot()
            if st.connected and len(st.hand) == 4 and all(st.hand_names) and st.rotation.get("cards_seen"):
                return st
            time.sleep(0.03)
        raise AssertionError("vision never saw the hand")

    def say(self, text, wait=True):
        """Typed command through the controller (same code path as the text box)."""
        n = len(self.c.history.snapshot())
        assert self.c.submit_text(text)
        until(lambda: len(self.c.history.snapshot()) > n, 5)
        if wait:  # the typed command runs on a worker thread: let it finish submitting first
            assert until(lambda: not any(t.name == "rv-hud-text" and t.is_alive() for t in threading.enumerate()), 10)
            assert self.c.runtime.wait_idle(15) if self.c.runtime.executor else True
        return self.c.history.latest()

    def played(self):
        return [d.card for d in self.sim.game.deployments]


def until(pred, timeout=5.0, step=0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if pred():
            return True
        time.sleep(step)
    return False


@pytest.fixture
def hud(tmp_path):
    rigs = []

    def make(**kw):
        r = HudRig(tmp_path, **kw)
        rigs.append(r)
        return r

    yield make
    for r in rigs:
        rep = r.c.shutdown()
        assert rep["threads_left"] == [], (rep, thread_stacks(rep["threads_left"]))


def thread_stacks(names):
    """Where leftover threads are stuck (diagnostics for a failed shutdown)."""
    import sys
    import traceback

    frames = sys._current_frames()
    return {t.name: "".join(traceback.format_stack(frames[t.ident])[-6:])
            for t in threading.enumerate() if t.name in names and t.ident in frames}


# ----------------------------------------------------------------- integration / single instances
def test_single_shared_store_pipeline_and_executor(hud):
    r = hud()
    c = r.c
    assert c.runtime.store is c.store and c.vision.store is c.store
    assert c.vision.pipeline is c.pipeline and c.latest_frame() is not None
    ex = c.runtime.executor
    assert ex is not None and c.mode == "execute"
    # switching modes tears down / rebuilds the one executor; never two
    assert c.set_execution(False) == "recommend" and c.runtime.executor is None
    assert c.set_execution(True) == "execute"
    assert c.set_execution(True) == "execute"
    assert sum(t.name == "rv-executor" and t.is_alive() for t in threading.enumerate()) == 1
    assert sum(t.name.startswith("rv-vision") and t.is_alive() for t in threading.enumerate()) <= 1


def test_typed_command_completes_only_after_vision_confirms(hud):
    r = hud()
    p = r.say("Knight left bridge and Fireball right bridge")
    assert [(c.card, c.position, c.status) for c in p.commands] == [
        ("Knight", "left_bridge", COMPLETED), ("Fireball", "right_bridge", COMPLETED)]
    assert r.played() == ["Knight", "Fireball"]
    for c in p.commands:
        assert c.result == "executed" and c.detail == "confirmed by vision"
        names = [s for s, _ in c.steps]
        assert names[:4] == ["received", "interpreted", "gamestate_checked", "validated"]
        assert "execution_started" in names and names[-1] == COMPLETED


def test_unconfirmed_click_is_never_shown_completed(hud):
    r = hud()
    r.sim.ignore_input = True  # clicks land nowhere: vision never sees the card leave the hand
    p = r.say("Knight left bridge")
    c = p.commands[0]
    assert c.status != COMPLETED and c.status == "failed"
    assert r.played() == []


def test_invalid_and_rejected_commands_send_no_input(hud):
    r = hud(elixir=1.0)
    p = r.say("Fireball right bridge")
    assert p.commands[0].status == REJECTED and p.commands[0].validation == "insufficient_elixir"
    p = r.say("Valkyrie in the middle")
    assert p.commands[0].status == REJECTED and p.commands[0].validation == "card_unavailable"
    p = r.say("banana dance please")
    assert p.commands[0].status == REJECTED
    assert r.sim.backend.presses == []


# ----------------------------------------------------------------- STOP / PAUSE / CANCEL
def test_stop_button_aborts_and_discards_queue(hud):
    r = hud(input_delay_s=0.6)
    r.say("Knight left bridge and Fireball right bridge", wait=False)
    assert until(lambda: r.sim.backend.presses, 5)
    r.c.stop_actions()  # the HUD STOP button
    assert r.c.runtime.wait_idle(5)
    assert r.played() == []
    assert r.sim.truth()["selected"] is None
    st = {c.card: c.status for c in r.c.history.latest().commands}
    assert st == {"Knight": CANCELLED, "Fireball": CANCELLED}
    assert r.c.executor_state()["paused"] and r.c.executor_state()["pending"] == 0
    # nothing runs until resumed
    r.say("Knight left bridge", wait=False)
    time.sleep(0.6)
    assert r.played() == [] and r.c.history.latest().commands[0].status == PENDING
    r.c.resume()
    assert r.c.runtime.wait_idle(10)
    assert r.c.history.latest().commands[0].status == COMPLETED


def test_pause_resume_and_cancel_buttons(hud):
    r = hud()
    r.c.pause()
    r.say("Knight left bridge and Fireball right bridge", wait=False)
    assert until(lambda: r.c.executor_state()["pending"] == 2, 5)
    time.sleep(0.3)
    assert r.sim.backend.presses == [] and r.c.executor_state()["pending"] == 2
    assert all(c.status == PENDING for c in r.c.history.latest().commands)
    r.c.cancel("all")  # the HUD Cancel pending button
    assert r.c.executor_state()["pending"] == 0
    assert all(c.status == CANCELLED for c in r.c.history.latest().commands)
    r.c.resume()
    time.sleep(0.4)
    assert r.played() == []
    p = r.say("Knight left bridge")
    assert p.commands[0].status == COMPLETED and r.played() == ["Knight"]


def test_spoken_controls_are_shown_as_controls(hud):
    r = hud()
    p = r.say("pause")
    assert p.commands[0].status == CONTROL and r.c.executor_state()["paused"]
    r.say("resume")
    assert not r.c.executor_state()["paused"]


# ----------------------------------------------------------------- unsafe states
def test_disconnected_simulator_is_rejected(hud):
    r = hud()
    r.c.vision.stop()
    r.c.store.mark("disconnected", "capture failed")
    p = r.say("Knight left bridge")
    assert p.commands[0].status == REJECTED and p.commands[0].validation == "simulator_disconnected"
    assert r.sim.backend.presses == []


def test_stale_gamestate_is_rejected(hud):
    r = hud()
    r.c.vision.stop()  # frames stop arriving
    time.sleep(1.2)
    p = r.say("Knight left bridge")
    assert p.commands[0].status == REJECTED
    assert p.commands[0].validation in ("stale_state", "simulator_disconnected")
    assert r.sim.backend.presses == []


def _patch_hand(c, fn):
    orig = c.pipeline.process

    def process(frame, capture_errors_in_row=0):
        st = orig(frame, capture_errors_in_row)
        for s in st.hand:
            fn(s)
        return st

    c.pipeline.process = process


def test_unknown_card_is_not_executed(hud):
    r = hud()

    def hide_knight(s):
        if s.card == "Knight":
            s.card, s.confidence = None, 0.0

    _patch_hand(r.c, hide_knight)
    assert until(lambda: any(s.card is None for s in r.c.snapshot().hand), 3)
    p = r.say("Knight left bridge")
    assert p.commands[0].status == REJECTED and p.commands[0].validation == "low_recognition_confidence"
    assert r.sim.backend.presses == []


def test_low_confidence_card_is_not_executed(hud):
    r = hud()

    def weaken(s):
        if s.card == "Knight":
            s.confidence = 0.2  # below the 0.35 Phase 2 threshold

    _patch_hand(r.c, weaken)
    assert until(lambda: any(s.card == "Knight" and s.confidence < 0.35 for s in r.c.snapshot().hand), 3)
    p = r.say("Knight left bridge")
    assert p.commands[0].status == REJECTED and p.commands[0].validation == "low_recognition_confidence"
    assert r.sim.backend.presses == []


def test_recommend_mode_never_clicks(hud):
    r = hud(execute=False)
    assert r.c.mode == "recommend" and r.c.runtime.executor is None
    p = r.say("Knight left bridge", wait=False)
    assert until(lambda: r.c.history.latest().commands[0].result == "recommendation only", 3)
    time.sleep(0.3)
    assert r.sim.backend.presses == [] and r.played() == []


def test_duplicate_phrase_is_not_executed_twice(hud):
    r = hud()
    rep = r.c.runtime.pipeline.interpret("Knight left bridge")
    r.c.runtime.handle_report(rep, "voice", key="utt-1")
    r.c.runtime.handle_report(rep, "voice", key="utt-1")  # the same utterance delivered twice
    assert r.c.runtime.wait_idle(10)
    assert r.played() == ["Knight"]


# ----------------------------------------------------------------- voice (Phase 1 VoiceEngine)
def test_voice_session_reaches_execution(hud):
    r = hud(voice_texts=["Knight left bridge then Fireball right bridge"])
    r.c.start_listening()
    r.c.start_listening()  # a second press must not open a second session
    assert until(lambda: r.c.voice_status == "listening", 5)
    assert r.recognizer_calls == 1
    assert until(lambda: r.c.engine.wait_until_idle(0.1) and r.c.history.latest() is not None, 10)
    assert r.c.runtime.wait_idle(15)
    p = r.c.history.latest()
    assert p.source == "voice" and p.text == "Knight left bridge then Fireball right bridge"
    assert [c.status for c in p.commands] == [COMPLETED, COMPLETED]
    assert r.c.last_transcript["recognizer"] == "scripted-fake"
    perf = r.c.performance()
    assert perf["voice_asr_ms"] is not None and perf["voice_total_ms"] is not None
    r.c.stop_listening()
    assert r.c.voice_status == "off" and r.c.engine is None
    assert until(lambda: not any(t.name.startswith(("rv-speech", "rv-voice-watchdog")) and t.is_alive()
                                 for t in threading.enumerate()), 3)


def test_voice_start_failure_is_reported(hud):
    r = hud(recognizer_error=RuntimeError("no speech model installed"))
    r.c.start_listening()
    assert until(lambda: r.c.voice_status == "error", 5)
    assert "no speech model installed" in r.c.voice_error
    assert r.c.engine is None


# ----------------------------------------------------------------- metrics / shutdown
def test_metrics_are_measured_or_none(hud):
    r = hud()
    perf = r.c.performance()
    for k in ("voice_asr_ms", "voice_total_ms", "validation_ms", "execution_ms", "confirmation_ms"):
        assert perf[k] is None, k  # nothing measured yet -> N/A, never a made-up number
    assert until(lambda: (r.c.performance()["vision_fps"] or 0) > 3, 4)
    r.say("Knight left bridge")
    perf = r.c.performance()
    assert perf["validation_ms"] is not None and perf["validation_ms"] >= 0
    assert perf["execution_ms"] is not None and perf["execution_ms"] > 0
    assert perf["confirmation_ms"] is not None
    assert perf["capture_ms"] is not None and perf["vision_ms"] is not None
    assert 0 < perf["card_confidence"] <= 1


def test_clean_shutdown_with_pending_actions(tmp_path):
    r = HudRig(tmp_path, voice_texts=["Knight left bridge"])
    r.c.start_listening()
    assert until(lambda: r.c.voice_status == "listening", 5)
    r.c.pause()
    r.say("Fireball right bridge", wait=False)
    assert until(lambda: r.c.executor_state()["pending"] >= 1, 5)
    rep = r.c.shutdown()
    assert rep["threads_left"] == [], thread_stacks(rep["threads_left"])
    assert rep["steps"][0] == "stopped accepting commands"
    assert "pending actions cancelled" in rep["steps"]
    assert not r.c.submit_text("Knight left bridge")  # no new commands after shutdown
    assert "Fireball" not in r.played()


def test_settings_cannot_loosen_phase2_thresholds(hud, tmp_path):
    r = hud()
    cfg = ExecutionConfig(min_card_confidence=0.05, max_state_age_s=30.0)
    warnings = r.c.save_execution_config(cfg)
    assert cfg.min_card_confidence >= 0.35 and cfg.max_state_age_s <= 1.0 and warnings
    saved = ExecutionConfig.load(tmp_path / "execution.json")
    assert saved.min_card_confidence >= 0.35 and saved.enabled is False


def test_preferences_round_trip(tmp_path):
    p = HudPreferences(capture_fps=12, start_listening_on_launch=True)
    p.save(tmp_path / "hud.json")
    q = HudPreferences.load(tmp_path / "hud.json")
    assert q.capture_fps == 12 and q.start_listening_on_launch is True


def test_hud_sends_input_only_through_phase3_execution():
    """The HUD never talks to an input API, ADB or the simulator's internals directly."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "royalevoice" / "hud"
    banned = ("simulator", "pyautogui", "pynput", "ctypes", "adb", "ppadb", "win32api", "Xlib")
    for f in root.glob("*.py"):
        src = f.read_text()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for m in mods:
                parts = m.split(".")
                assert not any(b in parts for b in banned) or m.endswith("simulator_adapter"), f"{f}: {m}"
        assert "xdotool" not in src and "adb " not in src.lower(), f
