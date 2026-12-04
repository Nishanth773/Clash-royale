# Phase 3 implementation plan: voice-controlled execution in the training simulator

Written after reading the Phase 1 and Phase 2 code. Every class and method named here was
checked in the repository; nothing is assumed.

## 1. Existing architecture discovered

```
VoiceEngine (voice/engine.py)                      Phase 1
  mic/file source -> HPF -> EnergyVAD -> recogniser -> IntentParser -> CommandValidator
  emits EngineResult(report: ValidationReport, dispatch, latency, paused) to listeners
  errors -> engine.errors + on_error callback; capture thread death sets _capture_done

VisionService (vision/pipeline.py)                 Phase 2
  ScreenCapture(MSSSource) -> VisionPipeline.process(frame) -> GameStateStore.update(state)
  CardTracker (vision/card_tracker.py) debounces slots, records CardChange(t, slot, old, new, played)
  GameState.rotation["recent_changes"] carries the last 8 changes, timestamped with frame time

Integration (integration/)                         Phase 2, recommendation only
  commands_from_phase1(report) -> [IncomingCommand] in dispatch order (priority desc, spoken order)
  GameStateValidator.evaluate(cmd, state) / evaluate_all(cmds, state) -> ActionRecommendation
  AssistSession: text/voice -> recommendations, JSONL log. No input anywhere.

Simulator (simulator/main.py)                      separate process, window "RoyaleVoice Training Simulator"
  mouse: left-click a card slot selects it (currently TOGGLES), left-click in the arena plays the selected card there
  keys: 1-4 select (toggle), Shift+1-4 play at centre, Space start/stop, R reset, Esc quit
```

## 2. Reusable classes and methods (used as they are)

| Need | Existing code |
|---|---|
| Phase 1 interpretation | `CommandPipeline.interpret(text)` (`app.py`), `VoiceEngine` + `on_result` / `on_error` |
| Phase 1 → commands, dispatch order | `integration.phase1_adapter.commands_from_phase1` |
| Validation and elixir projection | `GameStateValidator.evaluate`, `evaluate_all`, `Thresholds` (max_state_age_s 1.0, min_card_confidence 0.35) |
| Latest state | `GameStateStore.snapshot()`, `add_listener()` |
| Card slot screen rectangles | `GameState.hand[i].rect` (frame px) + `GameState.capture_origin` |
| Target screen pixel | `GameState.positions[name]["screen_x"/"screen_y"]`, already in recommendations as `target` |
| Visual confirmation | `CardTracker` changes in `GameState.rotation["recent_changes"]` |
| Window lookup pattern | `vision.screen_capture.find_window` (Win32 `FindWindowW`, xdotool) |
| Capture/vision runtime | `ScreenCapture`, `MSSSource`, `VisionPipeline`, `VisionService`, `Calibration.load()` |

## 3. New modules (all under `royalevoice/execution/`, nothing else imports them)

| File | Purpose |
|---|---|
| `config.py` | `ExecutionConfig`: enabled (default **false**), window_title, max_state_age_s, min_card_confidence, confirm_timeout_s, input_delay_s, emergency-stop options, log path. Loaded from `execution.json` in the user settings folder. Thresholds can only be made stricter than Phase 2's. |
| `windows.py` | Input backends. `Win32Backend` (ctypes, no new dependency, DPI-aware), `XdotoolBackend` (Linux/X11), `FakeBackend` for tests. Exact-title window enumeration, window-under-point and foreground checks. |
| `simulator_adapter.py` | `SimulatorAdapter`: identifies the one window titled exactly `RoyaleVoice Training Simulator`, refuses otherwise. `play(slot_xy, target_xy)` = click slot, then click target, re-checking the window before every click. Returns `ExecutionResult`. |
| `confirmation.py` | `VisualConfirmer`: waits (store listener + event, no polling of the simulator) for a CardTracker change on that slot, with a frame time after the click. |
| `exec_log.py` | `ExecutionLogger`: JSONL, one line per action. |
| `executor.py` | `ActionExecutor`: a worker thread that runs queued actions. Fresh state before each, emergency checks, confirmation, duplicate prevention. |
| `runtime.py` | `Runtime`: starts vision, voice (or typed input), executor; routes STOP/CANCEL/PAUSE/RESUME at once; clean shutdown. Mode A (recommend) or Mode B (execute). |

**Small simulator change:** a left click on a card slot will *select* it instead of toggling,
and a right click clears the selection. Without this, an automated click on a slot the user
had already selected would deselect it. The keyboard controls are unchanged.

