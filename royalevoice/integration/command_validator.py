"""Validates Phase 1 commands against the vision GameState.

Output is a RECOMMENDATION. Nothing in Phase 2 taps, clicks or deploys:
every recommendation carries ``"execute": false``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

from ..config import Catalog, load_catalog
from ..game.game_state import CardSlotState, GameState
from ..intelligence.validator import CommandValidator as Phase1Validator
from .phase1_adapter import IncomingCommand


class Status(str, Enum):
    VALID = "valid"
    CARD_UNAVAILABLE = "card_unavailable"
    INSUFFICIENT_ELIXIR = "insufficient_elixir"
    UNKNOWN_POSITION = "unknown_position"
    INVALID_PLACEMENT = "invalid_placement"
    LOW_RECOGNITION_CONFIDENCE = "low_recognition_confidence"
    SIMULATOR_DISCONNECTED = "simulator_disconnected"
    STALE_STATE = "stale_state"
    NOT_IN_GAMEPLAY = "not_in_gameplay"
    NOT_EXECUTABLE = "not_executable"  # Phase 1 already refused / asked for clarification
    CONTROL = "control"  # pause / stop / resume / cancel: passed through for Phase 3
    NOTHING_TO_CORRECT = "nothing_to_correct"


@dataclass
class Thresholds:
    min_card_confidence: float = 0.35
    min_elixir_confidence: float = 0.5
    min_mapping_confidence: float = 0.5
    max_state_age_s: float = 1.0
    elixir_per_second: float = 1 / 2.8  # used only to estimate waiting time


@dataclass
class ActionRecommendation:
    status: Status
    action: str
    card: Optional[str] = None
    slot: Optional[int] = None
    position: Optional[str] = None
    target: Optional[dict] = None  # u, v, x, y, screen_x, screen_y
    elixir: dict = field(default_factory=dict)
    card_confidence: Optional[float] = None
    reasons: list[str] = field(default_factory=list)
    scope: Optional[str] = None
    source_text: str = ""
    state_frame: int = 0
    state_age_ms: float = 0.0
    projected: bool = False  # evaluated against the state expected after earlier commands in the phrase

    @property
    def ok(self) -> bool:
        return self.status is Status.VALID

    def to_dict(self) -> dict:
        return {
            "status": self.status.value, "ok": self.ok, "action": self.action, "card": self.card,
            "slot": self.slot, "position": self.position, "target": self.target, "elixir": self.elixir,
            "card_confidence": None if self.card_confidence is None else round(self.card_confidence, 3),
            "scope": self.scope, "reasons": list(self.reasons), "source_text": self.source_text,
            "state_frame": self.state_frame, "state_age_ms": round(self.state_age_ms, 1),
            "projected": self.projected, "mode": "recommendation_only", "execute": False,
        }


class GameStateValidator:
    def __init__(self, catalog: Optional[Catalog] = None, thresholds: Optional[Thresholds] = None) -> None:
        self.catalog = catalog or load_catalog()
        self.t = thresholds or Thresholds()
        self._placement = Phase1Validator(self.catalog)
        self.last_deploy: Optional[IncomingCommand] = None

    # ------------------------------------------------------------------ one
    def evaluate(self, cmd: IncomingCommand, state: GameState, now: Optional[float] = None,
                 elixir_override: Optional[float] = None, hand_override: Optional[list] = None,
                 projected: bool = False) -> ActionRecommendation:
        now = now or time.time()
        rec = ActionRecommendation(Status.VALID, cmd.action, cmd.card, None, cmd.position, scope=cmd.scope,
                                   source_text=cmd.text, state_frame=state.frame_index,
                                   state_age_ms=state.age_s(now) * 1000 if state.frame_timestamp else -1,
                                   projected=projected)
        if not cmd.executable:
            rec.status = Status.NOT_EXECUTABLE
            rec.reasons = [r.get("message", r.get("code", "")) for r in cmd.reasons] or [f"Phase 1 verdict: {cmd.verdict}"]
            return rec
        if cmd.action in ("pause", "stop", "resume", "cancel"):
            rec.status = Status.CONTROL
            rec.reasons = [f"{cmd.action} is a control command; Phase 3's queue applies it"]
            return rec
        if cmd.action == "correct":
            if self.last_deploy is None:
                rec.status = Status.NOTHING_TO_CORRECT
                rec.reasons = ["no earlier deploy command to correct"]
                return rec
            base = self.last_deploy
            cmd = IncomingCommand("deploy", cmd.card or base.card, cmd.position or base.position, None,
                                  "executable", base.priority, min(cmd.confidence, base.confidence),
                                  text=f"{base.text} | {cmd.text}")
            rec.action, rec.card, rec.position = "deploy", cmd.card, cmd.position
            rec.reasons.append("correction applied to the previous command")
            issues = self._placement.check_placement(cmd.card, cmd.position)
            if issues:
                rec.status = Status.INVALID_PLACEMENT
                rec.reasons += [i.message for i in issues]
                return rec
        if cmd.action != "deploy":
            rec.status = Status.NOT_EXECUTABLE
            rec.reasons.append(f"unknown action {cmd.action!r}")
            return rec
        self.last_deploy = cmd
        return self._evaluate_deploy(cmd, state, rec, now, elixir_override, hand_override)

    def _evaluate_deploy(self, cmd, state: GameState, rec, now, elixir_override, hand_override):
        fail: list[tuple[Status, str]] = []
        # 1. connection / freshness / screen
        if not state.connected and state.connection != "stale":
            what = "game" if state.target == "original" else "simulator"
            fail.append((Status.SIMULATOR_DISCONNECTED, f"{what} connection: {state.connection}"))
        if state.connection == "stale" or state.age_s(now) > self.t.max_state_age_s:
            fail.append((Status.STALE_STATE, f"game state is {state.age_s(now):.1f}s old"))
        if state.screen_status != "gameplay":
            fail.append((Status.NOT_IN_GAMEPLAY, f"screen status is '{state.screen_status}'"))
        # 2. position
        pos = state.positions.get(cmd.position) if cmd.position else None
        if pos is None:
            fail.append((Status.UNKNOWN_POSITION, f"position {cmd.position!r} is not mapped on screen"))
        else:
            rec.target = {k: pos[k] for k in ("u", "v", "x", "y", "screen_x", "screen_y")}
            if state.mapping_confidence < self.t.min_mapping_confidence:
                fail.append((Status.LOW_RECOGNITION_CONFIDENCE, f"arena mapping confidence {state.mapping_confidence:.2f}"))
        info = self.catalog.card(cmd.card) if cmd.card else None
        if info and pos and pos["side"] == "enemy" and not info.deploy_anywhere:
            fail.append((Status.INVALID_PLACEMENT, f"{info.name} can't be placed on the enemy side"))
        # 3. card in the detected hand
        hand = hand_override if hand_override is not None else state.hand
        slot = next((s for s in hand if s.card == cmd.card), None)
        if slot is not None:
            rec.slot, rec.card_confidence = slot.index, slot.confidence
            if slot.confidence < self.t.min_card_confidence:
                fail.append((Status.LOW_RECOGNITION_CONFIDENCE, f"{cmd.card} recognised with only {slot.confidence:.2f}"))
        else:
            unreadable = [s.index for s in hand if s.card is None]
            if len(hand) < 4 or unreadable:
                fail.append((Status.LOW_RECOGNITION_CONFIDENCE,
                             f"{cmd.card} not seen, and slots {unreadable or 'all'} could not be read"))
            else:
                fail.append((Status.CARD_UNAVAILABLE, f"{cmd.card} is not in hand (hand: {[s.card for s in hand]})"))
        # 4. elixir
        cost = info.elixir if info else None
        have = elixir_override if elixir_override is not None else state.elixir
        rec.elixir = {"cost": cost, "available": None if have is None else round(have, 2),
                      "confidence": round(state.elixir_confidence, 3)}
        if have is None or state.elixir_confidence < self.t.min_elixir_confidence:
            fail.append((Status.LOW_RECOGNITION_CONFIDENCE, f"elixir unreadable (confidence {state.elixir_confidence:.2f})"))
        elif cost is not None and have + 1e-6 < cost:
            wait = (cost - have) / self.t.elixir_per_second
            rec.elixir["wait_s"] = round(wait, 1)
            fail.append((Status.INSUFFICIENT_ELIXIR, f"needs {cost}, have {have:.1f} (about {wait:.1f}s)"))
        if cost is not None and have is not None:
            rec.elixir["after"] = round(have - cost, 2)
        if fail:
            order = [Status.SIMULATOR_DISCONNECTED, Status.STALE_STATE, Status.NOT_IN_GAMEPLAY, Status.UNKNOWN_POSITION,
                     Status.INVALID_PLACEMENT, Status.LOW_RECOGNITION_CONFIDENCE, Status.CARD_UNAVAILABLE,
                     Status.INSUFFICIENT_ELIXIR]
            rec.status = min((s for s, _ in fail), key=order.index)
        rec.reasons += [m for _, m in fail] or [f"{cmd.card} is in slot {rec.slot}, elixir ok, {cmd.position} mapped"]
        return rec

    # --------------------------------------------------------- a whole phrase
    def evaluate_all(self, cmds: list[IncomingCommand], state: GameState,
                     now: Optional[float] = None) -> list[ActionRecommendation]:
        """'Valkyrie middle then Fireball the bridge': later commands are checked
        against the elixir and hand expected after the earlier ones."""
        out = []
        elixir = state.elixir
        hand = list(state.hand)
        projected = False
        for c in cmds:
            r = self.evaluate(c, state, now, elixir if projected else None, hand if projected else None, projected)
            out.append(r)
            if r.action == "deploy" and r.status in (Status.VALID, Status.INSUFFICIENT_ELIXIR) and r.slot is not None:
                cost = r.elixir.get("cost") or 0
                elixir = max(0.0, (elixir or 0) - cost) if r.ok else elixir
                if r.ok:  # the next card takes the played slot
                    nxt = state.next_card
                    hand = [CardSlotState(s.index, nxt.card if nxt else None, nxt.confidence if nxt else 0.0)
                            if s.index == r.slot else s for s in hand]
                    projected = True
        return out
