"""Performance numbers for the HUD. Every value is a real measurement or None ("N/A")."""

from __future__ import annotations

import threading
import time
from collections import deque
from statistics import median
from typing import Optional

from ..game.game_state import GameState


class Metrics:
    def __init__(self, window_s: float = 3.0) -> None:
        self.window_s = window_s
        self._lock = threading.Lock()
        self._updates: deque[float] = deque(maxlen=600)
        self._exec_ms: deque[float] = deque(maxlen=50)  # phrase received -> placement click
        self._confirm_ms: deque[float] = deque(maxlen=50)  # placement click -> vision confirmation
        self._phrase_t: dict[str, float] = {}
        self.voice: dict = {}
        self.validation_ms: Optional[float] = None

    # ------------------------------------------------------------ inputs
    def on_state(self, state: GameState) -> None:
        with self._lock:
            self._updates.append(time.monotonic())

    def on_record(self, r: dict) -> None:
        ev = r.get("event")
        with self._lock:
            if ev == "phrase":
                self._last_phrase_t = r.get("timestamp")
                if r.get("source") == "voice":
                    self.voice = dict(r.get("timings_ms") or {})
            elif ev in ("submitted", "recommendation"):
                self.validation_ms = r.get("validation_ms")
                if r.get("batch_id"):
                    self._phrase_t[r["batch_id"]] = getattr(self, "_last_phrase_t", None) or r.get("timestamp")
            elif ev == "action" and r.get("result") == "executed":
                ex = r.get("execution") or {}
                t0 = self._phrase_t.get(r.get("batch_id"))
                if t0 and ex.get("t_place"):
                    self._exec_ms.append((ex["t_place"] - t0) * 1000)
                cd = r.get("confirmation_detail") or {}
                if cd.get("confirmed"):
                    self._confirm_ms.append(cd.get("waited_ms", 0.0))

    # ------------------------------------------------------------ outputs
    def vision_fps(self) -> Optional[float]:
        now = time.monotonic()
        with self._lock:
            recent = [t for t in self._updates if now - t <= self.window_s]
        if len(recent) < 2:
            return None
        span = recent[-1] - recent[0]
        return (len(recent) - 1) / span if span > 0 else None

    def snapshot(self, state: Optional[GameState]) -> dict:
        lat = state.latency_ms if state is not None else {}
        with self._lock:
            ex = list(self._exec_ms)
            cf = list(self._confirm_ms)
            voice = dict(self.voice)
            val = self.validation_ms
        return {
            "vision_fps": self.vision_fps(),
            "capture_ms": lat.get("capture"),
            "vision_ms": lat.get("vision_total"),
            "frame_to_state_ms": lat.get("frame_to_state"),
            "card_confidence": state.hand_confidence if state is not None and state.hand else None,
            "elixir_confidence": state.elixir_confidence if state is not None and state.elixir is not None else None,
            "voice_asr_ms": voice.get("asr_ms"),
            "voice_total_ms": voice.get("speech_end_to_command_ms"),
            "validation_ms": val,
            "execution_ms": median(ex) if ex else None,
            "confirmation_ms": median(cf) if cf else None,
        }
