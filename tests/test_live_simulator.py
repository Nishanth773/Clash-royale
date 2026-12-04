"""Live integration test: real simulator window -> real screen capture (MSS) -> vision.

Nothing here reads the simulator's internal state. The simulator runs as a separate
process; the test only sees pixels grabbed from the display. It needs a display
(a desktop session, or Xvfb on Linux: ``xvfb-run -a pytest tests/test_live_simulator.py``)
and is skipped otherwise.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

pytest.importorskip("mss")
pytest.importorskip("pygame")

HAS_DISPLAY = sys.platform in ("win32", "darwin") or bool(os.environ.get("DISPLAY"))
pytestmark = pytest.mark.skipif(not HAS_DISPLAY, reason="needs a display (run under xvfb-run on Linux)")

# DEFAULT_DECK with seed 7 deals this opening hand (checked offline in test_simulator.py too).
SEED7_HAND = ["The Log", "Knight", "Fireball", "Musketeer"]


@pytest.fixture(scope="module")
def live_sim():
    env = dict(os.environ)
    env.pop("SDL_VIDEODRIVER", None)  # conftest sets "dummy" for unit tests; we need a real window
    proc = subprocess.Popen([sys.executable, "-m", "royalevoice", "simulator", "--seconds", "40"],
                            env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    time.sleep(3.0)
    if proc.poll() is not None:
        err = proc.stderr.read().decode(errors="replace") if proc.stderr else ""
        pytest.skip(f"simulator could not open a window: {err[-400:]}")
    yield proc
    proc.terminate()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()


def _states(n: int = 6):
    from royalevoice.vision.pipeline import VisionPipeline
    from royalevoice.vision.screen_capture import MSSSource
    src = MSSSource()
    pipe = VisionPipeline()
    out = []
    try:
        for _ in range(n):
            frame = src.grab()
            out.append((frame, pipe.process(frame)))
            time.sleep(0.15)
    finally:
        src.close()
    return out


def test_live_capture_detects_gameplay_and_reads_hand(live_sim):
    states = _states()
    frame, st = states[-1]
    assert frame.image.ndim == 3 and frame.image.shape[2] == 3
    assert st.screen_status == "gameplay", st.issues
    assert st.hand_names == SEED7_HAND
    assert all(s.confidence >= 0.75 for s in st.hand)
    assert st.elixir is not None and 0.0 <= st.elixir <= 10.0
    assert st.connected


def test_live_capture_maps_positions_into_screen_coords(live_sim):
    from royalevoice.app import build_pipeline
    from royalevoice.integration.command_validator import GameStateValidator
    from royalevoice.integration.phase1_adapter import commands_from_phase1

    _, st = _states(3)[-1]
    report = build_pipeline().interpret("Fireball left bridge")
    recs = GameStateValidator().evaluate_all(commands_from_phase1(report), st)
    assert recs, "no recommendation produced"
    rec = recs[0].to_dict()
    assert rec["execute"] is False and rec["mode"] == "recommendation_only"
    assert rec["card"] == "Fireball" and rec["slot"] == 2
    assert rec["status"] in ("valid", "insufficient_elixir")
    sx, sy = rec["target"]["screen_x"], rec["target"]["screen_y"]
    w, h = st.screen_resolution
    assert 0 <= sx - st.capture_origin[0] < w and 0 <= sy - st.capture_origin[1] < h