**CLI:** `python -m royalevoice run [--execute] [--voice] [--once TEXT]` and
`python -m royalevoice window-check`. The existing commands are unchanged.

## 4. Integration flow (one spoken phrase)

1. The VoiceEngine listener receives an `EngineResult`. `commands_from_phase1(result.report)` returns the commands in dispatch order.
2. Control commands are handled at once, on the voice thread:
   - **STOP:** abort the action in flight, clear the queue, pause.
   - **CANCEL:** clear pending actions, or only that card's actions when a scope is given.
   - **PAUSE:** suspend execution.
   - **RESUME:** un-pause. Nothing executes until a new fresh state passes validation.
3. Deploy and correct commands become one batch with unique action ids. `evaluate_all` on the current snapshot gives the plan (projected elixir and hand); the plan is logged.
4. The executor thread takes the batch. For **each** action:
   1. Check emergency flags and the voice health.
   2. Wait for a GameState frame newer than the last confirmed action.
   3. Take a snapshot.
   4. Re-run `GameStateValidator.evaluate` on it. This checks connected, gameplay, staleness, card, confidence, elixir and position.
   5. Require that the projected plan for this action was valid too, so an earlier action can't invalidate a later one unseen.
   6. Re-identify the window and check that both click points are inside it.
   7. Check emergency flags again.
   8. Click the slot, check flags again, then click the target.
5. **Confirmation:** wait for a tracker change `slot == s, old == card` with frame time after the click.
   - If it arrives, the action is **confirmed**.
   - If it times out, report `confirmation_timeout`. The action is not repeated, the rest of the batch is dropped, and fresh validation is required.
6. Log one JSONL line per action.

**Critical failures stop the batch:** window safety failure, input error, confirmation
timeout, disconnected or stale state, STOP, and voice failure. Non-critical rejections
(card not in hand, not enough elixir, unknown position) skip only that action.

## 5. Safety checks

- **Execution is off by default.** It needs `--execute` or `"enabled": true`, and Mode A code paths never import `execution`.
- **Exact window title.** Exactly one window must match, compared as an exact string, never as a pattern or substring. The original game is never searched for.
- **Before every click:**
  - the click point is inside the simulator's client rectangle;
  - the window under the point is the simulator;
  - on Windows, the simulator is the foreground window (it is brought forward once, then verified).
  If any check fails, the action is refused.
- **Coordinates come only from the GameState** (vision). No hard-coded screen positions.
- **Thresholds come from Phase 2's `Thresholds`.** The config can raise them, never lower them.
- **Duplicates.** An action id runs at most once. A repeated delivery of the same utterance is ignored. Nothing is retried automatically.
- **Voice engine errors** (microphone failure or recogniser crash) cause an immediate STOP.
- **The runtime never reads simulator memory or ground truth.** A static test enforces this.

## 6. Testing plan

- **Unit (FakeBackend):**
  - window identification and refusal: missing, duplicate, wrong title, point outside, other window under the point, not foreground;
  - Win32 logic against a fake `user32`.
- **Executor with a "virtual simulator."** The real `SimulatorGame` is rendered off-screen and the real vision pipeline reads the pixels. The FakeBackend turns clicks into the same calls the simulator's mouse handler makes. Cases:
  - card unavailable, insufficient elixir, invalid position, stale, disconnected;
  - sequence and projected elixir;
  - STOP, CANCEL, PAUSE/RESUME during execution;
  - duplicates;
  - confirmation and confirmation timeout;
  - logging;
  - voice failure.
- **Live (Xvfb):** the real simulator process, MSS capture and xdotool clicks. Phase 1 `VoiceEngine` with synthetic audio and a scripted recogniser feeds the runtime. Vision confirms the play.
- **Not testable here:** a real microphone with Whisper, and real Windows. These will be reported as not tested.

## 7. Compatibility issues

- **Windows DPI:** MSS and `SetCursorPos` must both use physical pixels. The backend calls `SetProcessDpiAwareness(2)`, as `find_window` already does, before any coordinate work.
- **Windows foreground lock:** `SetForegroundWindow` can be refused by Windows. Then execution is refused with `window_not_foreground` rather than clicking into another window.
- **Moving or resizing:** coordinates are re-read from a fresh GameState and the window rect is re-read before each click. If the window moved after the frame was captured, the click point check fails, or confirmation times out.
- **Linux:** `xdotool search --name` doesn't find the SDL window under Xvfb. The backend enumerates windows by class and compares titles exactly. There is no foreground concept without a window manager, so the window-under-point check is the guard.
- **macOS:** no input backend. Execution is refused there.
