"""Streaming voice activity detection.

Energy-based with an adaptive noise floor: the simplest detector that works
reliably for short push-free commands in a game room. It tracks background
noise while nobody speaks, opens an utterance after a few loud frames, keeps
a short pre-roll so the first syllable isn't clipped, and closes it after a
configurable stretch of silence (the main latency/accuracy trade-off).
"""

from __future__ import annotations

import collections
import time
from dataclasses import dataclass
from typing import Optional

import numpy as np

from ..config.settings import AudioSettings
from ..models import Utterance


@dataclass
class VadState:
    in_speech: bool
    rms: float
    noise_floor: float
    threshold: float


class EnergyVAD:
    def __init__(self, settings: Optional[AudioSettings] = None) -> None:
        self.s = settings or AudioSettings()
        self.sr = self.s.sample_rate
        self.frame_len = int(self.sr * self.s.frame_ms / 1000)
        self.noise_floor = self.s.vad_min_rms / self.s.vad_threshold_ratio
        self._preroll: collections.deque[np.ndarray] = collections.deque(
            maxlen=max(1, self.s.vad_preroll_ms // self.s.frame_ms)
        )
        self._hang_frames = max(1, self.s.vad_hangover_ms // self.s.frame_ms)
        self._max_frames = int(self.s.vad_max_utterance_s * 1000 / self.s.frame_ms)
        self._min_frames = max(1, self.s.vad_min_speech_ms // self.s.frame_ms)
        self._buf = np.zeros(0, dtype=np.float32)
        self._calib_frames = max(1, self.s.vad_calibration_ms // self.s.frame_ms)
        self._calib: list[float] = []
        self.reset()

    def reset(self) -> None:
        self._in_speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._frames: list[np.ndarray] = []
        self._voiced = 0
        self._samples_seen = 0
        self._utt_start_sample = 0
        self._pending: list[np.ndarray] = []
        self._preroll.clear()

    @property
    def threshold(self) -> float:
        return max(self.noise_floor * self.s.vad_threshold_ratio, self.s.vad_min_rms)

    @property
    def in_speech(self) -> bool:
        return self._in_speech

    def _update_noise(self, rms: float) -> None:
        # Fast to fall, slow to rise: a cough won't lift the floor much.
        alpha = 0.10 if rms < self.noise_floor else 0.01
        self.noise_floor = (1 - alpha) * self.noise_floor + alpha * rms

    def process(self, chunk: np.ndarray) -> list[Utterance]:
        """Feed any amount of audio; returns finished utterances (usually 0 or 1)."""
        out: list[Utterance] = []
        self._buf = np.concatenate([self._buf, chunk.astype(np.float32, copy=False)])
        while self._buf.size >= self.frame_len:
            frame, self._buf = self._buf[: self.frame_len], self._buf[self.frame_len :]
            u = self._process_frame(frame)
            if u is not None:
                out.append(u)
        return out

    def flush(self) -> Optional[Utterance]:
        """End of stream: close an open utterance if it is long enough."""
        if self._in_speech and self._voiced >= self._min_frames:
            return self._close()
        self._in_speech = False
        self._frames = []
        return None

    def _process_frame(self, frame: np.ndarray) -> Optional[Utterance]:
        rms = float(np.sqrt(np.mean(np.square(frame, dtype=np.float64))))
        self._samples_seen += frame.size
        if len(self._calib) < self._calib_frames:
            # Learn the room's background level before listening for speech.
            self._calib.append(rms)
            self._preroll.append(frame)
            if len(self._calib) == self._calib_frames:
                self.noise_floor = max(float(np.median(self._calib)), 1e-5)
            return None
        voiced = rms > self.threshold

        if not self._in_speech:
            self._preroll.append(frame)
            if voiced:
                self._speech_run += 1
                if self._speech_run >= self.s.vad_start_frames:
                    self._in_speech = True
                    self._frames = list(self._preroll)
                    self._preroll.clear()
                    self._voiced = self._speech_run
                    self._silence_run = 0
                    self._utt_start_sample = self._samples_seen - sum(f.size for f in self._frames)
            else:
                self._speech_run = 0
                self._update_noise(rms)
            return None

        self._frames.append(frame)
        if voiced:
            self._voiced += 1
            self._silence_run = 0
        else:
            self._silence_run += 1
        if self._silence_run >= self._hang_frames or len(self._frames) >= self._max_frames:
            if self._voiced >= self._min_frames:
                return self._close()
            # too short: a click or bump, discard
            self._in_speech = False
            self._speech_run = 0
            self._frames = []
        return None

    def _close(self) -> Utterance:
        # Trim most of the trailing silence but keep ~100 ms of tail.
        keep_tail = max(1, 100 // self.s.frame_ms)
        trim = max(0, self._silence_run - keep_tail)
        frames = self._frames[: len(self._frames) - trim] if trim else self._frames
        audio = np.concatenate(frames) if frames else np.zeros(0, np.float32)
        start = self._utt_start_sample / self.sr
        u = Utterance(
            audio=audio,
            sample_rate=self.sr,
            start_time=start,
            end_time=start + audio.size / self.sr,
            detected_at=time.perf_counter(),
        )
        self._in_speech = False
        self._speech_run = 0
        self._silence_run = 0
        self._frames = []
        self._voiced = 0
        return u

    def state(self) -> VadState:
        return VadState(self._in_speech, 0.0, self.noise_floor, self.threshold)
