# Phase 3 completion report: voice-controlled execution in the training simulator

**Summary.** A command, typed or from the Phase 1 voice engine, goes through these steps:
- It is validated against a fresh vision GameState.
- The card is played with real mouse input in the window titled exactly "RoyaleVoice Training Simulator".
- The play is confirmed by computer vision.

On Linux under Xvfb, with real input and real screen capture:
- 12 of 12 plays executed and were confirmed.
- Decoy windows, one titled "Clash Royale" and one covering the target, received no clicks.

**Not tested:**
- **A real microphone with Whisper.** There is no microphone and no model download in this sandbox. The voice path was run with real audio processing and a scripted recogniser in place of Whisper.
- **Real Windows.** The Win32 code was run only against a stand-in for the Windows API.

> The simulator is the project's own training environment, **not Clash Royale**. Phase 3 never
> searches for, connects to, or sends input to the original game. Execution is **off by
> default** and only runs with `run --execute`, or with `"enabled": true` in `execution.json`.

## 1. Architecture

See `docs/ARCHITECTURE.md` ("Phase 3") and `docs/phase3_implementation_plan.md`. New package `royalevoice/execution/`:

| File | Role |
|---|---|
| `config.py` | `ExecutionConfig`: enabled (false), window title (locked to the simulator), max_state_age_s 1.0, min card and elixir confidence (Phase 2 values), confirm_timeout_s 2.5, input_delay_s 0.08, fresh_state_timeout_s 1.5, stop_on_voice_error, stop_on_critical_failure, log_path. Looser thresholds are reset to Phase 2's. |
| `windows.py` | Input backends: `Win32Backend` (ctypes, DPI-aware, `EnumWindows` exact title, `WindowFromPoint`, `SetForegroundWindow`, `SetCursorPos`, `mouse_event`), `XdotoolBackend` (Linux/X11), `FakeBackend` (tests). No new dependency. |
| `simulator_adapter.py` | `SimulatorAdapter.play(slot_xy, target_xy, abort)`. Before every press it checks five things: exactly one window with the exact title; the point is inside it; the cursor is really at the point (DPI); the window under the cursor is the simulator; the simulator is foreground. It checks `abort` between the two clicks. If aborted after selecting, it clears the selection with a right click. |
| `confirmation.py` | `VisualConfirmer`: waits on a GameStateStore listener for a debounced `CardTracker` change in that slot, away from the played card, in a frame captured after the click. |
| `executor.py` | `ActionExecutor`: queue, worker thread, controls, fresh-state validation, duplicate prevention, critical-failure handling. |
| `exec_log.py` | `ExecutionLogger`: JSONL. |
| `runtime.py` | `Runtime`: vision service, voice engine (or typed input), executor, voice watchdog, clean shutdown. Runs Mode A or Mode B. |
| `royalevoice/phase3_cli.py` | `run [--execute] [--voice] [--once]`, `window-check`. |

**Changes to existing files (small):**
- `simulator/main.py`: the mouse handling moved into `handle_click()`, and two behaviours changed:
  - a left click on a card now always *selects* it (it used to toggle);
  - a right click clears the selection.

  Keyboard controls are unchanged.
- `vision/screen_capture.py`: on Linux, the xdotool window lookup now also lists windows by class and compares titles exactly. `search --name` missed the SDL window, so capture had been falling back to the whole monitor.
- `cli.py`: registers the Phase 3 commands (+3 lines).
- Docs: README, ARCHITECTURE, CLAUDE.md.

No Phase 1 or Phase 2 logic, schema, threshold or CLI command was removed or changed.

## 2. Flow for "Knight left bridge and Fireball right bridge"

1. Phase 1 returns 2 executable deploys. `commands_from_phase1` puts them in dispatch order.
2. `evaluate_all` plans both on the current state, with projected elixir and hand. Anything invalid at this stage is rejected and logged.
3. **Knight:** wait for a frame newer than the phrase. Validate it with `GameStateValidator.evaluate` (connected, gameplay, at most 1.0 s old, card and confidence, elixir, position). Check the window hasn't moved since that frame. Click Knight's slot, then the left-bridge pixel, both taken from the GameState. Vision confirms the slot change.
4. **Fireball:** the same steps, on a frame captured *after* Knight was confirmed, so slots and elixir are re-read.

Critical failures drop the rest of the phrase:
- disconnected, stale, or not in gameplay;
- window refusal or input error;
- confirmation timeout;
- STOP or voice failure.

Non-critical rejections (card not in hand, not enough elixir, unknown position) skip only that card.

## 3. Results

### Implemented and tested successfully

Run with `xvfb-run -a python -m pytest -q`:
- **Python 3.13:** 297 passed, 2 skipped. The 2 skips are the Phase 1 tests that need a speech model.
- **Python 3.11:** 297 passed, 2 skipped.
- **Headless with no display:** the 5 live tests also skip.

