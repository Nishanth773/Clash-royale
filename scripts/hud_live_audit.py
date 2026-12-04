"""Live audit of the desktop app against the real training simulator window.

Opens the simulator, then runs the real AppController + MainWindow with the default screen
capture (MSS) and the platform input backend (Win32 on Windows, xdotool on Linux), and:

  safety  - STOP while a card is being played, PAUSE / RESUME, CANCEL pending, stale GameState
  perf    - CPU and memory of the app and the simulator, vision FPS, latencies, typed commands
  voice   - (optional, --real-voice) say "Knight left bridge" into your microphone

Writes a JSON report. Usage (the simulator must not be covered by other windows):
    python scripts/hud_live_audit.py --out audit.json
    python scripts/hud_live_audit.py --out audit.json --real-voice      # real mic + Whisper/Vosk
Needs a screen of at least 2030 x 1000 pixels (app on the left, simulator on the right).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import psutil  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from royalevoice.config import Settings  # noqa: E402
from royalevoice.execution.config import ExecutionConfig  # noqa: E402
from royalevoice.hud import theme  # noqa: E402
from royalevoice.hud.controller import AppController, HudPreferences  # noqa: E402
from royalevoice.hud.history import CANCELLED, COMPLETED, PENDING, REJECTED  # noqa: E402
from royalevoice.hud.window import MainWindow  # noqa: E402

app = None
FINAL = (COMPLETED, REJECTED, CANCELLED, "failed")


def pump(until=None, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.02)
    return until is None


def open_simulator(seconds: float) -> subprocess.Popen:
    env = dict(os.environ)
    env.pop("SDL_VIDEODRIVER", None)
    env["SDL_VIDEO_WINDOW_POS"] = "1480,30"
    return subprocess.Popen([sys.executable, "-m", "royalevoice", "simulator", "--seconds", str(seconds)],
                            env=env, cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def session(user_dir: Path, input_delay_s: float, **kw):
    c = AppController(Settings(user_dir=str(user_dir)),
                      ExecutionConfig(log_path=str(user_dir / "execution.jsonl"), input_delay_s=input_delay_s),
                      HudPreferences(execution_on_launch=True, capture_fps=15), user_dir=user_dir, **kw)
    c.start()
    w = MainWindow(c)
    w.resize(1470, 960)
    w.move(0, 0)
    w.show()
    if not pump(lambda: w.hand_badge.text() == "4 recognised" and w.sim_badge.text() == "connected", 20):
        raise SystemExit(f"vision never saw the simulator (badge: {w.sim_badge.text()})")
    return c, w


class Live:
    """The current state of one phrase (history.latest() returns a copy, so re-read it)."""

    def __init__(self, c, pid):
        self.c, self.pid = c, pid

    @property
    def commands(self):
        return next(p for p in self.c.history.snapshot() if p.id == self.pid).commands

    @property
    def text(self):
        return next(p for p in self.c.history.snapshot() if p.id == self.pid).text

    @property
    def source(self):
        return next(p for p in self.c.history.snapshot() if p.id == self.pid).source


def submit(c, text):
    n = len(c.history.snapshot())
    assert c.submit_text(text)
    pump(lambda: len(c.history.snapshot()) > n, 5)
    return Live(c, c.history.latest().id)


def wait_elixir(c, v, timeout=40):
    return pump(lambda: (c.snapshot().elixir or 0) >= v, timeout)


def say(c, text, timeout=20):
    p = submit(c, text)
    pump(lambda: all(x.status in FINAL for x in p.commands), timeout)
    return p


def result(p):
    return [(x.card, x.status, x.validation) for x in p.commands]


def check(report, name, ok, detail):
    report["checks"].append({"check": name, "ok": bool(ok), "detail": detail})
    print(("PASS " if ok else "FAIL ") + name + ": " + json.dumps(detail, default=str))


def safety(report, tmp: Path) -> None:
    c, w = session(tmp / "safety", input_delay_s=0.6)  # slow enough to press STOP between the 2 clicks
    try:
        wait_elixir(c, 3.2)
        hand0 = c.snapshot().hand_names
        p = submit(c, "Knight left bridge")
        pump(lambda: p.commands[0].status == "executing", 10)
        time.sleep(0.15)  # the card slot has been clicked; the target click is ~0.45 s away
        c.stop_actions()
        pump(lambda: p.commands[0].status in FINAL, 5)
        pump(None, 1.5)
        check(report, "STOP during a play: card not placed, selection undone",
              p.commands[0].status == CANCELLED and "Knight" in c.snapshot().hand_names,
              {"status": p.commands[0].status, "detail": p.commands[0].detail, "hand_before": hand0,
               "hand_after": c.snapshot().hand_names, "paused_after_stop": c.executor_state()["paused"]})

        wait_elixir(c, 4.2)
        p = submit(c, "Fireball right bridge")  # executor is held after STOP
        pump(None, 1.0)
        held = p.commands[0].status == PENDING and "Fireball" in c.snapshot().hand_names
        c.resume()
        pump(lambda: p.commands[0].status in FINAL, 15)
        check(report, "after STOP nothing runs until RESUME; RESUME re-validates and plays",
              held and p.commands[0].status == COMPLETED,
              {"held_while_stopped": held, "after_resume": result(p)})

        wait_elixir(c, 3.2)
        c.pause()
        p = submit(c, "Knight left bridge")
        pump(lambda: c.executor_state()["pending"] == 1, 5)
        c.cancel("all")
        c.resume()
        pump(None, 1.5)
        check(report, "PAUSE then CANCEL pending: nothing is played",
              p.commands[0].status == CANCELLED and "Knight" in c.snapshot().hand_names,
              {"status": p.commands[0].status, "hand": c.snapshot().hand_names})

        c.vision.stop()  # frames stop: the GameState goes stale
        time.sleep(1.3)
        log = tmp / "safety" / "execution.jsonl"
        n_before = len(log.read_text().splitlines())
        p = say(c, "Knight left bridge", 8)
        execd = [json.loads(x) for x in log.read_text().splitlines()[n_before:]]
        check(report, "stale GameState: rejected, no input",
              p.commands[0].status == REJECTED and p.commands[0].validation in ("stale_state", "simulator_disconnected")
              and not any(r["event"] == "executing" for r in execd),
              {"result": result(p)})
    finally:
        w.close()
        check(report, "safety session shutdown leaves no worker threads", w.shutdown_report["threads_left"] == [],
              w.shutdown_report)


class Sampler:
    """CPU (% of one core) and RSS of this process and the simulator, every 0.5 s."""

    def __init__(self, sim_pid: int) -> None:
        self.procs = {"app": psutil.Process(), "simulator": psutil.Process(sim_pid)}
        self.samples = {k: [] for k in self.procs}
        self.marks = []
        self._stop = threading.Event()
        for p in self.procs.values():
            p.cpu_percent(None)
        self._t = threading.Thread(target=self._run, daemon=True, name="audit-sampler")
        self._t.start()

    def _run(self):
        while not self._stop.wait(0.5):
            for k, p in self.procs.items():
                try:
                    self.samples[k].append((time.time(), p.cpu_percent(None), p.memory_info().rss / 2**20))
                except psutil.Error:
                    pass

    def mark(self, name):
        self.marks.append((name, time.time()))

    def stop(self):
        self._stop.set()
        self._t.join()

    def summary(self, start, end):
        out = {}
        for k, rows in self.samples.items():
            r = [x for x in rows if start <= x[0] <= end]
            if r:
                cpu = [x[1] for x in r]
                out[k] = {"cpu_percent_of_one_core_mean": round(statistics.mean(cpu), 1),
                          "cpu_percent_of_one_core_max": round(max(cpu), 1),
                          "rss_mb_mean": round(statistics.mean(x[2] for x in r), 1),
                          "rss_mb_max": round(max(x[2] for x in r), 1), "samples": len(r)}
        return out


def perf(report, tmp: Path, sim_pid: int, real_voice: bool) -> None:
    kw = {}
    if not real_voice:  # Phase 1 VoiceEngine on synthetic audio with a SCRIPTED recogniser (not Whisper)
        import numpy as np
        from royalevoice.voice.sources import FileSource
        sys.path.insert(0, str(ROOT / "tests"))
        from tests_helpers_voice import ScriptedRecognizer, noise, tone

        audio = np.concatenate([noise(0.5), tone(0.9), noise(1.0)])
        kw = {"recognizer_factory": lambda s, p: ScriptedRecognizer(["Skeleton Army left bridge"]),
              "audio_source_factory": lambda s: FileSource(audio=audio, realtime=True)}
    sampler = Sampler(sim_pid)
    c, w = session(tmp / "perf", input_delay_s=0.08, **kw)
    exec_ms, conf_ms, val_ms = [], [], []
    try:
        t0 = time.time()
        pump(None, 6.0)
        t_idle = time.time()
        report["idle_vision_running"] = {"resources": sampler.summary(t0 + 1, t_idle),
                                         "vision_fps": c.performance()["vision_fps"]}
        t1 = time.time()
        for text, need in (("Knight left bridge", 3.2), ("Fireball the right bridge", 4.2),
                           ("The Log left bridge", 2.2)):
            if not wait_elixir(c, need):
                continue
            p = say(c, text)
            perf_now = c.performance()
            report.setdefault("commands", []).append({"text": text, "result": result(p), "metrics": perf_now})
            if p.commands[0].status == COMPLETED:
                exec_ms.append(perf_now["execution_ms"])
                conf_ms.append(perf_now["confirmation_ms"])
            val_ms.append(perf_now["validation_ms"])
        if wait_elixir(c, 3.2):
            n = len(c.history.snapshot())
            c.start_listening()
            if real_voice:
                print('Say "Knight left bridge" (or any card in hand) into the microphone now...')
            pump(lambda: c.voice_status == "error" or (len(c.history.snapshot()) > n and
                                                       c.history.latest().source == "voice"), 60)
            p = Live(c, c.history.latest().id)
            pump(lambda: all(x.status in FINAL for x in p.commands), 20)
            report["voice"] = {"recognizer": (c.last_transcript or {}).get("recognizer"),
                               "scripted_not_whisper": not real_voice, "voice_status": c.voice_status,
                               "voice_error": c.voice_error, "text": p.text if p.source == "voice" else None,
                               "result": result(p) if p.source == "voice" else None,
                               "asr_ms": c.performance()["voice_asr_ms"],
                               "speech_end_to_command_ms": c.performance()["voice_total_ms"]}
        t2 = time.time()
        report["active_commands"] = {"resources": sampler.summary(t1, t2)}
        last = c.performance()
        report["metrics_last"] = last
        report["latency_summary_ms"] = {
            "capture_ms_last": last["capture_ms"], "vision_processing_ms_last": last["vision_ms"],
            "validation_ms": val_ms, "command_to_card_placed_ms": exec_ms, "placed_to_confirmed_ms": conf_ms}
    finally:
        w.close()
        sampler.stop()
        check(report, "perf session shutdown leaves no worker threads", w.shutdown_report["threads_left"] == [],
              w.shutdown_report)


def main() -> int:
    global app
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="hud_live_audit.json")
    ap.add_argument("--real-voice", action="store_true", help="use the real microphone and speech model")
    ap.add_argument("--skip-safety", action="store_true")
    a = ap.parse_args()
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    report = {"platform": platform.platform(), "python": sys.version.split()[0], "cpu_count": psutil.cpu_count(),
              "cpu": platform.processor() or platform.machine(), "checks": []}
    tmp = Path(tempfile.mkdtemp(prefix="rv-audit-"))
    if not a.skip_safety:
        sim = open_simulator(300)
        try:
            pump(None, 3)
            safety(report, tmp)
        finally:
            sim.terminate()
            sim.wait(10)
    sim = open_simulator(300)  # fresh game: full hand, known elixir
    try:
        pump(None, 3)
        perf(report, tmp, sim.pid, a.real_voice)
    finally:
        sim.terminate()
        sim.wait(10)
    report["all_checks_passed"] = all(x["ok"] for x in report["checks"])
    Path(a.out).write_text(json.dumps(report, indent=2, default=str))
    print(f"\nwrote {a.out}; all checks passed: {report['all_checks_passed']}")
    return 0 if report["all_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
