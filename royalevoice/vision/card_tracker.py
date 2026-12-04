"""Tracks the four-card hand over time: debounced changes and rotation.

Per-frame recognition can blink (a hand over the card, a half-drawn frame).
A slot only changes after the same new card is seen in ``confirm_frames``
consecutive frames. When a slot's card changes to the card previously shown
as NEXT, that is recorded as "card X was played from slot i". Nothing is
assumed about slot order: every slot is recognised independently.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from .card_detector import CardMatch, HandDetection


@dataclass
class SlotTrack:
    card: Optional[str] = None
    confidence: float = 0.0
    dimmed: bool = False
    since: float = 0.0
    _pending: Optional[str] = None
    _pending_n: int = 0


@dataclass
class CardChange:
    t: float
    slot: int  # 0-3, or -1 for the next-card preview
    old: Optional[str]
    new: Optional[str]
    played: Optional[str] = None  # inferred card that was played (when new == previous next)

    def to_dict(self) -> dict:
        return {"t": round(self.t, 3), "slot": self.slot, "old": self.old, "new": self.new, "played": self.played}


@dataclass
class RotationInfo:
    next_card: Optional[str]
    last_played: Optional[str]
    plays_seen: int
    cards_seen: list[str]
    predicted_queue: list[Optional[str]]  # after NEXT; None = not yet observed
    recent_changes: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"next_card": self.next_card, "last_played": self.last_played, "plays_seen": self.plays_seen,
                "cards_seen": self.cards_seen, "predicted_queue": self.predicted_queue,
                "recent_changes": self.recent_changes}


class CardTracker:
    def __init__(self, confirm_frames: int = 2, deck_size: int = 8) -> None:
        self.confirm_frames = max(1, confirm_frames)
        self.deck_size = deck_size
        self.reset()

    def reset(self) -> None:
        self.slots = [SlotTrack() for _ in range(4)]
        self.next = SlotTrack()
        self.changes: deque[CardChange] = deque(maxlen=50)
        self.play_order: list[str] = []  # oldest play first
        self.seen: dict[str, None] = {}

    def _step(self, track: SlotTrack, m: Optional[CardMatch], t: float) -> Optional[tuple[Optional[str], str]]:
        if m is None or m.card is None:
            track._pending, track._pending_n = None, 0
            return None  # unreadable this frame: keep the last confirmed card, never guess
        if m.card == track.card:
            track.confidence = m.confidence
            track.dimmed = m.dimmed
            track._pending, track._pending_n = None, 0
            return None
        if m.card == track._pending:
            track._pending_n += 1
        else:
            track._pending, track._pending_n = m.card, 1
        if track._pending_n >= self.confirm_frames or track.card is None and self.confirm_frames == 1:
            old = track.card
            track.card, track.confidence, track.dimmed, track.since = m.card, m.confidence, m.dimmed, t
            track._pending, track._pending_n = None, 0
            return old, m.card
        return None

    def update(self, hand: HandDetection, t: float) -> list[CardChange]:
        out: list[CardChange] = []
        prev_next = self.next.card
        for i, m in enumerate(hand.slots[:4]):
            ch = self._step(self.slots[i], m, t)
            if ch is None:
                continue
            old, new = ch
            played = old if (old is not None and new == prev_next) else None
            if played:
                self.play_order = [c for c in self.play_order if c != played] + [played]
            out.append(CardChange(t, i, old, new, played))
        chn = self._step(self.next, hand.next_card, t)
        if chn is not None:
            out.append(CardChange(t, -1, chn[0], chn[1]))
        for c in [s.card for s in self.slots] + [self.next.card]:
            if c:
                self.seen.setdefault(c, None)
        self.changes.extend(out)
        return out

    @property
    def hand(self) -> list[Optional[str]]:
        return [s.card for s in self.slots]

    def rotation(self) -> RotationInfo:
        in_view = set(self.hand) | {self.next.card}
        # queue after NEXT: cards seen but not visible, oldest play first; unknown ones first in unknown order
        waiting = [c for c in self.seen if c not in in_view]
        played = [c for c in self.play_order if c in waiting]
        unplayed = [c for c in waiting if c not in played]
        known = unplayed + played
        missing = max(0, (self.deck_size - 5) - len(known))
        queue: list[Optional[str]] = [None] * missing + known if unplayed or missing else known
        return RotationInfo(
            next_card=self.next.card,
            last_played=self.play_order[-1] if self.play_order else None,
            plays_seen=sum(1 for c in self.changes if c.played),
            cards_seen=list(self.seen),
            predicted_queue=queue[: max(0, self.deck_size - 5)],
            recent_changes=[c.to_dict() for c in list(self.changes)[-8:]],
        )
