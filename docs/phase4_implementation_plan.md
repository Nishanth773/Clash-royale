# Phase 4 plan: desktop HUD and complete integration

## Baseline (before any change)
- `xvfb-run -a python -m pytest -q`: **297 passed, 2 skipped**. The 2 skips are the Phase 1 tests that need a downloaded Whisper or Vosk model.
- No failures.

## What exists
- **UI framework:** none. The simulator uses pygame, and the vision debugger uses an OpenCV window.
- **Entry points:** `python -m royalevoice <command>` (`cli.py`, `phase2_cli.py`, `phase3_cli.py`).
- **Phase 3 `Runtime` (`execution/runtime.py`)** already wires one `GameStateStore`, one `VisionService`, one `ActionExecutor` and the Phase 1 `VoiceEngine`. Every event goes to `ExecutionLogger` as a JSON record, and an optional `echo` callback sees each one.
- **Existing APIs the HUD uses:**
  - `GameStateStore.snapshot()` and `add_listener()`
  - `VisionService(ScreenCapture(MSSSource()), VisionPipeline(), store)`
  - `CommandPipeline.interpret`
  - `commands_from_phase1`
  - `GameStateValidator` (inside the executor)
  - `ActionExecutor.stop()`, `cancel()`, `pause()`, `resume()`
  - `SimulatorAdapter.check()`
  - `cli._recognizer` and `create_recognizer`
  - `MicrophoneSource`, `voice.devices.list_input_devices`
  - `Settings.load()` and `save()`
  - `ExecutionConfig.load()` and `save()`
  - `load_catalog()` for elixir costs

## Framework: PySide6 (Qt 6)
- Native desktop widgets on Windows, a real dark theme through stylesheets, and `QTimer`/signals for thread-safe UI updates.
- Tkinter would avoid a dependency, but can't reasonably reach the look asked for.
- **One new dependency:** `PySide6`.

## New code: `royalevoice/hud/`

| File | Role |
|---|---|
| `controller.py` | `AppController`, with no Qt in it. It owns the single store, vision service, runtime, voice session and simulator process, and runs the startup and shutdown sequence. Every event (Runtime log records and voice transcripts) goes into one thread-safe queue that the UI drains on a timer. |
| `history.py` | `CommandHistory`: turns real log records into phrase and action lifecycles (pending, valid, rejected, executing, completed, failed, cancelled). An action is only "completed" after the executor logs `confirmation: confirmed`. |
| `metrics.py` | `Metrics`: vision FPS from store update times, plus latencies from GameState, voice timings, validation time and execution timings. N/A when there is no measurement. |
| `preview.py` | Draws the vision overlay (arena, river, bridges, towers, positions, card slots) on the *captured* frame, using only GameState fields. |
| `theme.py` | Colours and the Qt stylesheet: charcoal, graphite, royal blue. |
| `window.py` | `MainWindow`: header, dashboard panels A to I, settings page. |
| `app.py` | `python -m royalevoice hud` entry point. |

## Small additive changes to Phase 3 (no safety logic changed)
- **`Runtime`:**
  - `set_execution(enabled)` creates or tears down the one `ActionExecutor`, so the HUD can switch modes without a second manager.
  - `detach_voice()` stops a listening session cleanly.
  - `handle_report` is serialised with a lock, so voice and typed phrases can't interleave.
  - Phrase records carry the transcript confidence, command confidence and the measured `validation_ms`.
- **`ActionExecutor`:** logs an `executing` record just before the adapter sends input. The HUD can then show "executing" honestly.
- **Pipeline:** the HUD subclasses `VisionPipeline` only to keep a reference to the frame it just processed, so the preview shows the exact frame the GameState came from. There is no second pipeline.

## Safety
- All execution still goes through Phase 3 (`ActionExecutor` → `SimulatorAdapter`, exact window title), with the same thresholds. The HUD never sends input itself.
- Execution stays off until the user switches it on, either in the header or with the startup preference.
- The STOP, PAUSE, RESUME and CANCEL buttons call the existing executor controls. Spoken commands go through the existing priority order.

## Tests
- **Controller, headless, against the virtual simulator:** shared store, real vision, text and voice phrases (scripted recogniser), lifecycle states, STOP, PAUSE, CANCEL, disconnection, stale state, unknown card, low confidence, metrics, and clean shutdown with no threads left.
- **Window, offscreen Qt:** builds, renders real frames and panels, buttons call the controller, screenshots.
- **Live, under Xvfb:** the real simulator window, the HUD, MSS capture and xdotool input, end to end.
