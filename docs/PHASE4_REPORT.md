# Phase 4 report: desktop app and full system integration

Status after the final verification audit (section 16): **Implemented, platform verification
pending.** Everything is tested on Linux (X11), including real input to the real simulator
window. A real microphone with a real Whisper or Vosk model, and Windows, could not be tested
in this environment and are pending. Phase 5 has not been started.

## 1. Summary

`python -m royalevoice hud` opens one desktop window (PySide6 / Qt). It runs the existing
Phase 1 voice engine, Phase 2 vision and Phase 3 executor together and shows, live:

- the captured simulator frames with the detected arena, river, bridges, towers, card slots
  and positions drawn on top;
- the four cards as vision reads them, each cropped from the live frame;
- elixir;
- arena mapping;
- the latest command moving through its lifecycle;
- a command history;
- measured performance.

Voice and typed commands follow the same path as in Phase 3. STOP, Pause, Resume and Cancel
are buttons as well as voice commands. Execution stays off until you switch it on, and the
app asks before switching it on.

## 2. Reused architecture (nothing re-implemented)

| Phase | Reused as is |
|---|---|
| 1 | `VoiceEngine` (sources, high-pass filter, VAD, recogniser, parser, validator), `create_recognizer`, `MicrophoneSource`, `list_input_devices`, `Settings` load and save, `build_pipeline` |
| 2 | `VisionPipeline`, `VisionService`, `ScreenCapture(MSSSource)`, `GameStateStore` and `GameState`, `Calibration`, `GameStateValidator` and `Thresholds`, card catalogue |
| 3 | `Runtime` (Mode A recommend, Mode B execute), `ActionExecutor` (queue, stop/cancel/pause/resume, duplicate guard), `SimulatorAdapter` (exact title, inside, uncovered, foreground and cursor checks), `VisualConfirmer`, `ExecutionLogger`, `ExecutionConfig.enforce_limits` |

## 3. New architecture and flow

```
hud/app.py ─> AppController (plain Python, no Qt) ─> MainWindow (Qt, GUI thread only)

AppController.start():
  GameStateStore (one) ─ listener ─> Metrics
  HudPipeline (VisionPipeline + keeps the last frame for the preview)
  VisionService(ScreenCapture(MSSSource))          threads rv-vision / capture
  Runtime(build_pipeline, store, vision, ExecutionConfig, echo=_on_record)
      └ one ActionExecutor when execution is on   thread rv-executor
  optional: open the simulator, start vision, start listening

Voice:  Start listening ─> rv-hud-voice-start loads the recogniser ─> VoiceEngine
        ─> Runtime.attach_voice ─> on_voice_result ─> same path as typed text
Typed:  text box ─> rv-hud-text ─> Runtime.handle_text
Both:   Phase 1 parse/validate ─> commands_from_phase1 ─> executor.submit
        ─> plan with GameStateValidator ─> per action: fresh state, re-validate, window checks,
           2 clicks ─> VisualConfirmer ─> log record
Records ─> echo ─> CommandHistory.feed + Metrics.on_record (thread-safe)
MainWindow QTimer (10 Hz default) pulls snapshots; buttons call controller ─> executor.
```

The command lifecycle is built only from the executor's own log records:

1. `phrase`: received, interpreted, Phase 1 verdict.
2. `planned` or `rejected`: GameState checked, validated.
3. `executing`: written immediately before the first click.
4. `action`: the result plus the vision confirmation.

**Completed** is set only when `result == "executed"` and `confirmation == "confirmed"`. A
click that vision does not confirm shows as **Failed**. The other statuses are Pending,
Valid (recommendation mode), Rejected, Executing and Cancelled.

## 4. Files created

