"""Runs validated actions in the simulator, one at a time, on its own thread.

Per action (never skipped):
  emergency flags -> fresh GameState (newer than the last action) -> Phase 2
  GameStateValidator on that state -> exact simulator window -> emergency flags ->
  select card -> emergency flags -> place card -> visual confirmation -> log.

Controls (called from the voice/typed-input thread, take effect immediately):
  stop()    abort the action in flight, discard every queued action, pause
  cancel()  discard queued actions (all, the last one, or one card's)
  pause()   hold execution; an action already between its two clicks is undone and re-queued
  resume()  continue; the next action still needs a fresh state that passes validation
"""

from __future__ import annotations

import itertools
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Optional

from ..game.game_state import GameState, GameStateStore
from ..integration.command_validator import ActionRecommendation, GameStateValidator, Status
from ..integration.phase1_adapter import IncomingCommand
from .config import ExecutionConfig
from .confirmation import VisualConfirmer
from .exec_log import ExecutionLogger
from .simulator_adapter import SimulatorAdapter

CRITICAL_STATUSES = {Status.SIMULATOR_DISCONNECTED, Status.STALE_STATE, Status.NOT_IN_GAMEPLAY}
CONTROL_ACTIONS = ("stop", "pause", "cancel", "resume")


@dataclass
class PlannedAction:
    id: str
    batch_id: str
    index: int
    card: str
    position: str
    source_text: str
    plan: dict  # the recommendation made when the phrase arrived (projected elixir / hand)
    created_at: float = field(default_factory=time.time)
    requeues: int = 0


