"""AppController: the one place that owns every running service of the desktop app.

No Qt here (unit-testable). It holds exactly one of each:
  GameStateStore, VisionService (capture + pipeline), Runtime (Phase 3: validation and,
  when enabled, the single ActionExecutor), VoiceEngine session, simulator process.
Everything the UI shows arrives through ``events`` (a thread-safe queue) or is read with
``snapshot()``/``latest_frame()``; the UI thread never blocks on vision, voice or execution.
"""

from __future__ import annotations

import json
import logging
import queue
import subprocess
import sys
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from ..app import build_pipeline
from ..config import Settings, load_catalog
from ..execution.config import ExecutionConfig
from ..execution.runtime import Runtime
from ..game.game_state import GameState, GameStateStore
from ..targets import ORIGINAL, SIMULATOR, GameTarget, get_target, observe_state
from ..vision.calibration import Calibration
from ..vision.pipeline import VisionPipeline, VisionService
from ..vision.screen_capture import Frame, ScreenCapture
from .history import CommandHistory
from .metrics import Metrics

log = logging.getLogger(__name__)


@dataclass
class HudPreferences:
    """Application preferences (hud.json in the settings folder). Only things the app supports."""

    start_vision_on_launch: bool = True
    open_simulator_on_launch: bool = False
    start_listening_on_launch: bool = False
    execution_on_launch: bool = False  # Mode B stays off unless the user asks for it
    capture_fps: float = 10.0
    preview_fps: float = 10.0
    show_overlay: bool = True
    show_performance: bool = True
    history_limit: int = 200
    game_target: str = "simulator"  # Phase 5: "simulator" or "original" (original = read-only)

    @classmethod
    def load(cls, path: Path) -> "HudPreferences":
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")


class HudPipeline(VisionPipeline):
    """The normal vision pipeline; it also keeps the frame it just analysed, so the preview
    shows exactly the pixels the GameState came from (no second pipeline, no extra capture)."""

    def __init__(self, *a, observe_only: bool = False, original_vision=None, **kw) -> None:
        super().__init__(*a, **kw)
        self.original_vision = original_vision
        self._frame_lock = threading.Lock()
        self.last_frame: Optional[Frame] = None
        # Phase 5: original-game frames are read by targets.original_vision (Stage B layout + the
        # user's own card templates); simulator templates/colours are never applied to them
        self.observe_only = observe_only

    def process(self, frame: Frame, capture_errors_in_row: int = 0) -> GameState:
        if self.observe_only:
            st = observe_state(frame, capture_errors_in_row, vision=self.original_vision)
        else:
            st = super().process(frame, capture_errors_in_row)
        with self._frame_lock:
            self.last_frame = frame
        return st

    def frame(self) -> Optional[Frame]:
        with self._frame_lock:
            return self.last_frame


