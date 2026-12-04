"""Offline speech recognition backends.

- FasterWhisperRecognizer: Whisper tiny/base via CTranslate2 (int8 on CPU).
  Biased toward Clash Royale terms with an initial prompt + hotwords.
- VoskRecognizer: Kaldi model, optionally restricted to a grammar made of
  the command vocabulary. Smaller and faster on weak CPUs, less flexible.

Models are downloaded once (Whisper from Hugging Face, Vosk from
alphacephei.com) and then run fully offline. No audio ever leaves the PC.
"""

from __future__ import annotations

import json
import logging
import math
import time
from pathlib import Path
from typing import Iterable, Optional, Protocol

import numpy as np

from ..config.settings import RecognizerSettings
from ..models import Transcript, WordTiming

log = logging.getLogger(__name__)


class RecognizerUnavailable(RuntimeError):
    pass


class Recognizer(Protocol):
    name: str

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000, start_offset: float = 0.0) -> Transcript: ...


def build_prompt(card_names: Iterable[str]) -> str:
    names = ", ".join(card_names)
    return (
        "Clash Royale voice commands. Cards: "
        f"{names}. Positions: left bridge, right bridge, middle, back, left tower, right tower, king tower. "
        "Commands: pause, resume, cancel."
    )


# ---------------------------------------------------------------- Faster-Whisper
class FasterWhisperRecognizer:
    def __init__(
        self,
        model: str = "base.en",
        settings: Optional[RecognizerSettings] = None,
        vocabulary: Iterable[str] = (),
        download_root: Optional[str] = None,
        local_files_only: bool = False,
    ) -> None:
        self.settings = settings or RecognizerSettings()
        try:
            from faster_whisper import WhisperModel  # noqa: WPS433
        except ImportError as e:
            raise RecognizerUnavailable("faster-whisper not installed: pip install faster-whisper") from e
        s = self.settings
        t0 = time.perf_counter()
        try:
            self._model = WhisperModel(
                model,
                device=s.whisper_device,
                compute_type=s.whisper_compute_type,
                cpu_threads=s.whisper_threads,
                download_root=download_root,
                local_files_only=local_files_only,
            )
        except Exception as e:  # network error, missing files, bad compute type...
            raise RecognizerUnavailable(f"cannot load Whisper model '{model}': {e}") from e
        self.load_ms = (time.perf_counter() - t0) * 1000
        self.model_name = model
        self.name = f"faster-whisper:{Path(model).name}"
        vocab = list(vocabulary)
        self._prompt = build_prompt(vocab) if vocab else None
        self._hotwords = " ".join(vocab) if vocab else None
        self._english_only = model.endswith(".en")

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000, start_offset: float = 0.0) -> Transcript:
        if sample_rate != 16000:
            raise ValueError("Whisper expects 16 kHz audio")
        s = self.settings
        t0 = time.perf_counter()
        segments, _info = self._model.transcribe(
            audio.astype(np.float32, copy=False),
            language="en",
            beam_size=max(1, s.whisper_beam_size),
            temperature=0.0,
            initial_prompt=self._prompt,
            hotwords=self._hotwords,
            condition_on_previous_text=False,
            vad_filter=False,  # our own VAD already cut the utterance
            word_timestamps=s.word_timestamps,
            without_timestamps=not s.word_timestamps,
        )
        segs = list(segments)  # generator: decoding happens here
        latency = (time.perf_counter() - t0) * 1000
        text = " ".join(seg.text.strip() for seg in segs).strip()
        words: list[WordTiming] = []
        conf_num = conf_den = 0.0
        for seg in segs:
            dur = max(seg.end - seg.start, 0.01)
            seg_conf = math.exp(seg.avg_logprob) * (1.0 - seg.no_speech_prob)
            conf_num += seg_conf * dur
            conf_den += dur
            for w in seg.words or []:
                words.append(WordTiming(w.word.strip(), start_offset + w.start, start_offset + w.end, float(w.probability)))
        confidence = conf_num / conf_den if conf_den else 0.0
        if words:  # word probabilities are better calibrated when we have them
            confidence = float(np.mean([w.probability for w in words]))
        dur_s = audio.size / sample_rate
        return Transcript(
            text=text,
            confidence=max(0.0, min(1.0, confidence)),
            start_time=start_offset,
            end_time=start_offset + dur_s,
            words=words,
            backend=self.name,
            latency_ms=latency,
            audio_duration_s=dur_s,
        )


