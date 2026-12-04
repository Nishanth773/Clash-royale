"""LIVE Phase 3 test: real simulator window, real MSS capture, real mouse input (xdotool/XTEST).

Needs a display and the xdotool program (Linux). Run headless with
``xvfb-run -a python -m pytest tests/test_live_execution.py``. Skipped elsewhere.
On Windows the same flow uses Win32Backend; that path has NOT been run by these tests.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
import time

import numpy as np
import pytest

pytest.importorskip("mss")
pytestmark = pytest.mark.skipif(
    not (sys.platform.startswith("linux") and os.environ.get("DISPLAY") and shutil.which("xdotool")),
    reason="needs Linux with a display and xdotool (run under xvfb-run)")

from royalevoice.app import build_pipeline  # noqa: E402
from royalevoice.config import Settings  # noqa: E402
from royalevoice.execution.config import ExecutionConfig  # noqa: E402
from royalevoice.execution.runtime import Runtime  # noqa: E402
from royalevoice.execution.simulator_adapter import SimulatorAdapter  # noqa: E402
from royalevoice.execution.windows import XdotoolBackend  # noqa: E402
from royalevoice.game.game_state import GameStateStore  # noqa: E402
from royalevoice.vision.pipeline import VisionPipeline, VisionService  # noqa: E402
from royalevoice.vision.screen_capture import MSSSource, ScreenCapture  # noqa: E402

DECOY = textwrap.dedent("""
    import os, sys, pygame
    pygame.display.init()
    pygame.display.set_caption(sys.argv[1])
    s = pygame.display.set_mode((int(sys.argv[2]), int(sys.argv[3])))
    s.fill((200, 30, 30)); pygame.display.flip()
    out = open(sys.argv[4], "a")
    t = pygame.time.get_ticks()
    while pygame.time.get_ticks() - t < float(sys.argv[5]) * 1000:
        for e in pygame.event.get():
            if e.type == pygame.MOUSEBUTTONDOWN:
                out.write("click\\n"); out.flush()
        pygame.time.wait(10)
