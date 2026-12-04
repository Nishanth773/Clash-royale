"""GameState: one snapshot of everything the vision pipeline knows.

Every field comes from analysing a captured frame. ``GameStateStore`` holds
the latest snapshot for other threads (voice, later the queue and HUD).
"""

from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional


@dataclass
class CardSlotState:
    index: int  # 0-3 left to right; -1 = next-card preview
    card: Optional[str]
    confidence: float
    dimmed: bool = False  # drawn darker: looks unaffordable
    rect: Optional[dict] = None  # in frame pixels
    candidates: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"index": self.index, "card": self.card, "confidence": round(self.confidence, 3),
                "dimmed": self.dimmed, "rect": self.rect, "candidates": self.candidates}


@dataclass
class GameState:
    # connection
    connection: str = "disconnected"  # connected | no_window | no_gameplay | stale | disconnected
    target: str = "simulator"  # simulator | original (Phase 5: which game the frames come from)
    capture_source: str = ""  # window | monitor | region | file:... | array
    screen_resolution: Optional[tuple[int, int]] = None  # size of the captured frame
    capture_origin: tuple[int, int] = (0, 0)  # desktop position of frame pixel (0, 0)
    screen_status: str = "no_game"  # gameplay | overlay | partial | no_game
    screen_confidence: float = 0.0
    # cards
    hand: list[CardSlotState] = field(default_factory=list)
    next_card: Optional[CardSlotState] = None
    hand_confidence: float = 0.0  # weakest of the four slots
    rotation: dict = field(default_factory=dict)
    # elixir
    elixir: Optional[float] = None
    elixir_whole: Optional[int] = None
    elixir_confidence: float = 0.0
    elixir_detail: dict = field(default_factory=dict)
    # arena
    arena: Optional[dict] = None
    river: Optional[dict] = None
    bridges: list[dict] = field(default_factory=list)
    towers: dict[str, dict] = field(default_factory=dict)
    positions: dict[str, dict] = field(default_factory=dict)
    position_source: str = "none"
    mapping_confidence: float = 0.0
    # bookkeeping
    frame_index: int = 0
    frame_timestamp: float = 0.0  # when the frame was captured
    updated_at: float = 0.0  # when this state was produced
    latency_ms: dict[str, float] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    @property
    def connected(self) -> bool:
        return self.connection == "connected"

    @property
    def in_gameplay(self) -> bool:
        return self.screen_status == "gameplay"

    def age_s(self, now: Optional[float] = None) -> float:
        return (now or time.time()) - self.frame_timestamp if self.frame_timestamp else float("inf")

    def slot_of(self, card: str) -> Optional[CardSlotState]:
        return next((s for s in self.hand if s.card == card), None)

    @property
    def hand_names(self) -> list[Optional[str]]:
        return [s.card for s in self.hand]

    def to_dict(self) -> dict:
        r = lambda v: None if v is None else round(v, 3)  # noqa: E731
        return {
            "target": self.target,
            "connection": self.connection, "connected": self.connected, "capture_source": self.capture_source,
            "screen_resolution": list(self.screen_resolution) if self.screen_resolution else None,
            "capture_origin": list(self.capture_origin), "screen_status": self.screen_status,
            "screen_confidence": r(self.screen_confidence),
            "hand": [s.to_dict() for s in self.hand], "next_card": self.next_card.to_dict() if self.next_card else None,
            "hand_confidence": r(self.hand_confidence), "rotation": self.rotation,
            "elixir": r(self.elixir), "elixir_whole": self.elixir_whole, "elixir_confidence": r(self.elixir_confidence),
            "elixir_detail": self.elixir_detail,
            "arena": self.arena, "river": self.river, "bridges": self.bridges, "towers": self.towers,
            "positions": self.positions, "position_source": self.position_source,
            "mapping_confidence": r(self.mapping_confidence),
            "frame_index": self.frame_index, "frame_timestamp": self.frame_timestamp, "updated_at": self.updated_at,
            "latency_ms": {k: round(v, 2) for k, v in self.latency_ms.items()}, "issues": list(self.issues),
        }


class GameStateStore:
    """Thread-safe holder of the latest GameState."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = GameState()
        self._listeners: list[Callable[[GameState], None]] = []
        self.updates = 0

    def update(self, state: GameState) -> None:
        with self._lock:
            self._state = state
            self.updates += 1
        for cb in list(self._listeners):
            try:
                cb(state)
            except Exception:  # a broken listener must not stop vision
                pass

    def snapshot(self) -> GameState:
        with self._lock:
            return copy.deepcopy(self._state)

    def add_listener(self, cb: Callable[[GameState], None]) -> None:
        self._listeners.append(cb)

    def mark(self, connection: str, issue: Optional[str] = None) -> None:
        """Change only the connection status (e.g. capture failed, frames stopped)."""
        with self._lock:
            s = copy.deepcopy(self._state)
            s.connection = connection
            if issue and issue not in s.issues:
                s.issues.append(issue)
            s.updated_at = time.time()
            self._state = s