# ---------------------------------------------------------------------- Vosk
class VoskRecognizer:
    def __init__(
        self,
        model_path: str,
        vocabulary_phrases: Iterable[str] = (),
        use_grammar: bool = True,
        sample_rate: int = 16000,
    ) -> None:
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel  # noqa: WPS433
        except ImportError as e:
            raise RecognizerUnavailable("vosk not installed: pip install vosk") from e
        if not model_path or not Path(model_path).exists():
            raise RecognizerUnavailable(
                f"Vosk model folder not found: {model_path!r}. Download one from https://alphacephei.com/vosk/models"
            )
        SetLogLevel(-1)
        t0 = time.perf_counter()
        self._model = Model(str(model_path))
        self.load_ms = (time.perf_counter() - t0) * 1000
        self._Kaldi = KaldiRecognizer
        self._sr = sample_rate
        self._grammar: Optional[str] = None
        if use_grammar:
            words = sorted({w for p in vocabulary_phrases for w in p.lower().split() if w.isalpha()})
            self._grammar = json.dumps(words + ["[unk]"])
        self.name = f"vosk:{Path(model_path).name}"

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000, start_offset: float = 0.0) -> Transcript:
        if sample_rate != self._sr:
            raise ValueError(f"Vosk recogniser was built for {self._sr} Hz")
        t0 = time.perf_counter()
        rec = self._Kaldi(self._model, self._sr, self._grammar) if self._grammar else self._Kaldi(self._model, self._sr)
        rec.SetWords(True)
        pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
        rec.AcceptWaveform(pcm)
        res = json.loads(rec.FinalResult())
        latency = (time.perf_counter() - t0) * 1000
        words = [
            WordTiming(w["word"], start_offset + w["start"], start_offset + w["end"], float(w.get("conf", 0.0)))
            for w in res.get("result", [])
            if w.get("word") != "[unk]"
        ]
        text = " ".join(w.word for w in words)
        conf = float(np.mean([w.probability for w in words])) if words else 0.0
        if any(w.get("word") == "[unk]" for w in res.get("result", [])):
            conf *= 0.8  # unknown words reduce trust in the whole utterance
        dur_s = audio.size / sample_rate
        return Transcript(text, conf, start_offset, start_offset + dur_s, words, self.name, latency, dur_s)


# -------------------------------------------------------------- selection
def benchmark(rec: Recognizer, audio: np.ndarray, runs: int = 3) -> float:
    """Median wall time (ms) to transcribe ``audio``; first run is warm-up."""
    rec.transcribe(audio)
    times = []
    for _ in range(runs):
        t0 = time.perf_counter()
        rec.transcribe(audio)
        times.append((time.perf_counter() - t0) * 1000)
    return float(np.median(times))


def create_recognizer(
    settings: RecognizerSettings,
    vocabulary: Iterable[str],
    vosk_phrases: Iterable[str] = (),
    benchmark_audio: Optional[np.ndarray] = None,
) -> tuple[Recognizer, dict]:
    """Build the configured backend. With backend='auto' this measures real
    performance on this machine and picks the most accurate model that fits
    the latency budget: whisper base -> whisper tiny -> vosk."""
    vocab = list(vocabulary)
    report: dict = {"tried": []}
    backend = settings.backend

    def whisper(model: str) -> Recognizer:
        return FasterWhisperRecognizer(model, settings, vocab)

    def vosk() -> Recognizer:
        return VoskRecognizer(settings.vosk_model_path or "", vosk_phrases, settings.vosk_use_grammar)

    if backend == "faster-whisper":
        r = whisper(settings.whisper_model)
        report["selected"] = r.name
        return r, report
    if backend == "vosk":
        r = vosk()
        report["selected"] = r.name
        return r, report
    if backend != "auto":
        raise ValueError(f"unknown recognizer backend '{backend}'")

    audio = benchmark_audio
    if audio is None:
        audio = np.zeros(32000, dtype=np.float32)  # 2 s; real speech is better, see `royalevoice bench`
    errors = []
    last_whisper: Optional[Recognizer] = None
    for model in dict.fromkeys([settings.whisper_model, settings.whisper_fallback_model]):
        try:
            r = whisper(model)
        except RecognizerUnavailable as e:
            errors.append(str(e))
            report["tried"].append({"backend": f"faster-whisper:{model}", "error": str(e)})
            continue
        ms = benchmark(r, audio)
        report["tried"].append({"backend": r.name, "median_ms": round(ms, 1)})
        if ms <= settings.auto_latency_budget_ms:
            report["selected"] = r.name
            return r, report
        last_whisper = r
    if settings.vosk_model_path:
        try:
            r = vosk()
            ms = benchmark(r, audio)
            report["tried"].append({"backend": r.name, "median_ms": round(ms, 1)})
            report["selected"] = r.name
            return r, report
        except RecognizerUnavailable as e:
            errors.append(str(e))
    if last_whisper is not None:
        report["selected"] = last_whisper.name
        report["note"] = "no backend met the latency budget; using the fastest Whisper model tried"
        return last_whisper, report
    raise RecognizerUnavailable("no speech recogniser available:\n  " + "\n  ".join(errors))