""")


def _env(pos=None):
    env = dict(os.environ)
    env.pop("SDL_VIDEODRIVER", None)
    env["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    if pos:
        env["SDL_VIDEO_WINDOW_POS"] = f"{pos[0]},{pos[1]}"
    return env


@pytest.fixture
def live(tmp_path):
    procs = [subprocess.Popen([sys.executable, "-m", "royalevoice", "simulator", "--seconds", "60"],
                              env=_env((100, 30)), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)]
    backend = XdotoolBackend()
    adapter = SimulatorAdapter(backend, input_delay_s=0.08)
    deadline = time.time() + 8
    while time.time() < deadline and not adapter.check()["ok"]:
        time.sleep(0.2)
    if not adapter.check()["ok"]:
        pytest.skip("simulator window did not appear")
    store = GameStateStore()
    service = VisionService(ScreenCapture(MSSSource(), fps=15), VisionPipeline(), store)
    cfg = ExecutionConfig(enabled=True, log_path=str(tmp_path / "execution.jsonl"))
    rt = Runtime(build_pipeline(Settings(user_dir=str(tmp_path))), store, service, cfg, adapter)
    assert rt.start()
    ctx = {"rt": rt, "store": store, "adapter": adapter, "tmp": tmp_path, "procs": procs, "backend": backend}
    yield ctx
    rt.stop()
    for p in procs:
        p.terminate()
        try:
            p.wait(5)
        except subprocess.TimeoutExpired:
            p.kill()


def _events(ctx, kind):
    lines = (ctx["tmp"] / "execution.jsonl").read_text().splitlines()
    return [r for r in map(json.loads, lines) if r["event"] == kind]


def _wait_elixir(store, at_least, timeout=20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        st = store.snapshot()
        if st.connected and st.elixir is not None and st.elixir >= at_least and all(st.hand_names):
            return st
        time.sleep(0.1)
    raise AssertionError(f"elixir never reached {at_least}")


def test_live_typed_command_played_in_simulator_and_confirmed(live):
    st = _wait_elixir(live["store"], 7.2)
    assert st.hand_names == ["The Log", "Knight", "Fireball", "Musketeer"]
    live["rt"].handle_text("Knight left bridge and Fireball the right bridge")
    assert live["rt"].wait_idle(20)
    acts = _events(live, "action")
    assert [(a["card"], a["result"], a["confirmation"]) for a in acts] == [
        ("Knight", "executed", "confirmed"), ("Fireball", "executed", "confirmed")]
    st = live["store"].snapshot()
    assert "Knight" not in st.hand_names and "Fireball" not in st.hand_names
    assert st.rotation["last_played"] == "Fireball"


def test_live_voice_engine_to_simulator(live, parser, validator):
    """Real VAD/parser/validator on synthetic audio; a scripted recogniser replaces Whisper
    (no speech model or microphone in CI). Input, capture and confirmation are real."""
    from royalevoice.voice.engine import VoiceEngine
    from royalevoice.voice.sources import FileSource
    from tests_helpers_voice import ScriptedRecognizer, noise, tone

    _wait_elixir(live["store"], 4.2)
    audio = np.concatenate([noise(0.5), tone(0.9), noise(1.0)])
    eng = VoiceEngine(FileSource(audio=audio, realtime=True), ScriptedRecognizer(["Fireball left bridge"]),
                      parser, validator, Settings())
    live["rt"].attach_voice(eng)
    eng.start()
    assert eng.wait_until_idle(15)
    assert live["rt"].wait_idle(20)
    eng.stop()
    acts = _events(live, "action")
    assert [(a["card"], a["result"], a["confirmation"]) for a in acts] == [("Fireball", "executed", "confirmed")]


def test_live_decoy_windows_never_receive_input(live):
    """A window called 'Clash Royale' exists, and a small window sits on top of the simulator
    exactly where the card would be placed (vision still sees the rest of the arena)."""
    clicks = live["tmp"] / "decoy_clicks.txt"
    clicks.write_text("")
    script = live["tmp"] / "decoy.py"
    script.write_text(DECOY)
    sim = live["adapter"].identify().rect
    _wait_elixir(live["store"], 2.2)
    tx, ty = (int(live["store"].snapshot().positions["left_bridge"][k]) for k in ("screen_x", "screen_y"))
    live["procs"] += [
        subprocess.Popen([sys.executable, str(script), "Clash Royale", "300", "300", str(clicks), "30"],
                         env=_env((sim.x + sim.w + 20, 40))),
        # a 24x24 window over the left-bridge target point
        subprocess.Popen([sys.executable, str(script), "Untitled - Notes", "24", "24", str(clicks), "30"],
                         env=_env((tx - 12, ty - 12))),
    ]
    time.sleep(2.5)
    assert [w.title for w in live["backend"].list_windows("RoyaleVoice Training Simulator")] == \
        ["RoyaleVoice Training Simulator"]
    live["rt"].handle_text("The Log left bridge")
    assert live["rt"].wait_idle(15)
    res = [r for r in _events(live, "action") + _events(live, "rejected") if r["card"] == "The Log"][-1]
    assert res["result"] == "refused" and res["failure_reason"] in ("window_covered", "window_not_foreground")
    assert clicks.read_text() == ""  # no click reached a decoy


def test_live_stop_between_clicks_clears_selection(live):
    """STOP after the card slot was clicked and before the target click: the card is not
    placed and the selection is cleared with a right-click on the slot (real input)."""
    import threading

    live["adapter"].input_delay_s = 0.8  # a wide gap between "select card" and "place card"
    st = _wait_elixir(live["store"], 3.2)
    assert "Knight" in st.hand_names
    t = threading.Thread(target=live["rt"].handle_text, args=("Knight left bridge",))
    t.start()
    deadline = time.time() + 10
    while time.time() < deadline and not _events(live, "executing"):
        time.sleep(0.01)
    time.sleep(0.3)  # the slot has been clicked; the target click is still ~0.5 s away
    live["rt"].handle_text("stop")
    t.join(10)
    assert live["rt"].wait_idle(10)
    act = _events(live, "action")[-1]
    assert act["result"] == "aborted" and act["failure_reason"] == "stop", act
    clicks = [c["what"] for c in act["execution"]["clicks"]]
    assert clicks == ["select_card", "clear_selection"], clicks
    time.sleep(1.0)
    assert "Knight" in live["store"].snapshot().hand_names  # never placed