- `royalevoice/hud/__init__.py`
- `royalevoice/hud/app.py`: entry point. Options are `--execute` and `--open-simulator`, plus `--screenshot` and `--seconds` for testing.
- `royalevoice/hud/controller.py`: AppController, HudPreferences and HudPipeline. Covers startup and shutdown order, the single voice session, mode switching and saving settings.
- `royalevoice/hud/history.py`: CommandHistory, PhraseEntry and CommandEntry. Builds each command's lifecycle from the log records.
- `royalevoice/hud/metrics.py`: performance numbers from real timestamps. A value that hasn't been measured is None.
- `royalevoice/hud/preview.py`: live frame plus the GameState overlay.
- `royalevoice/hud/theme.py`: colours and the Qt stylesheet.
- `royalevoice/hud/window.py`: the dashboard (sections A to I) and the Settings page.
- `tests/test_hud_controller.py`: 20 tests, no Qt.
- `tests/test_hud_ui.py`: 7 tests on the real window, using offscreen Qt or Xvfb.
- `tests/test_live_hud.py`: 1 live test with the real simulator window, real capture and real mouse input.
- `docs/phase4_implementation_plan.md`
- `docs/PHASE4_REPORT.md`
- `docs/perf/phase4_live_hud.json`
- `docs/screenshots/*.png`
- `scripts/hud_live_audit.py`: a live audit you can rerun on any PC, including Windows. It
  runs the real app against the real simulator and covers STOP, PAUSE, RESUME, CANCEL, stale
  state, CPU and memory, and optionally `--real-voice` with your microphone. It writes JSON.
- `docs/perf/phase4_live_audit.json`

## 5. Files modified

- `royalevoice/execution/runtime.py` (additive only):
  - `set_execution(on)` creates or removes the one executor under a lock.
  - `detach_voice()` and a per-session voice watchdog.
  - The `phrase` record gains the transcript (text, confidence, recogniser), mode, and each command's confidence and reasons.
  - `validation_ms` is added to `submitted` and `recommendation`.
  - `handle_report` takes the lock.
- `royalevoice/execution/executor.py`: logs an `executing` record just before `adapter.play`. No check was changed.
- `royalevoice/execution/simulator_adapter.py`: **bug fix found by the live HUD test.** Each
  click's time `t` was taken *after* the press returned. With xdotool, the simulator can
  handle the click, and a frame can be captured, before the press returns. In about 1 run in
  6, vision saw the card leave in a frame stamped a few ms *before* `t_place`. The play was
  then reported `confirmation_timeout` although it had happened. `t` is now taken just
  before the press is sent, and `t_done` after it. Confirmation still needs a change in the
  played slot, away from the played card, held for 2 frames, captured after the click was
  sent. Nothing about it was loosened.
- `royalevoice/execution/confirmation.py`: a timeout's evidence now includes the tracker's
  recent changes (diagnostics only).
- `royalevoice/execution/windows.py` (**bug fix found by the final audit**, Linux only):
  `XdotoolBackend.move` no longer calls `mousemove --sync` when the pointer is already at the
  target. That call waits for a motion event that never comes. After STOP between the two
  clicks, the right-click that clears the selection lands on the slot just clicked, so it hung
  for the 3 s subprocess timeout and the action ended as `input_error` instead of `aborted`.
  The card was never placed. The cursor position is still re-read and checked before every
  press. New tests: `test_xdotool_move_to_the_current_position_does_not_wait_for_motion` and
  the live `test_live_stop_between_clicks_clears_selection`. The live test fails without the
  fix and passes with it.
- `royalevoice/cli.py`: adds the `hud` subcommand.
- `pyproject.toml`: adds the PySide6 dependency and the `royalevoice-hud` gui-script; version 0.4.0.
- `requirements.txt`: adds PySide6.
- `royalevoice/__init__.py`: version 0.4.0.
- `README.md`: Phase 4 section.
- `docs/ARCHITECTURE.md`: Phase 4 section.
- `CLAUDE.md`: Phase 4 rules.
- `.gitignore`: keeps `docs/screenshots/`.

## 6. Dependencies added

One: **PySide6 >= 6.6** (tested with 6.12.1). On Linux, Qt needs the usual X11 and EGL system
libraries: libegl1, libxkbcommon-x11-0 and libxcb-cursor0. Windows wheels bundle everything.

## 7. Framework

PySide6 (Qt 6), LGPL. Reasons:

- native widgets on Windows;
- a real event loop with QTimer;
- threads stay out of the UI (workers never touch widgets);
- offscreen rendering, so the UI can be tested without a display.

