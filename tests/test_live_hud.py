"""LIVE Phase 4 test: the desktop app with the real simulator window, real MSS capture and
real mouse input (xdotool/XTEST), exactly as ``python -m royalevoice hud --execute`` runs it.

Needs Linux, a display, xdotool and PySide6. Run with
``xvfb-run -a -s "-screen 0 2048x1080x24" python -m pytest tests/test_live_hud.py``.
Set RV_HUD_SHOTS=<dir> to also save screenshots of the running app.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("mss")
pytestmark = pytest.mark.skipif(
    not (sys.platform.startswith("linux") and os.environ.get("DISPLAY") and shutil.which("xdotool")),
    reason="needs Linux with a display and xdotool (run under xvfb-run)")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from royalevoice.config import Settings  # noqa: E402
from royalevoice.execution.config import ExecutionConfig  # noqa: E402
from royalevoice.hud import theme  # noqa: E402
from royalevoice.hud.controller import AppController, HudPreferences  # noqa: E402
from royalevoice.hud.history import COMPLETED, REJECTED  # noqa: E402


def _env(pos):
    env = dict(os.environ)
    env.pop("SDL_VIDEODRIVER", None)
    env["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    env["SDL_VIDEO_WINDOW_POS"] = f"{pos[0]},{pos[1]}"
    return env


def pump(app, until, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if until():
            return True
        time.sleep(0.02)
    return False


def test_live_hud_plays_in_real_simulator(tmp_path):
    from mss import MSS as mss
    from royalevoice.execution.simulator_adapter import SimulatorAdapter
    from royalevoice.execution.windows import XdotoolBackend

    app = QtWidgets.QApplication.instance()
    if app is not None and app.platformName() == "offscreen":
        pytest.skip("an offscreen QApplication already exists in this process; run this file on its own")
    app = app or QtWidgets.QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    from royalevoice.hud.window import MainWindow

    with mss() as m:
        mon = m.monitors[1]
    if mon["width"] < 2030 or mon["height"] < 1000:
        pytest.skip("needs a screen of at least 2030x1000 so the app and the simulator don't overlap")
    sim = subprocess.Popen([sys.executable, "-m", "royalevoice", "simulator", "--seconds", "90"],
                           env=_env((1480, 30)), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    c = w = None
    try:
        probe = SimulatorAdapter(XdotoolBackend())
        if not pump(app, lambda: probe.check()["ok"], 10):
            pytest.skip("simulator window did not appear")
        # default factories: MSSSource screen capture and the platform input backend (xdotool here)
        # Voice: the real Phase 1 VoiceEngine (VAD, parser, validator) on synthetic audio; a scripted
        # recogniser stands in for Whisper because there is no microphone or speech model here.
        import numpy as np
        from royalevoice.voice.sources import FileSource
        from tests_helpers_voice import ScriptedRecognizer, noise, tone

        audio = np.concatenate([noise(0.5), tone(0.9), noise(1.0)])
        c = AppController(Settings(user_dir=str(tmp_path)),
                          ExecutionConfig(log_path=str(tmp_path / "execution.jsonl")),
                          HudPreferences(execution_on_launch=True, capture_fps=15), user_dir=tmp_path,
                          recognizer_factory=lambda s, p: ScriptedRecognizer(["Skeleton Army left bridge"]),
                          audio_source_factory=lambda s: FileSource(audio=audio, realtime=True))
        c.start()
        assert c.mode == "execute"
        w = MainWindow(c)
        w.resize(1470, 960)
        w.move(0, 0)
        w.show()
        assert pump(app, lambda: w.hand_badge.text() == "4 recognised" and w.sim_badge.text() == "connected", 15)
        assert pump(app, lambda: (c.snapshot().elixir or 0) >= 7.2, 30)

        w.text_in.setText("Knight left bridge and Fireball the right bridge")
        w.text_in.returnPressed.emit()
        assert pump(app, lambda: c.history.latest() is not None and
                    all(x.status in (COMPLETED, "failed", REJECTED) for x in c.history.latest().commands), 25)
        p = c.history.latest()
        assert [(x.card, x.status) for x in p.commands] == [("Knight", COMPLETED), ("Fireball", COMPLETED)]
        assert pump(app, lambda: "Fireball" not in c.snapshot().hand_names, 3)
        pump(app, lambda: False, 1.0)
        perf = c.performance()
        for k in ("vision_fps", "capture_ms", "vision_ms", "validation_ms", "execution_ms", "confirmation_ms"):
            assert perf[k] is not None and perf[k] >= 0, k

        c.submit_text("Valkyrie in the middle")  # elixir is spent: must be rejected, never clicked
        assert pump(app, lambda: c.history.latest().text == "Valkyrie in the middle" and
                    c.history.latest().commands[0].status == REJECTED, 5)

        assert pump(app, lambda: (c.snapshot().elixir or 0) >= 3.2, 30)
        w.listen_btn.click()
        assert pump(app, lambda: c.history.latest().source == "voice" and
                    c.history.latest().commands[0].status in (COMPLETED, "failed", REJECTED), 20)
        assert [(x.card, x.status) for x in c.history.latest().commands] == [("Skeleton Army", COMPLETED)]
        assert w.mic_badge.text() == "listening" and c.performance()["voice_asr_ms"] is not None
        perf = c.performance()

        shots = os.environ.get("RV_HUD_SHOTS")
        if shots:
            Path(shots).mkdir(parents=True, exist_ok=True)
            pump(app, lambda: False, 0.5)
            w.grab().save(str(Path(shots) / "hud_live_dashboard.png"))
            from mss.tools import to_png

            with mss() as m:
                img = m.grab(m.monitors[1])
                to_png(img.rgb, img.size, output=str(Path(shots) / "hud_live_desktop.png"))
            w.pages.setCurrentIndex(1)
            pump(app, lambda: False, 0.3)
            w.grab().save(str(Path(shots) / "hud_live_settings.png"))
            w.pages.setCurrentIndex(0)
            (Path(shots) / "hud_live_metrics.json").write_text(__import__("json").dumps(perf, indent=2))
    finally:
        if w is not None:
            w.close()
            rep = w.shutdown_report
        elif c is not None:
            rep = c.shutdown()
        else:
            rep = {"threads_left": []}
        sim.terminate()
        try:
            sim.wait(5)
        except subprocess.TimeoutExpired:
            sim.kill()
    assert rep["threads_left"] == [], rep
    assert not any(t.name.startswith("rv-") and t.is_alive() for t in threading.enumerate())
