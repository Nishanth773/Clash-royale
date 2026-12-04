"""Command history and lifecycle, built only from real runtime log records.

Lifecycle of one command:
  received -> interpreted -> (GameState checked, validated) -> pending -> executing ->
  completed | failed | rejected | cancelled          (Mode B: execution)
  received -> interpreted -> valid | rejected         (Mode A: recommendation only)

"completed" is set ONLY when the executor logs ``confirmation == "confirmed"``, i.e. the
vision pipeline saw the card leave its slot after the click.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Optional

PENDING, VALID, REJECTED, EXECUTING, COMPLETED, FAILED, CANCELLED = (
    "pending", "valid", "rejected", "executing", "completed", "failed", "cancelled")
CONTROL = "control"


@dataclass
class CommandEntry:
    action: str
    card: Optional[str] = None
    position: Optional[str] = None
    status: str = PENDING
    validation: Optional[str] = None
    result: Optional[str] = None
    detail: str = ""
    action_id: Optional[str] = None
    slot: Optional[int] = None
    confidence: Optional[float] = None
    steps: list[tuple[str, float]] = field(default_factory=list)  # (step, timestamp)

    def step(self, name: str, t: Optional[float] = None) -> None:
        self.steps.append((name, t or time.time()))


@dataclass
class PhraseEntry:
    id: int
    timestamp: float
    text: str
    source: str
    mode: str
    transcript_confidence: Optional[float] = None
    timings: dict = field(default_factory=dict)
    validation_ms: Optional[float] = None
    commands: list[CommandEntry] = field(default_factory=list)

    @property
    def summary_status(self) -> str:
        st = [c.status for c in self.commands if c.status != CONTROL]
        if not st:
            return CONTROL if self.commands else REJECTED
        for s in (EXECUTING, PENDING, FAILED, REJECTED, CANCELLED, COMPLETED, VALID):
            if s in st:
                return s
        return st[0]


class CommandHistory:
    def __init__(self, limit: int = 200) -> None:
        self.limit = limit
        self.phrases: list[PhraseEntry] = []
        self._by_action: dict[str, CommandEntry] = {}
        self._lock = threading.Lock()
        self._n = 0
        self.version = 0  # bumped on every change (the UI redraws when it moves)

    def _latest(self) -> Optional[PhraseEntry]:
        return self.phrases[-1] if self.phrases else None

    def _find(self, phrase: PhraseEntry, card, position, statuses=(PENDING,)) -> Optional[CommandEntry]:
        for c in phrase.commands:
            if c.card == card and c.position == position and c.status in statuses and c.action_id is None:
                return c
        return None

    def feed(self, rec: dict) -> None:
        with self._lock:
            self._feed(rec)
            self.version += 1

    def _feed(self, r: dict) -> None:
        ev = r.get("event")
        t = r.get("timestamp", time.time())
        if ev == "phrase":
            self._n += 1
            tr = r.get("transcript") or {}
            p = PhraseEntry(self._n, t, r.get("source_text", ""), r.get("source", "text"), r.get("mode", ""),
                            tr.get("confidence"), dict(r.get("timings_ms") or {}))
            for c in r.get("commands", []):
                e = CommandEntry(c["action"], c.get("card"), c.get("position"), confidence=c.get("confidence"))
                e.step("received", t)
                e.step("interpreted", t)
                if c["action"] in ("stop", "pause", "resume", "cancel") and c.get("verdict") == "executable":
                    e.status, e.validation, e.result = CONTROL, "executable", "applied"
                elif c.get("verdict") != "executable":
                    e.status, e.validation = REJECTED, c.get("verdict")
                    e.detail = "; ".join(c.get("reasons") or []) or f"Phase 1: {c.get('verdict')}"
                p.commands.append(e)
            if not p.commands:
                e = CommandEntry("none", status=REJECTED, validation="no_command", detail="no command understood")
                p.commands.append(e)
            self.phrases.append(p)
            del self.phrases[: max(0, len(self.phrases) - self.limit)]
            return
        p = self._latest()
        if ev in ("submitted", "recommendation") and p is not None:
            p.validation_ms = r.get("validation_ms")
        if ev == "recommendation" and p is not None:  # Mode A
            deploys = [c for c in p.commands if c.status not in (CONTROL,) and c.validation != "needs_clarification"]
            for rec in r.get("recommendations", []):
                if rec.get("status") == "control":
                    continue
                e = next((c for c in deploys if c.card == rec.get("card") and c.validation is None), None) or \
                    next((c for c in p.commands if c.card == rec.get("card")), None)
                if e is None:
                    e = CommandEntry(rec.get("action", "deploy"), rec.get("card"), rec.get("position"))
                    p.commands.append(e)
                e.validation, e.slot = rec.get("status"), rec.get("slot")
                e.position = rec.get("position") or e.position
                e.status = VALID if rec.get("ok") else REJECTED
                e.result = "recommendation only"
                e.detail = "; ".join(rec.get("reasons", []))
                e.step("gamestate_checked", t)
            return
        if ev == "planned" and p is not None:
            e = self._find(p, r.get("card"), r.get("position"), (PENDING,)) or self._find(p, r.get("card"), None) \
                or next((c for c in p.commands if c.action == "correct" and c.action_id is None and c.status == PENDING), None)
            if e is None:
                e = CommandEntry(r.get("action", "deploy"), r.get("card"), r.get("position"))
                p.commands.append(e)
            e.card, e.position, e.action_id = r.get("card"), r.get("position"), r.get("action_id")
            e.validation, e.slot, e.status = r.get("validation"), r.get("slot"), PENDING
            e.detail = "queued"
            e.step("gamestate_checked", t)
            e.step("validated", t)
            if e.action_id:
                self._by_action[e.action_id] = e
            return
        if ev == "rejected" and p is not None and r.get("batch_id"):
            e = self._find(p, r.get("card"), r.get("position")) or self._find(p, r.get("card"), None) \
                or next((c for c in p.commands if c.status == PENDING and c.action_id is None), None)
            if e is None:
                e = CommandEntry(r.get("action", "deploy"), r.get("card"), r.get("position"))
                p.commands.append(e)
            e.status, e.validation = REJECTED, r.get("validation")
            e.result = r.get("failure_reason")
            e.detail = "; ".join(r.get("reasons") or []) or str(r.get("failure_reason"))
            e.step("gamestate_checked", t)
            return
        aid = r.get("action_id")
        e = self._by_action.get(aid) if aid else None
        if ev == "executing" and e is not None:
            e.status, e.detail = EXECUTING, f"playing slot {r.get('slot')}"
            e.slot = r.get("slot")
            e.step("execution_started", t)
        elif ev == "action" and e is not None:
            res = r.get("result")
            e.validation = r.get("validation") or e.validation
            e.result = res
            if res == "executed":
                if r.get("confirmation") == "confirmed":
                    e.status, e.detail = COMPLETED, "confirmed by vision"
                else:
                    e.status, e.detail = FAILED, str(r.get("confirmation"))
            elif res == "rejected":
                e.status = REJECTED
                e.detail = "; ".join(r.get("reasons") or []) or str(r.get("failure_reason"))
            elif res == "deferred":
                e.status, e.detail = PENDING, "paused; will be re-validated"
            elif res == "aborted" and r.get("failure_reason") in ("stop", "cancel", "shutdown"):
                e.status, e.detail = CANCELLED, f"aborted by {r.get('failure_reason')}"
            elif res == "skipped" and r.get("failure_reason") == "duplicate_action":
                e.status, e.detail = REJECTED, "duplicate action"
            else:
                e.status = FAILED
                e.detail = str(r.get("failure_reason") or (r.get("execution") or {}).get("message", ""))
            e.step(e.status, t)
        elif ev == "skipped" and e is not None:
            e.status, e.result, e.detail = CANCELLED, "skipped", str(r.get("failure_reason"))
            e.step(CANCELLED, t)
        elif ev == "control":
            for d in r.get("discarded", []):
                c = self._by_action.get(d)
                if c is not None and c.status in (PENDING, VALID):
                    c.status, c.result, c.detail = CANCELLED, r.get("control"), f"discarded by {r.get('control')}"
                    c.step(CANCELLED, t)

    # ------------------------------------------------------------ views
    def snapshot(self) -> list[PhraseEntry]:
        import copy

        with self._lock:
            return copy.deepcopy(self.phrases)

    def latest(self) -> Optional[PhraseEntry]:
        import copy

        with self._lock:
            return copy.deepcopy(self.phrases[-1]) if self.phrases else None