## 8. Features completed (each one exercised by a test)

- **A. Header**: app status, simulator connection, microphone status, Execution switch (with confirmation), Settings.
- **B. Voice**: Start and Stop listening (one session only), last phrase heard, parse, card, position, confidence, and a typed-command box.
- **C. Live preview**: real captured frames with the overlay, frame number and age.
- **D. Cards**: four slots with a real crop, name, slot, confidence, cost, availability and dimmed state. A slot vision can't read shows **Unknown**.
- **E. Elixir**: value, confidence, bar and digit readings, and what you can afford now.
- **F. Arena and positions**: from vision.
- **G. Lifecycle**: Received → Interpreted → GameState checked → Validated → Execution started → Completed, Rejected, Failed or Cancelled. Also a pending count and the STOP, Pause, Resume and Cancel pending buttons.
- **H. History**: one row per phrase (time, text, voice or typed), then one row per command (action and card, position, validation, result). Tooltips give the reason.
- **I. Performance**: measured values only, otherwise N/A.
- **Settings**:
  - Microphone, recogniser, Whisper model, Vosk folder, VAD pause and minimum speech confidence. These are Phase 1 Settings.
  - Execution thresholds, which can only be made stricter than Phase 2's.
  - Vision configuration (read only).
  - Simulator window check and open.
  - Startup options and capture and refresh rates.
- **Startup and shutdown order**: the shutdown report lists its steps and any thread left alive. It has always been empty in the tests.

## 9. Features not completed or not verified

- **Real microphone and real Whisper or Vosk model: not run.** The build environment has no
  audio device, and model downloads are blocked. The voice path is tested with the real
  `VoiceEngine` (real VAD, parser and validator) on synthetic audio, with a *scripted
  recogniser* standing in for Whisper. That is why the "Speech recognition" figure in the
  live screenshot is 0.0 ms: it measures the scripted stand-in, not Whisper.
- **Windows: not run.** The HUD is pure Qt, and the Phase 3 Win32 input backend is unchanged
  but has still never been run on Windows.
- **Microphone hot-swap.** The device list is read when the Settings page opens. A changed
  device applies at the next Start listening.
- **Capture FPS** applies at the next app start, not live.

## 10. Tests and actual results

- **Baseline before Phase 4:** 297 passed, 2 skipped.
- **After Phase 4, `xvfb-run -a -s "-screen 0 2048x1080x24" python -m pytest -q`:**
  - At delivery: **325 passed, 2 skipped** on Python 3.13 and on 3.11.
  - After the final audit's fix (2 new tests): **327 passed, 0 failed, 2 skipped** on Python 3.13 (95.2 s) and on 3.11 (95.7 s).
  - The 2 skips are the Phase 1 real speech-model tests, which need ROYALEVOICE_WHISPER_MODEL or ROYALEVOICE_VOSK_MODEL.
- **The 28 new tests cover:**
  - one store, one pipeline and one executor, including across mode switches;
  - typed commands completed only after vision confirms;
  - an unconfirmed click is never shown completed;
  - invalid, card-unavailable and insufficient-elixir commands send no input;
  - the STOP button aborts mid-play and undoes the selection, the queue is dropped, and nothing runs until Resume;
  - Pause, Resume and Cancel pending, by button and by voice;
  - simulator disconnected, and stale GameState (vision stopped);
  - an unknown card and a card below the 0.35 confidence threshold;
  - recommend mode never clicks;
  - a duplicate utterance is played once;
  - VoiceEngine to executor, with the second Start listening ignored;
  - a voice start failure shows "error";
  - metrics are N/A until measured;
  - clean shutdown with pending actions and an active voice session;
  - thresholds can't be loosened from Settings;
  - the HUD imports no input API or ADB.
