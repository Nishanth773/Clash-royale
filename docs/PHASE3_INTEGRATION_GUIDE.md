# Phase 3 integration guide

What Phase 3 (real-time control of the **training simulator**) can build on from Phase 2,
and the rules it has to keep. Phase 2 itself only recommends; it never sends input.

## 1. What Phase 2 hands over

| You need | Use | Notes |
|---|---|---|
| Latest view of the screen | `GameStateStore.snapshot()` (`royalevoice/game/game_state.py`) | Deep copy, safe to read from any thread. `store.add_listener(cb)` is called on every update. |
| A running vision loop | `VisionService(ScreenCapture(MSSSource(), fps=10), VisionPipeline(), store).start()` | `royalevoice/vision/pipeline.py`. Stop with `.stop()`. |
| Is the state usable? | `GameState.connected`, `GameState.in_gameplay`, `GameState.age_s()` and `connection_status()` | Status is one of connected, stale, disconnected, no_window, no_gameplay. |
| The four cards | `GameState.hand` (list of `CardSlotState`: `slot`, `card` or `None`, `confidence`, `margin`, `dimmed`) and `GameState.slot_of(card)` | `card` is `None` when vision isn't sure. Never fill it in. |
| Elixir | `GameState.elixir` (float), `elixir_whole`, `elixir_confidence`, `elixir_detail` (bar vs digit) | |
| Where to put a card | `GameState.positions[name]` gives `u, v` (normalised), `x, y` (frame px) and `screen_x, screen_y` (desktop px) | Names are the Phase 1 positions plus left, right, left_lane, right_lane, front and back. |
| Is a command possible now? | `GameStateValidator.evaluate_all(commands_from_phase1(report), state)` | Returns `ActionRecommendation`s in Phase 1 dispatch order, with projected elixir and hand through the phrase. |
| Card rotation | `GameState.rotation` (dict from `CardTracker.RotationInfo`) | Slot changes and the inferred played card. |
| Timing | `GameState.latency_ms` (per stage) and `frame_timestamp` | |

## 2. Recommended Phase 3 flow (simulator only)

```
Phase 1 VoiceEngine result
  -> commands_from_phase1(result.report)           # executable only, dispatch order
  -> GameStateValidator.evaluate_all(cmds, store.snapshot())
  -> for each recommendation with status == "valid":
        re-read a FRESH snapshot (age < max_state_age_s) and re-check the same card/slot
        simulator execution adapter: select rec.slot, then click (target.screen_x, target.screen_y)
        wait for the CardTracker to report the slot change (confirms the play happened)
```

Put input code in a new module, for example `royalevoice/execution/simulator_adapter.py`.
Keep it separate from anything that could reach another window, and have it refuse to act
unless the target window's title is exactly `RoyaleVoice Training Simulator`.

## 3. Rules Phase 3 must keep

- Live original-game mode stays **recommendation only** (master spec). Only the project's
  own simulator may receive input. Keep live and simulator adapters in separate modules.
- STOP, PAUSE and CANCEL arrive first in dispatch order (`priority` 110/100/100). Check them
  before every action, and drop queued actions on STOP or CANCEL.
- Act only on `status == "valid"` with a state younger than `Thresholds.max_state_age_s`
  (default 1.0 s). Anything else is shown to the user, not acted on.
- Vision code must keep reading pixels only. `test_runtime_vision_code_does_not_read_simulator_state`
  fails if `royalevoice/vision`, `game` or `integration` import the simulator.
- Recognition below the thresholds in `royalevoice/vision/vision_config.json`
  (`card_match.min_score` 0.75, `min_margin` 0.03) is reported as unknown. Do not lower these
  just to make an action happen.

## 4. Things to know

- **Coordinates.** `screen_x/screen_y` already include the capture origin. If the window
  moves, the next frame's positions move with it. If capture falls back to the whole
  monitor, the origin is the monitor's top-left.
- **Latency budget.** Vision takes about 14 ms per frame plus 4–10 ms capture in our
  sandbox (see PHASE2_REPORT.md). Validation is under 1 ms. Measure again on the target PC with
  `python -m royalevoice vision bench`.
- **Elixir after a play.** The simulator deducts the cost immediately, but vision sees it
  one frame later (about 100 ms at 10 FPS). `evaluate_all` already projects elixir through a
  multi-card phrase. A queue should do the same between frames.
- **Templates.** If the simulator's card art changes, regenerate the reference images with
  `python -m royalevoice vision templates --from-renderer` and run `pytest tests/test_vision.py`.
- **Not tested on Windows by us.** The Win32 window lookup (`_find_window_win32`) and
  capture on Windows haven't been run yet. Run `python -m pytest -q` and
  `python -m royalevoice vision bench` on the Windows PC first.
