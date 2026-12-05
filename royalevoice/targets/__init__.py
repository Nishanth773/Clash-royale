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


_VISION = None


def default_vision():
    """One OriginalVision per process (loads the user's card templates once)."""
    global _VISION
    if _VISION is None:
        from .original_vision import OriginalVision

        _VISION = OriginalVision()
    return _VISION


def observe_state(frame: Frame, capture_errors_in_row: int = 0, now: Optional[float] = None,
                  vision=None) -> GameState:
    """GameState for an original-game frame (Phase 5 Stage B, read-only).

    Reads the battle screen with layouts measured on the user's own captures: battle or not,
    elixir from the bar, the four cards (only with the user's own card templates; without them
    every card stays Unknown) and named arena positions. Simulator templates and colour
    thresholds are never applied to real-game pixels. ``vision=False`` turns reading off
    (everything Unknown, as before Stage B).
    """
    import math
    import time

    from ..game.game_state import CardSlotState
    from ..game.simulator_connection import ConnectionPolicy, connection_status

    meta = frame.meta or {}
    st = GameState(target=ORIGINAL, capture_source=frame.source, screen_resolution=frame.size,
                   capture_origin=frame.origin, screen_status="not_calibrated", frame_index=frame.index,
                   frame_timestamp=frame.timestamp)
    t0 = time.perf_counter()
    reading = None
    if vision is not False and not meta.get("black"):
        try:
            reading = (vision or default_vision()).read(frame.image)
        except Exception as e:  # vision must never take the app down
            st.issues.append(f"original-game vision failed: {type(e).__name__}: {e}")
    if reading is None:
        st.issues.append("original-game vision is off: cards, elixir and arena are Unknown")
    elif reading.viewport is None:
        st.screen_status = "no_game"
        st.issues.append("no game picture found inside the window")
    elif not reading.gameplay:
        st.screen_status = "no_game"
        st.screen_confidence = round(1 - reading.gameplay_score, 3)
        st.issues.append("no battle on screen (menu, chest, loading or an overlay)")
    else:
        from .original_vision import map_positions

        st.screen_status = "gameplay"
        st.screen_confidence = round(reading.gameplay_score, 3)
        if reading.elixir is not None:
            st.elixir = reading.elixir
            st.elixir_whole = int(math.floor(reading.elixir + 0.1))
            st.elixir_confidence = reading.elixir_confidence
            st.elixir_detail = dict(reading.detail.get("elixir") or {})
        for s in reading.slots:
            st.hand.append(CardSlotState(s.index, s.card, s.confidence, s.dimmed, s.rect.to_dict(), s.candidates))
        st.hand_confidence = min((s.confidence for s in st.hand), default=0.0)
        if reading.next_card is not None:
            n = reading.next_card
            st.next_card = CardSlotState(-1, n.card, n.confidence, False, n.rect.to_dict(), n.candidates)
        vision_obj = vision or default_vision()
        if not len(vision_obj.matcher):
            st.issues.append("no card templates yet: run scripts\\phase5_card_templates.py to teach the app "
                             "your cards (cards stay Unknown until then)")
        if reading.arena is not None:
            a = reading.arena
            st.arena = a.to_dict()
            st.positions = map_positions(a, frame.origin)
            st.position_source = "original_layout"
            st.mapping_confidence = 0.6  # fixed layout measured on the user's captures, not detected live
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
    st.latency_ms = {"capture": frame.grab_ms, "vision_total": (time.perf_counter() - t0) * 1000}
    st.updated_at = time.time()
    st.latency_ms["frame_to_state"] = (st.updated_at - frame.timestamp) * 1000
    return st