- **UI tests** check the real window's widgets: cards against the simulator's truth, the history table, buttons, the Execution switch and its confirmation, Unknown tiles, N/A tiles, and close.
- **Live test** (`tests/test_live_hud.py`): the real simulator window, real MSS capture and real XTEST mouse input. Typed "Knight left bridge and Fireball the right bridge" gave both cards Completed (vision confirmed). "Valkyrie in the middle" was Rejected (insufficient elixir). A voice-engine phrase "Skeleton Army left bridge" gave Completed. No thread was left at shutdown.
- **Flakiness found and fixed:**
  - Repeated runs exposed a race in one *test*: it checked the queue before the worker thread had submitted. It was fixed, and shutdown now also waits up to 2 s for a typed command still being checked. After the fix, the HUD suites passed 10 runs in a row.
  - The live test showed the click-timestamp race described in section 5. That was a real Phase 3 bug, and the HUD correctly showed those plays as **Failed**, not Completed. After the fix, the live test passed 12 runs in a row, and the Phase 3 tests (45) still pass.

## 11. Performance (live run, Linux Xvfb, real simulator; `docs/perf/phase4_live_hud.json`)

| Metric | Value |
|---|---|
| Vision FPS (capture set to 15) | 15.0 |
| Capture | 4 to 7 ms |
| Vision processing | 14 to 31 ms |
| Card confidence (lowest of 4) | 1.00 |
| Elixir confidence | 0.95 to 0.98 |
| Command validation | 0.7 to 1.9 ms |
| Command to card placed | 550 to 860 ms for the 2nd card of a 2-card phrase (includes waiting for the 1st card's confirmation and a fresh frame) |
| Card placed to confirmed | 38 to 77 ms |
| Speech end to command (scripted recogniser) | 355 to 360 ms, of which 350 ms is the VAD pause setting |
| Speech recognition | 0.0 ms: **scripted stand-in, not Whisper** |

The Phase 3 single-card measurement (command to click p50 414 ms) still applies. These are
numbers from one machine with no GPU in a virtual display, not a Windows gaming PC.

## 12. Limitations

- Vision reads the screen, so the app window must not cover the simulator. Put them side by side. With no simulator window, capture falls back to the whole monitor (Phase 2 behaviour), and the dashboard shows "no window" and N/A.
- The dashboard needs about 1440 x 860 pixels. Smaller windows scroll.
- Your real mouse pointer moves while a card is played (Phase 3 design).
- Nothing here has been tested against the original Clash Royale, and nothing sends input to it or uses ADB.

## 13. How to launch

```powershell
pip install -r requirements.txt
python -m royalevoice hud                          # vision starts, execution off
python -m royalevoice hud --open-simulator         # also opens the training simulator
python -m royalevoice hud --open-simulator --execute
```

## 14. Screenshots (`docs/screenshots/`)

- `hud_dashboard_live.png`: the app during the live run, with real capture of the real simulator window. It shows Completed, Rejected and voice rows.
- `hud_with_simulator_desktop.png`: the whole screen with the app and the simulator side by side.
- `hud_settings.png`: the Settings page.
- `hud_no_simulator.png`: launched with no simulator open. It shows "no window" and N/A everywhere, not invented values.

## 16. Final verification audit

### Implemented and tested successfully (on Linux / X11 with Xvfb)

**The app launches.**
- `python -m royalevoice hud --seconds 4` exits 0.
- With no simulator open, it shows "no window" and N/A everywhere.

**The simulator connects.**
- The badge reads "connected".
- 4 of 4 cards are recognised, 6 of 6 towers and 2 of 2 bridges are detected, and mapping confidence is 1.00.

**Voice, vision and execution work together.**
- Typed commands and the Phase 1 VoiceEngine path both reach the Phase 3 executor.
- Cards are played in the real simulator window with real XTEST input and confirmed by vision.

**Execution safety.**
- 27 safety tests passed, and the live audit (`scripts/hud_live_audit.py`) passed every check, with real input to the real simulator window:

| Check | Result |
|---|---|
| STOP after the slot click, before the target click | Card not placed, selection cleared with a right-click on the slot, executor held |
| Nothing runs after STOP until RESUME | Fireball stayed Pending, then RESUME re-validated it and played it, and vision confirmed it |
| PAUSE then CANCEL pending | Cancelled, nothing played |
| Stale GameState (vision stopped 1.3 s) | Rejected `stale_state`, no `executing` record |
| Low and unknown card confidence | Rejected `low_recognition_confidence` (virtual simulator tests) |
| Duplicate utterance | Played once (executor tests) |
| Visual confirmation | Completed only after `confirmation == confirmed`; an unconfirmed click shows Failed |
| Clean shutdown | No worker threads left in either session |

**No regressions.** No test file from Phases 1 to 3 was edited to make it pass. Since the
Phase 3 commit, the only test changes are new tests: two Phase 4 test files, `test_live_hud.py`,
one new Linux input-backend test and one new live STOP test.

**Bug fixed during the audit.** The STOP clear-selection timeout described in section 5.

### Not verified

- **Windows.** No Windows machine is available here, so none of these have run on Windows:
  MSS capture, the Win32 window lookup, the Win32 mouse input backend, the HUD on Windows, or
  shutdown on Windows.
- **What the code review found for Windows:**
  - The Win32 paths are unchanged since Phase 3 and covered only by fake-`user32` unit tests.
  - Qt 6 makes the process per-monitor DPI aware at start-up. The project's own
    `SetProcessDpiAwareness(2)` call then fails harmlessly, and the process ends up in the same
    physical-pixel mode that capture and input expect.
  - The `royalevoice-hud` gui-script runs under `pythonw`, and `open_simulator` starts the
    simulator with the same interpreter.
- **Real speech.**
  - This environment has no audio device: no `/dev/snd`, and PortAudio isn't installed.
  - Whisper and Vosk model downloads are blocked by the network policy (huggingface.co and
    alphacephei.com return HTTP 403 through the proxy).
  - Microphone input, real speech recognition and real voice-to-simulator execution have
    **not** been tested. Scripted-recogniser runs are not evidence of these.

### Pending (needs your PC)

1. On Windows 10/11, with the simulator and the app side by side, run
   `python scripts/hud_live_audit.py --out audit.json`. This covers MSS capture, window
   detection, mouse input, the HUD, STOP/PAUSE/RESUME/CANCEL, stale state and shutdown.
2. Then run `python scripts/hud_live_audit.py --out audit_voice.json --real-voice --skip-safety`
   and say "Knight left bridge" when prompted. This covers the real microphone, real
   recognition and voice-to-simulator execution.
3. Run `pytest -q` on Windows.

### Final performance (live audit, `docs/perf/phase4_live_audit.json`)

Measured on a 4-core Intel Xeon @ 2.30 GHz VM with Python 3.13, software-rendered Xvfb and no GPU.

| Metric | Measured |
|---|---|
| Vision FPS (capture set to 15) | 15.0 |
| Capture latency | 3.4 ms (last), 4 to 7 ms in earlier runs |
| Vision processing | 14 to 31 ms per frame |
| Command validation | 0.7, 1.1, 2.2 ms (3 commands) |
| Command to card placed | 399, 406, 404 ms (single-card commands; includes the waits for a fresh frame and the 80 ms gap between the 2 clicks) |
| Card placed to vision confirmation | 12, 17, 15 ms |
| CPU, app (HUD + vision + executor), idle with vision running | 55% of one core on average (66% peak) |
| CPU, app, while executing commands | 67% of one core on average (84% peak) |
| CPU, simulator | 32 to 36% of one core |
| Memory (RSS), app | 282 to 291 MB |
| Memory (RSS), simulator | 154 MB |
| Speech recognition latency | **Scripted stand-in: 0.0 ms. This is not a Whisper or Vosk measurement. Real recognition latency is pending.** |
| Speech end to command (scripted) | 356 ms, of which 350 ms is the VAD pause setting |

### Verdict

**Implemented, platform verification pending.** Linux is fully exercised, including live
input to the real simulator. Windows, and real microphone plus Whisper or Vosk, are pending
and can't be tested in this environment.

## 15. Phase 5

Not started. Waiting for your approval. Suggested scope:

1. Run on Windows 10/11 with a real microphone and Whisper (`base.en` or `tiny.en`), using
   the README checklist plus the HUD.
2. Package a Windows build (PyInstaller) with a first-run model download screen.
3. Measure end-to-end voice latency with real speech and tune the VAD pause.
