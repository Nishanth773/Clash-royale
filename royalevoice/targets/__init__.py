"""Phase 5: game targets. The app works with one target at a time:

- ``simulator``: the RoyaleVoice Training Simulator (Phases 2 to 4). Vision calibrated,
  execution allowed (Phase 3 executor, locked to the simulator's window title).
- ``original``: the original Clash Royale. Read-only: window detection, capture, and
  recommendations. No input path exists for it (Supercell ToS section 1.1).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from ..game.game_state import GameState
from ..vision.screen_capture import Frame

SIMULATOR, ORIGINAL = "simulator", "original"


@dataclass(frozen=True)
class GameTarget:
    key: str
    label: str
    execution_allowed: bool
    execution_note: str = ""


TARGETS = {
    SIMULATOR: GameTarget(SIMULATOR, "Training Simulator", True),
    ORIGINAL: GameTarget(ORIGINAL, "Original Clash Royale", False, ""),
}


def get_target(key: str) -> GameTarget:
    from .original import EXECUTION_BLOCKED_REASON

    if key == ORIGINAL:
        return GameTarget(ORIGINAL, "Original Clash Royale", False, EXECUTION_BLOCKED_REASON)
    if key == SIMULATOR:
        return TARGETS[SIMULATOR]
    raise ValueError(f"unknown game target {key!r} (use 'simulator' or 'original')")


def observe_state(frame: Frame, capture_errors_in_row: int = 0, now: Optional[float] = None) -> GameState:
    """GameState for an original-game frame while its vision is NOT calibrated (before Stage B).

    Nothing is recognised: hand, elixir, arena and positions stay empty (Unknown), so the
    validator rejects every command with ``not_in_gameplay``. Simulator templates and colour
    thresholds are deliberately not applied to real-game pixels.
    """
    import time

    from ..game.simulator_connection import ConnectionPolicy, connection_status

    meta = frame.meta or {}
    st = GameState(target=ORIGINAL, capture_source=frame.source, screen_resolution=frame.size,
                   capture_origin=frame.origin, screen_status="not_calibrated", frame_index=frame.index,
                   frame_timestamp=frame.timestamp)
    st.issues.append("original-game vision is not calibrated yet (Phase 5 Stage B): cards, elixir and arena "
                     "are Unknown")
    st.connection = connection_status(frame.source, st.screen_status, capture_errors_in_row, frame.timestamp,
                                      ConnectionPolicy(window_required=True), now)
    if meta.get("frozen"):
        st.connection = "stale"
        st.issues.append("the game picture has not changed for several seconds (frozen or paused)")
    if meta.get("black"):
        st.connection = "no_gameplay"
        st.issues.append("the captured game window is black: the host may block screen capture")
    if meta.get("covered_points"):
        st.issues.append(f"another window covers part of the game at {meta['covered_points']}")
    if meta.get("foreground") is False:
        st.issues.append("the game window is not in the foreground")
    st.latency_ms = {"capture": frame.grab_ms, "vision_total": 0.0}
    st.updated_at = time.time()
    st.latency_ms["frame_to_state"] = (st.updated_at - frame.timestamp) * 1000
    return st