class ActionExecutor:
    def __init__(self, adapter: SimulatorAdapter, store: GameStateStore, config: ExecutionConfig,
                 logger: ExecutionLogger, catalog=None, confirmer: Optional[VisualConfirmer] = None) -> None:
        if not config.enabled:
            raise PermissionError("simulator execution is disabled (enable it with --execute or execution.json)")
        self.adapter = adapter
        self.store = store
        self.cfg = config
        self.log = logger
        self.validator = GameStateValidator(catalog, config.thresholds())  # fresh checks before each action
        self.planner = GameStateValidator(catalog, config.thresholds())  # phrase-level projection, corrections
        self.confirmer = confirmer or VisualConfirmer(store)
        self._cond = threading.Condition()
        self._queue: deque[PlannedAction] = deque()
        self._paused = False
        self._stop_gen = 0  # bumped by STOP: anything started before is aborted
        self._cancelled: set[str] = set()
        self._voice_failed: Optional[str] = None
        self._current: Optional[PlannedAction] = None
        self._busy = False
        self._shutdown = False
        self._thread: Optional[threading.Thread] = None
        self._ids = itertools.count(1)
        self._seen_keys: set[str] = set()
        self.executed_ids: set[str] = set()
        self._barrier_t = 0.0  # the next action needs a frame captured after this time
        self._executed_by_batch: dict[str, list[str]] = {}
        self._last_deploy_batch: Optional[str] = None  # phrase that last asked for a deploy

    # ================================================================ lifecycle
    def start(self) -> None:
        self._thread = threading.Thread(target=self._loop, name="rv-executor", daemon=True)
        self._thread.start()

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._cond:
            self._shutdown = True
            self._stop_gen += 1
            self._queue.clear()
            self._cond.notify_all()
        if self._thread:
            self._thread.join(timeout)

    def wait_idle(self, timeout: float = 30.0) -> bool:
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._queue and not self._paused or self._busy:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(min(left, 0.05))
        return True

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def pending(self) -> list[PlannedAction]:
        with self._cond:
            return list(self._queue)

    # ================================================================ controls
    def stop(self, reason: str = "stop") -> int:
        with self._cond:
            dropped = [a.id for a in self._queue]
            self._queue.clear()
            self._stop_gen += 1
            self._paused = True
            self._cond.notify_all()
        self.log.write({"event": "control", "control": "stop", "reason": reason, "discarded": dropped,
                        "in_flight": self._current.id if self._current else None})
        return len(dropped)

    def cancel(self, scope: Optional[str] = "all") -> int:
        with self._cond:
            if scope in (None, "all", "ambiguous"):
                hit = list(self._queue)
                if self._current:
                    self._cancelled.add(self._current.id)
            elif scope == "last":
                hit = [self._queue[-1]] if self._queue else ([self._current] if self._current else [])
                if not self._queue and self._current:
                    self._cancelled.add(self._current.id)
            else:
                hit = [a for a in self._queue if a.card == scope]
                if self._current and self._current.card == scope:
                    self._cancelled.add(self._current.id)
            for a in hit:
                if a in self._queue:
                    self._queue.remove(a)
            self._cond.notify_all()
        self.log.write({"event": "control", "control": "cancel", "scope": scope, "discarded": [a.id for a in hit]})
        return len(hit)

    def pause(self) -> None:
        with self._cond:
            self._paused = True
            self._cond.notify_all()
        self.log.write({"event": "control", "control": "pause", "queued": [a.id for a in self.pending]})

    def resume(self) -> None:
        with self._cond:
            self._paused = False
            self._voice_failed = None
            self._barrier_t = time.time()  # re-check the game on a frame captured after the resume
            self._cond.notify_all()
        self.log.write({"event": "control", "control": "resume", "queued": [a.id for a in self.pending],
                        "note": "every queued action is re-validated on a fresh frame"})

    def voice_failed(self, reason: str) -> None:
        """The microphone or voice engine failed: never keep executing blindly."""
        self._voice_failed = reason
        if self.cfg.stop_on_voice_error:
            self.stop(f"voice_failure: {reason}")

    def apply_control(self, cmd: IncomingCommand) -> None:
        if cmd.action == "stop":
            self.stop("voice STOP")
        elif cmd.action == "cancel":
            self.cancel(cmd.scope or cmd.card or "all")
        elif cmd.action == "pause":
            self.pause()
        elif cmd.action == "resume":
            self.resume()

    # ================================================================ intake
    def submit(self, cmds: list[IncomingCommand], source_text: str, key: Optional[str] = None) -> Optional[str]:
        """Queue one phrase. ``cmds`` must be in Phase 1 dispatch order (commands_from_phase1).
        Controls are applied at once; deploys are planned against the current state with
        projected elixir/hand and queued. Returns the batch id, or None for a duplicate phrase."""
        if key is not None:
            if key in self._seen_keys:
                self.log.write({"event": "duplicate_phrase", "source_text": source_text, "key": key})
                return None
            self._seen_keys.add(key)
        batch_id = f"b{next(self._ids)}"
        for c in cmds:  # STOP/CANCEL/PAUSE/RESUME first (they are first in dispatch order)
            if c.executable and c.action in CONTROL_ACTIONS:
                self.apply_control(c)
        state = self.store.snapshot()
        recs = self.planner.evaluate_all(cmds, state)
        queued = []
        for i, (c, r) in enumerate(zip(cmds, recs)):
            if c.action in CONTROL_ACTIONS and c.executable:
                continue
            base = {"event": "planned", "batch_id": batch_id, "source_text": source_text, "action": r.action,
                    "card": r.card, "position": r.position, "slot": r.slot,
                    "elixir_available": r.elixir.get("available"), "validation": r.status.value,
                    "reasons": r.reasons, "projected": r.projected}
            played = self._executed_by_batch.get(self._last_deploy_batch or "")
            if c.action == "correct" and played:
                self.log.write({**base, "event": "rejected", "result": "rejected",
                                "failure_reason": "correction_after_execution",
                                "reasons": [f"{', '.join(played)} was already played; "
                                            "a played card can't be taken back"]})
                continue
            if r.action != "deploy" or r.status is not Status.VALID:
                self.log.write({**base, "event": "rejected", "result": "rejected", "failure_reason": r.status.value})
                if r.status in CRITICAL_STATUSES:
                    break
                continue
            if c.action == "correct":  # replace a still-queued deploy of the corrected card
                with self._cond:
                    for a in [a for a in self._queue if a.card in (r.card, c.card)]:
                        self._queue.remove(a)
            a = PlannedAction(f"{batch_id}.{i}", batch_id, i, r.card, r.position, source_text, r.to_dict())
            queued.append(a)
            self.log.write({**base, "action_id": a.id})
        if queued:
            self._last_deploy_batch = batch_id
        with self._cond:
            self._queue.extend(queued)
            self._cond.notify_all()
        return batch_id

    # ================================================================ worker
    def _abort_reason(self, action: PlannedAction, gen: int) -> Optional[str]:
        if self._shutdown:
            return "shutdown"
        if self._stop_gen != gen:
            return "stop"
        if action.id in self._cancelled:
            return "cancel"
        if self._voice_failed and self.cfg.stop_on_voice_error:
            return "voice_failure"
        if self._paused:
            return "paused"
        return None

    def _loop(self) -> None:
        while True:
            with self._cond:
                while not self._shutdown and (self._paused or not self._queue):
                    self._cond.wait(0.1)
                if self._shutdown:
                    return
                action = self._queue.popleft()
                self._current, self._busy = action, True
                gen = self._stop_gen
            try:
                critical = self._run(action, gen)
                if critical and self.cfg.stop_on_critical_failure:
                    self._drop_batch(action, critical)
            except Exception as e:  # never die silently: log and drop the phrase
                self.log.write({"event": "error", "action_id": action.id, "failure_reason": f"{type(e).__name__}: {e}"})
                self._drop_batch(action, "executor_error")
            finally:
                with self._cond:
                    self._current, self._busy = None, False
                    self._cond.notify_all()

    def _drop_batch(self, action: PlannedAction, why: str) -> None:
        with self._cond:
            rest = [a for a in self._queue if a.batch_id == action.batch_id]
            for a in rest:
                self._queue.remove(a)
        for a in rest:
            self.log.write({"event": "skipped", "action_id": a.id, "batch_id": a.batch_id, "card": a.card,
                            "position": a.position, "source_text": a.source_text, "result": "skipped",
                            "failure_reason": f"earlier action {action.id} failed: {why}"})

    def _record(self, action: PlannedAction, **kw) -> dict:
        return self.log.write({"event": "action", "action_id": action.id, "batch_id": action.batch_id,
                               "source_text": action.source_text, "card": action.card,
                               "position": action.position, "plan": action.plan.get("status"), **kw})

    def _run(self, action: PlannedAction, gen: int) -> Optional[str]:
        """Returns the reason for a critical failure (stops the rest of the phrase), else None."""
        abort = lambda: self._abort_reason(action, gen)  # noqa: E731
        if action.id in self.executed_ids:
            self._record(action, result="skipped", failure_reason="duplicate_action")
            return None
        reason = abort()
        if reason:
            return self._aborted(action, reason, before_input=True)
        # 1. a frame captured after the previous action (and after the phrase arrived)
        after = max(self._barrier_t, action.created_at)
        fresh = self.confirmer.wait_fresh(after, self.cfg.fresh_state_timeout_s, abort)
        reason = abort()
        if reason:
            return self._aborted(action, reason, before_input=True)
        if fresh is None:
            self._record(action, result="rejected", validation="stale_state",
                         failure_reason="no_fresh_state", reasons=[f"no new frame within {self.cfg.fresh_state_timeout_s}s"])
            return "no_fresh_state"
        state = self.store.snapshot()
        # 2. Phase 2 validation on that state (connection, gameplay, age, card, confidence, elixir, position)
        cmd = IncomingCommand("deploy", action.card, action.position, None, "executable", 0, 1.0, text=action.source_text)
        rec = self.validator.evaluate(cmd, state)
        info = self._state_info(state, rec)
        if rec.status is not Status.VALID:
            self._record(action, result="rejected", validation=rec.status.value, reasons=rec.reasons,
                         failure_reason=rec.status.value, **info)
            return rec.status.value if rec.status in CRITICAL_STATUSES else None
        slot = state.hand[rec.slot]
        if not slot.rect:
            self._record(action, result="rejected", validation="valid", failure_reason="slot_not_located", **info)
            return "slot_not_located"
        moved = self._window_moved(state)
        if moved:
            self._record(action, result="refused", validation="valid", failure_reason="window_changed",
                         reasons=[moved], **info)
            self._barrier_t = time.time()
            return "window_changed"
        ox, oy = state.capture_origin
        slot_xy = (ox + slot.rect["x"] + slot.rect["w"] / 2, oy + slot.rect["y"] + slot.rect["h"] / 2)
        target_xy = (rec.target["screen_x"], rec.target["screen_y"])
        # 3. input (the adapter re-checks the exact window before each click; abort is checked between clicks)
        self.log.write({"event": "executing", "action_id": action.id, "batch_id": action.batch_id,
                        "card": action.card, "position": action.position, "slot": rec.slot,
                        "elixir_available": rec.elixir.get("available"), "card_confidence": rec.card_confidence})
        res = self.adapter.play(slot_xy, target_xy, abort)
        info.update(slot_xy=[round(v) for v in slot_xy], target_xy=[round(v) for v in target_xy])
        if res.status == "aborted":
            return self._aborted(action, res.code, before_input=not res.clicks, execution=res.to_dict(), **info)
        if not res.executed:
            self._record(action, result=res.status, validation="valid", execution=res.to_dict(),
                         failure_reason=res.code, **info)
            self._barrier_t = time.time()
            return res.code
        self.executed_ids.add(action.id)  # never sent again, whatever happens next
        self._executed_by_batch.setdefault(action.batch_id, []).append(action.card)
        # 4. visual confirmation from the vision pipeline
        conf = self.confirmer.confirm_play(action.card, rec.slot, res.t_place, self.cfg.confirm_timeout_s,
                                           state.elixir, lambda: "shutdown" if self._shutdown else None)
        self._barrier_t = time.time() if not conf.confirmed else conf.evidence.get("change", {}).get("t", time.time())
        self._record(action, result="executed", validation="valid", execution=res.to_dict(),
                     confirmation=conf.result, confirmation_detail=conf.to_dict(),
                     failure_reason=None if conf.confirmed else conf.result, **info)
        return None if conf.confirmed else conf.result

    def _aborted(self, action: PlannedAction, reason: str, before_input: bool, **kw) -> Optional[str]:
        if reason == "paused" and action.requeues < 3:  # nothing was played: run it again after RESUME
            action.requeues += 1
            with self._cond:
                self._queue.appendleft(action)
            self._record(action, result="deferred", failure_reason="paused", **kw)
            return None
        self._record(action, result="aborted", failure_reason=reason, **kw)
        return reason

    def _window_moved(self, state: GameState) -> Optional[str]:
        """When vision captured the window itself, its frame must line up with the window now:
        otherwise the window moved/resized after the frame and its coordinates are out of date."""
        if state.capture_source != "window" or not state.screen_resolution:
            return None
        try:
            r = self.adapter.identify().rect
        except Exception:
            return None  # the adapter refuses with its own reason
        (ox, oy), (w, h) = state.capture_origin, state.screen_resolution
        if (ox, oy, w, h) != (r.x, r.y, r.w, r.h):
            return f"frame was {w}x{h} at ({ox}, {oy}) but the window is now {r.w}x{r.h} at ({r.x}, {r.y})"
        return None

    @staticmethod
    def _state_info(state: GameState, rec: ActionRecommendation) -> dict:
        return {"slot": rec.slot, "elixir_available": rec.elixir.get("available"), "elixir_cost": rec.elixir.get("cost"),
                "card_confidence": rec.card_confidence, "state_frame": state.frame_index,
                "state_age_ms": round(state.age_s() * 1000, 1), "hand": state.hand_names}