class AppController:
    def __init__(self, settings: Optional[Settings] = None, exec_config: Optional[ExecutionConfig] = None,
                 prefs: Optional[HudPreferences] = None, source_factory: Optional[Callable[[], Any]] = None,
                 adapter=None, recognizer_factory: Optional[Callable[[Settings, Any], Any]] = None,
                 audio_source_factory: Optional[Callable[[Settings], Any]] = None,
                 user_dir: Optional[Path] = None) -> None:
        self.settings = settings or Settings.load()
        self.user_dir = Path(user_dir or self.settings.user_dir)
        self.exec_cfg = exec_config or ExecutionConfig.load(self.user_dir / "execution.json")
        self.prefs = prefs or HudPreferences.load(self.user_dir / "hud.json")
        self._source_factory = source_factory
        self.target: GameTarget = get_target(self.prefs.game_target)
        self.source = None
        self._adapter = adapter
        self._recognizer_factory = recognizer_factory or self._default_recognizer
        self._audio_factory = audio_source_factory or self._default_audio
        self.catalog = load_catalog()
        self.events: "queue.Queue[tuple[str, Any]]" = queue.Queue()
        self.history = CommandHistory(self.prefs.history_limit)
        self.metrics = Metrics()
        self.store: Optional[GameStateStore] = None
        self.pipeline: Optional[HudPipeline] = None
        self.vision: Optional[VisionService] = None
        self.runtime: Optional[Runtime] = None
        self.engine = None
        self._recognizer = None
        self._sim_proc: Optional[subprocess.Popen] = None
        # (x, y, w, h) on the desktop for a simulator the app opens; set by the window code
        self.simulator_placement: Optional[tuple[int, int, int, int]] = None
        self._accepting = False
        self._text_threads: list[threading.Thread] = []
        self._voice_lock = threading.Lock()
        self.voice_status = "off"  # off | loading | listening | error
        self.voice_error: Optional[str] = None
        self.last_transcript: Optional[dict] = None
        self.started = False

    # ================================================================ startup
    def start(self, launch: bool = True) -> None:
        """1 config (already loaded) 2 services 3 vision 4 simulator 5 voice (on request)."""
        self.events.put(("status", "starting"))
        self.target = get_target(self.prefs.game_target)
        self.store = GameStateStore()
        self.store.add_listener(self.metrics.on_state)
        ov = None
        if self.target.key == ORIGINAL:  # Phase 5 Stage B: the user's own card templates, from the user folder
            from ..targets.original_vision import OriginalVision, original_templates_dir

            ov = OriginalVision(templates_dir=original_templates_dir(self.user_dir))
        self.pipeline = HudPipeline(Calibration.load(), observe_only=self.target.key == ORIGINAL, original_vision=ov)
        self.source = (self._source_factory or self._default_source)()
        self.vision = VisionService(ScreenCapture(self.source, fps=self.prefs.capture_fps), self.pipeline, self.store)
        self.exec_cfg.enabled = bool(self.prefs.execution_on_launch or self.exec_cfg.enabled)
        if not self.target.execution_allowed:  # original game: recommendations only, never an executor
            self.exec_cfg.enabled = False
        try:
            self.runtime = Runtime(build_pipeline(self.settings), self.store, self.vision, self.exec_cfg,
                                   adapter=self._adapter, echo=self._on_record)
        except Exception as e:  # e.g. no input backend on this OS: fall back to recommendations
            self.events.put(("error", f"execution unavailable: {e}"))
            self.exec_cfg.enabled = False
            self.runtime = Runtime(build_pipeline(self.settings), self.store, self.vision, self.exec_cfg,
                                   echo=self._on_record)
        if launch and self.prefs.open_simulator_on_launch and self.target.key == SIMULATOR:
            self.open_simulator()
        if self.prefs.start_vision_on_launch:
            self.runtime.start(wait_for_state_s=0)
        self._accepting = True
        self.started = True
        self.events.put(("status", "running"))
        if launch and self.prefs.start_listening_on_launch:
            self.start_listening()

    def switch_target(self, key: str) -> str:
        """Switch between the training simulator and the original game. Voice, vision and the
        runtime are stopped and rebuilt for the new target; history is kept."""
        new = get_target(key)
        if self.started and new.key == self.target.key:
            return self.target.key
        self.stop_listening()
        if self.runtime:
            self.runtime.stop()
        self.prefs.game_target = new.key
        self.exec_cfg.enabled = False  # never carry execution over to another target
        was = self.prefs.execution_on_launch
        self.prefs.execution_on_launch = False
        try:
            self.start(launch=False)
        finally:
            self.prefs.execution_on_launch = was
        self.events.put(("target", new.key))
        return new.key

    def target_status(self) -> dict:
        """What the header shows about the selected game target."""
        sel = getattr(self.source, "selection", None)
        d = {"target": self.target.key, "label": self.target.label,
             "execution_allowed": self.target.execution_allowed, "execution_note": self.target.execution_note}
        if self.target.key == ORIGINAL:
            d["window"] = sel.to_dict() if sel is not None else {"status": "searching", "message": "looking for the "
                                                                                              "game window"}
        return d

    def start_vision(self) -> None:
        if self.runtime and not self.runtime._started:
            self.runtime.start(wait_for_state_s=0)

    @property
    def vision_running(self) -> bool:
        return bool(self.runtime and self.runtime._started and self.vision and self.vision._thread
                    and self.vision._thread.is_alive())

    def _default_source(self):
        if self.target.key == ORIGINAL:
            from ..targets.original import OriginalGameFinder, OriginalGameSource

            import os

            return OriginalGameSource(OriginalGameFinder(own_pid=os.getpid()))
        from ..vision.screen_capture import MSSSource

        return MSSSource()

    def _default_recognizer(self, settings: Settings, pipe):
        from ..voice.recognizer import create_recognizer
        from ..app import vosk_phrases

        rec, _report = create_recognizer(settings.recognizer, pipe.catalog.vocabulary(), vosk_phrases(pipe))
        return rec

    def _default_audio(self, settings: Settings):
        from ..voice.sources import MicrophoneSource

        return MicrophoneSource(settings.audio.device, settings.audio.sample_rate, settings.audio.frame_ms)

    # ================================================================ events
    def _on_record(self, rec: dict) -> None:
        self.history.feed(rec)
        self.metrics.on_record(rec)
        if rec.get("event") == "phrase" and rec.get("transcript"):
            self.last_transcript = rec["transcript"]
        if rec.get("event") == "voice_failure":
            self.voice_status, self.voice_error = "error", rec.get("failure_reason")
        self.events.put(("record", rec))

    # ================================================================ state for the UI
    @property
    def mode(self) -> str:
        return self.runtime.mode if self.runtime else "recommend"

    def snapshot(self) -> GameState:
        return self.store.snapshot() if self.store else GameState()

    def latest_frame(self) -> Optional[Frame]:
        return self.pipeline.frame() if self.pipeline else None

    def card_cost(self, name: Optional[str]) -> Optional[int]:
        c = self.catalog.cards.get(name) if name else None
        return c.elixir if c else None

    def executor_state(self) -> dict:
        ex = self.runtime.executor if self.runtime else None
        if ex is None:
            return {"mode": self.mode, "paused": False, "pending": 0, "busy": False}
        return {"mode": self.mode, "paused": ex.paused, "pending": len(ex.pending), "busy": ex._busy}

    def performance(self) -> dict:
        return self.metrics.snapshot(self.snapshot() if self.store else None)

    # ================================================================ commands
    def submit_text(self, text: str) -> bool:
        """Typed command: same path as voice (Phase 1 -> Phase 2/3). Runs on a worker thread."""
        if not self._accepting or not text.strip():
            return False
        t = threading.Thread(target=self._safe, args=(self.runtime.handle_text, text.strip()),
                             name="rv-hud-text", daemon=True)
        self._text_threads = [x for x in self._text_threads if x.is_alive()] + [t]
        t.start()
        return True

    def _safe(self, fn, *a) -> None:
        try:
            fn(*a)
        except Exception as e:
            log.exception("command failed")
            self.events.put(("error", f"{type(e).__name__}: {e}"))

    def stop_actions(self) -> None:
        if self.runtime and self.runtime.executor:
            self.runtime.executor.stop("HUD stop button")

    def pause(self) -> None:
        if self.runtime and self.runtime.executor:
            self.runtime.executor.pause()

    def resume(self) -> None:
        if self.runtime and self.runtime.executor:
            self.runtime.executor.resume()

    def cancel(self, scope: str = "all") -> None:
        if self.runtime and self.runtime.executor:
            self.runtime.executor.cancel(scope)

    def set_execution(self, enabled: bool) -> str:
        if enabled and not self.target.execution_allowed:
            self.events.put(("error", self.target.execution_note))
            self.events.put(("mode", self.runtime.mode))
            return self.runtime.mode
        try:
            mode = self.runtime.set_execution(enabled)
        except Exception as e:
            self.events.put(("error", f"execution unavailable: {e}"))
            mode = self.runtime.mode
        self.events.put(("mode", mode))
        return mode

    # ================================================================ voice
    def start_listening(self) -> None:
        """Start one microphone session (never two). Model loading runs on a worker thread."""
        with self._voice_lock:
            if self.voice_status in ("loading", "listening") or not self._accepting:
                return
            self.voice_status, self.voice_error = "loading", None
        self.events.put(("voice", self.voice_status))
        threading.Thread(target=self._start_voice, name="rv-hud-voice-start", daemon=True).start()

    def _start_voice(self) -> None:
        from ..voice.engine import VoiceEngine

        try:
            if self._recognizer is None:
                self._recognizer = self._recognizer_factory(self.settings, self.runtime.pipeline)
            source = self._audio_factory(self.settings)
            pipe = self.runtime.pipeline
            engine = VoiceEngine(source, self._recognizer, pipe.parser, pipe.validator, self.settings)
            with self._voice_lock:
                if not self._accepting or self.voice_status != "loading":
                    return
                self.runtime.attach_voice(engine)
                engine.start()
                self.engine = engine
                self.voice_status = "listening"
            self.events.put(("voice", "listening"))
        except Exception as e:
            self.voice_status, self.voice_error = "error", f"{type(e).__name__}: {e}"
            self.events.put(("voice", "error"))

    def stop_listening(self) -> None:
        with self._voice_lock:
            if self.runtime:
                self.runtime.detach_voice()
            self.engine = None
            if self.voice_status != "error":
                self.voice_status = "off"
        self.events.put(("voice", self.voice_status))

    # ================================================================ simulator
    def open_simulator(self) -> bool:
        if self._sim_proc is not None and self._sim_proc.poll() is None:
            return False
        cmd = [sys.executable, "-m", "royalevoice", "simulator"]
        if self.simulator_placement:  # beside the app, kept on top so nothing covers it
            x, y, w, h = self.simulator_placement
            cmd += ["--x", str(x), "--y", str(y), "--width", str(w), "--height", str(h), "--on-top"]
        self.user_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.user_dir / "simulator.log"  # if the simulator fails to start, the reason is here
        with open(log_path, "w", encoding="utf-8") as logf:
            self._sim_proc = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT)
        self._sim_exit_reported = False
        self.events.put(("simulator", "launched"))
        return True

    def simulator_exit_error(self) -> Optional[str]:
        """Once, after the simulator we launched stopped with an error: a short reason for the user."""
        p = self._sim_proc
        if p is None or getattr(self, "_sim_exit_reported", True):
            return None
        code = p.poll()
        if code is None or code == 0:
            return None
        self._sim_exit_reported = True
        log_path = self.user_dir / "simulator.log"
        try:
            lines = [ln.strip() for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if ln.strip()]
        except OSError:
            lines = []
        last = lines[-1] if lines else f"exit code {code}"
        return f"The simulator closed with an error: {last} (full log: {log_path})"

    @property
    def simulator_launched(self) -> bool:
        return self._sim_proc is not None and self._sim_proc.poll() is None

    def window_check(self) -> dict:
        try:
            if self.runtime and self.runtime._adapter is not None:
                return self.runtime._adapter.check()
            from ..execution.simulator_adapter import SimulatorAdapter
            from ..execution.windows import default_backend

            return SimulatorAdapter(default_backend()).check()
        except Exception as e:
            return {"ok": False, "code": "no_input_backend", "message": str(e)}

    # ================================================================ settings
    def save_settings(self, settings: Settings) -> Path:
        self.settings = settings
        self._recognizer = None  # reload with the new recogniser settings next time
        return settings.save(self.user_dir / "settings.json")

    def save_execution_config(self, cfg: ExecutionConfig) -> list[str]:
        cfg.enforce_limits()  # never looser than Phase 2
        cfg.save(self.user_dir / "execution.json")
        return cfg.warnings

    def save_prefs(self, prefs: HudPreferences) -> None:
        self.prefs = prefs
        prefs.save(self.user_dir / "hud.json")

    # ================================================================ shutdown
    def shutdown(self, timeout: float = 5.0) -> dict:
        """1 stop accepting 2 stop voice 3 cancel pending 4 stop vision 5 simulator 6 workers."""
        steps = []
        self._accepting = False
        steps.append("stopped accepting commands")
        try:
            self.stop_listening()
            steps.append("voice stopped")
        except Exception as e:
            steps.append(f"voice stop error: {e}")
        for t in list(self._text_threads):  # a typed command still being checked finishes first
            t.join(2.0)
        if self.runtime and self.runtime.executor:
            self.runtime.executor.stop("application closing")
            steps.append("pending actions cancelled")
        if self.runtime:
            self.runtime.stop()  # executor shutdown + vision stop (joins threads)
            steps.append("executor and vision stopped")
        if self._sim_proc is not None and self._sim_proc.poll() is None:
            self._sim_proc.terminate()
            try:
                self._sim_proc.wait(timeout)
            except subprocess.TimeoutExpired:
                self._sim_proc.kill()
            steps.append("simulator closed (it was opened by the app)")
        deadline = time.time() + timeout
        names = ("rv-vision", "rv-capture", "rv-speech", "rv-executor", "rv-voice-watchdog", "rv-screen-capture",
                 "rv-hud-text", "rv-hud-voice-start")
        while time.time() < deadline:
            alive = [t.name for t in threading.enumerate() if t.name.startswith(names) and t.is_alive()]
            if not alive:
                break
            time.sleep(0.05)
        self.started = False
        report = {"steps": steps, "threads_left": alive}
        self.events.put(("status", "stopped"))
        return report