| # | Required test | Where | Result |
|---|---|---|---|
| 1 | Simulator window identification | `test_identifies_exact_simulator_window`, Win32 with fake user32, xdotool with fake runner, **live** `window-check` | PASS |
| 2 | Rejection of an unknown window | 5 wrong titles incl. "Clash Royale"; two simulators; covered; not foreground; DPI cursor mismatch; point outside; **live decoy windows** | PASS |
| 3 | Card availability | `test_rejections_send_no_input[Valkyrie]` | PASS |
| 4 | Insufficient elixir | `test_insufficient_elixir_sends_no_input` | PASS |
| 5 | Invalid position | troop on enemy tower refused (Phase 1 refuses first); unmapped arena gives `unknown_position` | PASS |
| 6 | Stale GameState | `test_stale_state_is_rejected` | PASS |
| 7 | Disconnected simulator | `test_disconnected_simulator_is_rejected` | PASS |
| 8 | Multiple sequential commands | 3 cards in order, each on a newer frame; **live** 2 cards | PASS |
| 9 | Elixir projection | `test_projected_elixir_blocks_later_command`; next card projected into the hand | PASS |
| 10 | STOP during execution | stopped between the two clicks: nothing played, selection cleared, queue discarded | PASS |
| 11 | CANCEL | one card, then all | PASS |
| 12 | PAUSE and RESUME | held while paused; after resume it is validated on a newer frame; pause between clicks undoes the selection and re-queues | PASS |
| 13 | Duplicate prevention | same utterance twice; same action id re-queued | PASS |
| 14 | Card-slot change confirmation | evidence = CardTracker change in that slot; **live** 12/12 confirmed | PASS |
| 15 | Confirmation timeout | lost clicks: `confirmation_timeout`, exactly 2 presses, no retry, rest of phrase skipped | PASS |
| 16 | Execution logging | JSONL with timestamp, voice text, card, position, slot, elixir, validation, result, confirmation, failure reason | PASS |
| 17 | Full voice-to-simulator | VoiceEngine (real VAD, parser, validator) → runtime → simulator → vision, both headless and **live** | PASS, but with a scripted recogniser (see 3.3) |

Extra tests:
- the window moved after the frame was captured: refused with `window_changed`;
- voice failure stops execution;
- a correction after a card was already played is rejected;
- Mode A never clicks;
- static checks that recommendation, vision and voice code never import `execution`, and that execution never reads simulator state.

**Live measurement** (`docs/perf/phase3_live_execution.json`). Linux, 4 vCPU, Xvfb, MSS window capture at 15 FPS, xdotool. 12 commands, 12 executed, 12 confirmed.

| | p50 | max |
|---|---|---|
| Command text → placement click | 414 ms | 445 ms |
| Select click → placement click (includes the 80 ms input delay) | 213 ms | 219 ms |
| Placement click → visual confirmation | 30 ms | 82 ms |

**Bottleneck:** the per-click safety checks call the `xdotool` program about 10 times per click. These checks are deliberate. On Windows the same checks are direct API calls and should be much faster, but that is not measured.

### Partially tested

- **Voice to simulator.** Everything after speech recognition is real: VAD, parser, validator, runtime, input, capture, vision. The recogniser was scripted, so a real microphone with Whisper has not been run here.
- **Win32 backend.** The logic (exact-title enumeration, foreground activation, cursor/DPI check, click events) was tested against a fake `user32`. The real Windows API has not been called.

### Not tested

- Real microphone and Whisper or Vosk models (no device and no model download here).
- Windows 10/11:
  - window lookup, SetForegroundWindow rules, DPI scaling at 125% and 150%;
  - multi-monitor setups with negative coordinates;
  - MSS capture on Windows.
- macOS (no input backend; execution is refused there).
- The original Clash Royale game. Not tested, not supported, and deliberately not reachable.

## 4. Windows compatibility notes

- **Window identification:** `EnumWindows`, then visible, not minimised, and `GetWindowTextW` **exactly** equal to the title. Capture uses `FindWindowW` with the same exact title.
- **DPI:** both capture and input call `SetProcessDpiAwareness(2)`, so window rectangles, MSS pixels and `SetCursorPos` are all physical pixels. After moving the cursor, the adapter reads it back with `GetCursorPos`. A mismatch is refused (`cursor_mismatch`).
- **Foreground:** Windows can refuse `SetForegroundWindow` from a background process. Then the action is refused (`window_not_foreground`) rather than clicking. Fix: click the simulator once. The microphone doesn't need focus.
- **Moving and resizing:**
  - every click re-reads the window rectangle;
  - if vision captured the window itself, the frame's origin and size must equal the window's current rectangle (`window_changed`);
  - positions always come from the latest frame, never from fixed coordinates.
- **Multi-monitor:** coordinates are desktop pixels and can be negative. This is untested.
- **Dependencies:** none added. Win32 uses ctypes. On Linux, `xdotool` is needed for execution only.

**Recommended first run on Windows:**

```powershell
python -m pytest -q
python -m royalevoice simulator                # terminal 1
python -m royalevoice window-check             # terminal 2: must print "ok": true
python -m royalevoice run --execute --once "Knight left bridge"
python -m royalevoice run --execute --voice
```

## 5. Known limitations

- The mouse pointer really moves. A person moving the mouse during the 0.2 s between the two clicks can make the placement land wrong, or be refused. Confirmation reports what really happened.
- Confirmation proves the card left its slot. It does not prove where the card landed: the simulator draws no troops that vision could locate. The click point is logged.
- An action refused after selecting a card clears the selection with a right click, but only when the window is still safe to click.
- "Insufficient elixir" is not queued until elixir is available. The action is rejected and you say it again. Waiting on elixir is a possible Phase 4 item.
- Mode B needs a display that shows the simulator. A covered or minimised simulator is refused, not worked around.

## 6. Files

**Created:**
- `royalevoice/execution/`: `__init__.py`, `config.py`, `windows.py`, `simulator_adapter.py`, `confirmation.py`, `exec_log.py`, `executor.py`, `runtime.py`
- `royalevoice/phase3_cli.py`
- `tests/test_execution.py`, `tests/test_live_execution.py`, `tests/virtual_sim.py`
- `docs/phase3_implementation_plan.md`, `docs/PHASE3_REPORT.md`, `docs/perf/phase3_live_execution.json`

**Modified:**
- `royalevoice/cli.py`
- `royalevoice/simulator/main.py`
- `royalevoice/vision/screen_capture.py`
- `README.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md`
