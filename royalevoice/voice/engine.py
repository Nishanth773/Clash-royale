"""Voice engine: microphone -> VAD -> recogniser -> parser -> validator.

Two background threads keep the caller (later: the HUD) responsive:

  capture thread : reads the audio source, runs VAD, queues utterances
  speech thread  : preprocesses, transcribes, parses, validates, emits

Pause/Resume/Cancel are applied the moment they are validated and are
delivered to listeners before any deploy command from the same phrase.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..config.settings import Settings
from ..intelligence.parser import IntentParser
from ..intelligence.validator import CommandValidator
from ..models import Action, Transcript, Utterance, ValidatedCommand, ValidationReport
from .latency import LatencyRecord, LatencyTracker
from .preprocess import HighPassFilter, prepare_utterance
from .recognizer import Recognizer
from .sources import AudioSource
from .vad import EnergyVAD

log = logging.getLogger(__name__)


@dataclass
class EngineResult:
    utterance: Utterance
    transcript: Transcript
    report: ValidationReport
    latency: LatencyRecord
    paused: bool  # engine state AFTER applying this phrase's controls
    dispatch: list[ValidatedCommand] = field(default_factory=list)  # in dispatch order


ResultCallback = Callable[[EngineResult], None]
ErrorCallback = Callable[[BaseException], None]


class VoiceEngine:
    def __init__(
        self,
        source: AudioSource,
        recognizer: Recognizer,
        parser: IntentParser,
        validator: CommandValidator,
        settings: Optional[Settings] = None,
        on_result: Optional[ResultCallback] = None,
        on_error: Optional[ErrorCallback] = None,
        denoise: bool = True,
    ) -> None:
        self.settings = settings or Settings()
        self.source = source
        self.recognizer = recognizer
        self.parser = parser
        self.validator = validator
        self.vad = EnergyVAD(self.settings.audio)
        self.hpf = HighPassFilter(self.settings.audio.highpass_hz, self.settings.audio.sample_rate)
        self.latency = LatencyTracker()
        self.denoise = denoise
        self._listeners: list[ResultCallback] = [on_result] if on_result else []
        self._on_error = on_error
        self._utt_q: queue.Queue[Optional[tuple[Utterance, float]]] = queue.Queue(maxsize=16)
        self._stop = threading.Event()
        self._capture_done = threading.Event()
        self._threads: list[threading.Thread] = []
        self._paused = threading.Event()
        self.dropped_utterances = 0
        self.errors: list[BaseException] = []

    # ------------------------------------------------------------ control
    def add_listener(self, cb: ResultCallback) -> None:
        self._listeners.append(cb)

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def start(self) -> None:
        if self._threads:
            raise RuntimeError("engine already started")
        self._stop.clear()
        self._capture_done.clear()
        self.source.start()
        self._threads = [
            threading.Thread(target=self._capture_loop, name="rv-capture", daemon=True),
            threading.Thread(target=self._speech_loop, name="rv-speech", daemon=True),
        ]
        for t in self._threads:
            t.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        try:
            self.source.stop()
        except Exception as e:  # pragma: no cover - device errors on shutdown
            log.warning("error stopping audio source: %s", e)
        for t in self._threads:
            t.join(timeout)
        self._threads = []

    def wait_until_idle(self, timeout: float = 60.0) -> bool:
        """For file sources: block until all audio has been processed."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self._capture_done.is_set() and self._utt_q.unfinished_tasks == 0:
                return True
            time.sleep(0.01)
        return False

    # ------------------------------------------------------------ threads
    def _capture_loop(self) -> None:
        try:
            while not self._stop.is_set():
                chunk = self.source.read(timeout=0.1)
                if chunk is None:
                    if self.source.finished:
                        u = self.vad.flush()
                        if u is not None:
                            self._enqueue(u)
                        break
                    continue
                for u in self.vad.process(self.hpf.process(chunk)):
                    self._enqueue(u)
        except BaseException as e:  # keep the app alive, report the error
            self._report_error(e)
        finally:
            self._capture_done.set()

    def _enqueue(self, u: Utterance) -> None:
        item = (u, self.vad.noise_floor)
        try:
            self._utt_q.put_nowait(item)
        except queue.Full:
            # Recogniser is far behind: drop the oldest phrase, keep the newest.
            try:
                self._utt_q.get_nowait()
                self._utt_q.task_done()
                self.dropped_utterances += 1
            except queue.Empty:
                pass
            self._utt_q.put_nowait(item)

    def _speech_loop(self) -> None:
        while not (self._stop.is_set() and self._utt_q.empty()):
            try:
                item = self._utt_q.get(timeout=0.1)
            except queue.Empty:
                if self._capture_done.is_set() and self._stop.is_set():
                    break
                continue
            try:
                if item is None:
                    continue
                u, noise = item
                result = self.process_utterance(u, noise_rms=noise)
                self._emit(result)
            except BaseException as e:
                self._report_error(e)
            finally:
                self._utt_q.task_done()

    # ------------------------------------------------------------ pipeline
    def process_utterance(self, u: Utterance, noise_rms: float = 0.0) -> EngineResult:
        """Synchronous pipeline for one utterance (also used by tests/bench)."""
        t_start = time.perf_counter()
        queue_ms = max(0.0, (t_start - u.detected_at) * 1000)
        audio = prepare_utterance(u.audio, u.sample_rate, noise_rms, self.settings.audio.target_rms, self.denoise)
        t_pre = time.perf_counter()
        tr = self.recognizer.transcribe(audio, u.sample_rate, start_offset=u.start_time)
        t_asr = time.perf_counter()
        parse = self.parser.parse(tr.text, asr_confidence=tr.confidence)
        t_parse = time.perf_counter()
        report = self.validator.validate(parse)
        dispatch = self.validator.ordered(report)
        self._apply_controls(dispatch)
        t_done = time.perf_counter()
        rec = LatencyRecord(
            utterance_s=u.duration,
            endpoint_ms=float(self.settings.audio.vad_hangover_ms),
            queue_ms=queue_ms,
            preprocess_ms=(t_pre - t_start) * 1000,
            asr_ms=(t_asr - t_pre) * 1000,
            parse_ms=(t_parse - t_asr) * 1000,
            validate_ms=(t_done - t_parse) * 1000,
            total_ms=(t_done - u.detected_at) * 1000,
            backend=getattr(self.recognizer, "name", "?"),
            text=tr.text,
        )
        self.latency.add(rec)
        return EngineResult(u, tr, report, rec, self.paused, dispatch)

    def _apply_controls(self, dispatch: list[ValidatedCommand]) -> None:
        for vc in dispatch:
            if not vc.executable:
                continue
            if vc.command.action in (Action.PAUSE, Action.STOP):
                self.pause()
            elif vc.command.action is Action.RESUME:
                self.resume()

    def _emit(self, result: EngineResult) -> None:
        for cb in list(self._listeners):
            try:
                cb(result)
            except Exception as e:
                self._report_error(e)

    def _report_error(self, e: BaseException) -> None:
        log.exception("voice engine error: %s", e)
        self.errors.append(e)
        if self._on_error:
            try:
                self._on_error(e)
            except Exception:  # pragma: no cover
                pass
