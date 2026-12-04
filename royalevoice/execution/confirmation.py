"""Visual confirmation: did the screen show the card leaving its slot?

Uses only the vision pipeline's output (GameStateStore). The CardTracker inside the
pipeline records a debounced ``CardChange(t, slot, old, new)`` when a slot shows a new
card for ``confirm_frames`` frames; those appear in ``GameState.rotation["recent_changes"]``
with the capture time of the frame. A play is confirmed only by such a change in the
played slot, away from the played card, in a frame captured AFTER the placement click.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..game.game_state import GameState, GameStateStore


@dataclass
class Confirmation:
    confirmed: bool
    result: str  # confirmed | confirmation_timeout | aborted
    waited_ms: float
    evidence: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"confirmed": self.confirmed, "result": self.result, "waited_ms": round(self.waited_ms, 1),
                "evidence": self.evidence}


class VisualConfirmer:
    def __init__(self, store: GameStateStore) -> None:
        self.store = store
        self._cond = threading.Condition()
        self._latest: Optional[GameState] = None
        store.add_listener(self._on_state)

    def _on_state(self, state: GameState) -> None:
        with self._cond:
            self._latest = state
            self._cond.notify_all()

    def wait_for(self, pred: Callable[[GameState], bool], timeout: float,
                 abort: Optional[Callable[[], Optional[str]]] = None) -> tuple[Optional[GameState], Optional[str]]:
        """Wait (without blocking the vision thread) until a published state satisfies ``pred``."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                st = self._latest
                if st is not None and pred(st):
                    return st, None
                if abort is not None:
                    reason = abort()
                    if reason:
                        return None, reason
                left = deadline - time.monotonic()
                if left <= 0:
                    return None, None
                self._cond.wait(min(left, 0.05))

    def wait_fresh(self, after_t: float, timeout: float,
                   abort: Optional[Callable[[], Optional[str]]] = None) -> Optional[GameState]:
        """A state whose frame was captured after ``after_t``."""
        st, _ = self.wait_for(lambda s: s.frame_timestamp > after_t, timeout, abort)
        return st

    @staticmethod
    def find_change(state: GameState, card: str, slot: int, after_t: float) -> Optional[dict]:
        for ch in reversed(state.rotation.get("recent_changes", []) if state.rotation else []):
            if ch.get("slot") == slot and ch.get("old") == card and ch.get("t", 0) > after_t:
                return ch
        return None

    def confirm_play(self, card: str, slot: int, t_click: float, timeout: float,
                     elixir_before: Optional[float] = None,
                     abort: Optional[Callable[[], Optional[str]]] = None) -> Confirmation:
        t0 = time.monotonic()
        st, reason = self.wait_for(lambda s: self.find_change(s, card, slot, t_click) is not None, timeout, abort)
        waited = (time.monotonic() - t0) * 1000
        if st is None:
            if reason:
                return Confirmation(False, "aborted", waited, {"reason": reason})
            last = self.store.snapshot()
            return Confirmation(False, "confirmation_timeout", waited, {
                "slot_now": last.hand[slot].card if len(last.hand) > slot else None,
                "last_frame": last.frame_index, "last_frame_age_s": round(last.age_s(), 3),
                "recent_changes": list((last.rotation or {}).get("recent_changes", []))[-4:]})
        ch = self.find_change(st, card, slot, t_click)
        return Confirmation(True, "confirmed", waited, {
            "change": ch, "frame": st.frame_index, "slot_now": st.hand[slot].card if len(st.hand) > slot else None,
            "elixir_before": None if elixir_before is None else round(elixir_before, 2),
            "elixir_after": None if st.elixir is None else round(st.elixir, 2)})
