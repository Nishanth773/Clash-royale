"""Runtime orchestrator: vision + voice (or typed text) + validation + (optionally) execution.

Mode A, "recommend" (default): Phase 2's AssistSession. Nothing is clicked.
Mode B, "execute": only when ExecutionConfig.enabled is True (``run --execute``).
Validated actions are played in the RoyaleVoice Training Simulator by ActionExecutor
and confirmed by vision.

Threads: vision (VisionService), voice capture + speech (VoiceEngine), executor.
Voice results arrive on the speech thread; controls are applied there at once,
deploys are queued for the executor, so neither speech nor vision waits on input
or confirmation.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Callable, Optional

from ..app import CommandPipeline
from ..game.game_state import GameStateStore
from ..integration.phase1_adapter import Phase1FormatError, commands_from_phase1
from ..integration.runner import AssistSession
from .config import ExecutionConfig
from .exec_log import ExecutionLogger


class Runtime:
    def __init__(self, pipeline: CommandPipeline, store: GameStateStore, vision_service=None,
                 config: Optional[ExecutionConfig] = None, adapter=None, logger: Optional[ExecutionLogger] = None,
                 recommend_log: Optional[Path] = None, echo: Optional[Callable[[dict], None]] = None) -> None:
        self.pipeline = pipeline
        self.store = store
        self.vision = vision_service
        self.cfg = config or ExecutionConfig()
        self.mode = "execute" if self.cfg.enabled else "recommend"
        self.log = logger or ExecutionLogger(Path(self.cfg.log_path), echo=echo)
        self.engine = None
        self.executor = None
        self._watchdog: Optional[threading.Thread] = None
        self._stopping = threading.Event()
        self._started = False
        self._adapter = adapter
        self._lock = threading.Lock()  # one phrase at a time (voice and typed input share it)
        if self.mode == "execute":
            self.executor = self._make_executor()
        self.assist = AssistSession(pipeline, store, log_path=recommend_log)
        for w in self.cfg.warnings:
            self.log.write({"event": "config_warning", "message": w})

    def _make_executor(self):
        from .executor import ActionExecutor
        from .simulator_adapter import SimulatorAdapter
        from .windows import default_backend

        if self._adapter is None:
            self._adapter = SimulatorAdapter(default_backend(), self.cfg.window_title, self.cfg.input_delay_s)
        return ActionExecutor(self._adapter, self.store, self.cfg, self.log, self.pipeline.catalog)

    def set_execution(self, enabled: bool) -> str:
        """Switch between Mode A (recommend) and Mode B (execute) while running.
        There is never more than one executor; switching off stops and discards its queue."""
        with self._lock:
            if enabled and self.executor is None:
                self.cfg.enabled = True
                self.executor = self._make_executor()
                if self._started:
                    self.executor.start()
                self.mode = "execute"
            elif not enabled and self.executor is not None:
                ex, self.executor = self.executor, None
                ex.stop("execution switched off")
                ex.shutdown()
                self.cfg.enabled = False
                self.mode = "recommend"
        self.log.write({"event": "mode", "mode": self.mode})
        return self.mode

    # ------------------------------------------------------------ lifecycle
    def start(self, wait_for_state_s: float = 5.0) -> bool:
        self.log.write({"event": "start", "mode": self.mode, "config": self.cfg.to_dict()})
        if self.vision is not None:
            self.vision.start()
        if self.executor is not None:
            self.executor.start()
        self._started = True
        deadline = time.time() + wait_for_state_s
        while self.store.updates == 0 and time.time() < deadline:
            time.sleep(0.02)
        return self.store.updates > 0

    def attach_voice(self, engine) -> None:
        """Phase 1 VoiceEngine -> this runtime. Engine errors stop execution."""
        self.engine = engine
        engine.add_listener(self.on_voice_result)
        prev = engine._on_error

        def on_error(e: BaseException) -> None:
            self.on_voice_error(e)
            if prev:
                prev(e)

        engine._on_error = on_error
        self._watchdog = threading.Thread(target=self._watch_voice, args=(engine,), name="rv-voice-watchdog",
                                          daemon=True)
        self._watchdog.start()

    def detach_voice(self) -> None:
        """End the current listening session (the engine's threads are joined)."""
        engine, self.engine = self.engine, None
        if engine is not None:
            engine.stop()
        if self._watchdog is not None:
            self._watchdog.join(2)
            self._watchdog = None

    def _watch_voice(self, engine) -> None:
        while not self._stopping.is_set() and self.engine is engine:
            # the capture thread ends only when its source ends or fails
            if engine._capture_done.is_set() and not engine._stop.is_set() and not getattr(engine.source, "finished", False):
                self.on_voice_error(RuntimeError("audio capture stopped unexpectedly"))
                return
            time.sleep(0.1)

    def stop(self) -> None:
        self._stopping.set()
        try:
            self.detach_voice()
        except Exception:
            pass
        if self.executor is not None:
            self.executor.shutdown()
        if self.vision is not None:
            self.vision.stop()
        self.log.write({"event": "shutdown", "mode": self.mode})

    def wait_idle(self, timeout: float = 30.0) -> bool:
        return self.executor.wait_idle(timeout) if self.executor else True

    # ------------------------------------------------------------ input
    def on_voice_error(self, e: BaseException) -> None:
        self.log.write({"event": "voice_failure", "failure_reason": f"{type(e).__name__}: {e}"})
        if self.executor is not None:
            self.executor.voice_failed(f"{type(e).__name__}: {e}")

    def on_voice_result(self, result) -> Optional[dict]:
        key = f"utt:{result.utterance.start_time:.3f}:{result.transcript.text}"
        return self.handle_report(result.report, source="voice", key=key,
                                  timings={"asr_ms": round(result.latency.asr_ms, 1),
                                           "speech_end_to_command_ms": round(result.latency.speech_end_to_command_ms, 1)},
                                  transcript={"text": result.transcript.text,
                                              "confidence": round(result.transcript.confidence, 3),
                                              "recognizer": result.transcript.backend})

    def handle_text(self, text: str) -> Optional[dict]:
        return self.handle_report(self.pipeline.interpret(text), source="text")

    def handle_report(self, report, source: str = "text", key: Optional[str] = None,
                      timings: Optional[dict] = None, transcript: Optional[dict] = None) -> Optional[dict]:
        with self._lock:
            return self._handle_report(report, source, key, timings, transcript)

    def _handle_report(self, report, source, key, timings, transcript) -> Optional[dict]:
        t0 = time.perf_counter()
        text = report.parse.text if hasattr(report, "parse") else report.get("text", "")
        try:
            cmds = commands_from_phase1(report)
        except Phase1FormatError as e:
            self.log.write({"event": "rejected", "source_text": text, "failure_reason": f"phase1_format: {e}"})
            return None
        self.log.write({"event": "phrase", "source": source, "source_text": text, "timings_ms": timings or {},
                        "transcript": transcript, "mode": self.mode,
                        "commands": [{"action": c.action, "card": c.card, "position": c.position,
                                      "verdict": c.verdict, "scope": c.scope, "confidence": round(c.confidence, 3),
                                      "reasons": [r.get("message", r.get("code", "")) for r in c.reasons]}
                                     for c in cmds]})
        if self.executor is None:  # Mode A: recommendations only
            out = self.assist.handle_report(report, timings)
            self.log.write({"event": "recommendation", "source_text": text, "recommendations": out["recommendations"],
                            "validation_ms": round((time.perf_counter() - t0) * 1000, 2)})
            return out
        batch = self.executor.submit(cmds, text, key)
        self.log.write({"event": "submitted", "source_text": text, "batch_id": batch,
                        "validation_ms": round((time.perf_counter() - t0) * 1000, 2)})
        return {"batch_id": batch, "source_text": text}
