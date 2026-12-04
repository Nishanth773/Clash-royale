# Phase 5 testing results

Status: **in progress.** Nothing has been tested against the original game yet: Stage A needs
the user's Windows PC.

| Stage | Status | Evidence |
|---|---|---|
| A: Connection (detect host, window, capture) | **Not tested on the real game.** Code implemented; Windows code paths not run | Waiting for `scripts/phase5_probe.py` output from the user's PC |
| B: Observation (real-game vision, calibration) | Not started: needs real screenshots | none |
| B2: Coordinate mapping on the real arena | Not started | none |
| C: Input to the original game | **Blocked by platform terms** (Supercell ToS section 1.1): not implemented by decision | `tests/test_original_target.py`: the executor refuses a "Clash Royale" window; the original target never creates an executor |
| D: Real microphone plus Whisper or Vosk | Not tested: no audio device or model download in the build environment | none |
| E: Full system (observation) | Not started | none |

## Tested successfully (Linux, fake window lists and synthetic pixels; plumbing only, not real-game evidence)

`tests/test_original_target.py` (17) and `tests/test_hud_ui.py::test_game_target_selector_original_is_read_only` (1):

- exact-title window selection, never the simulator, RoyaleVoice's own window or own process;
- not running, two or more windows, minimised and too small are reported with a reason;
- capture of the game's client area only, with no fallback to the whole monitor;
- frozen and black frame detection; covered-window and foreground issues;
- the uncalibrated original-game state recognises nothing, and commands are rejected with
  `not_in_gameplay`;
- the original target never builds an executor, even with execution on at launch, and
  `set_execution(True)` is refused;
- target switching rebuilds services, execution is never carried over, and no threads leak;
- the `royalevoice/targets/` package imports no input API.

Regression: **345 passed, 2 skipped** on Python 3.13 and 3.11 (`xvfb-run`). The 2 skips are the
real speech-model tests.

The app was launched with `--target original` and no game running: exit 0, header "not running",
and a reason shown in the preview (`docs/screenshots/phase5/hud_original_target_no_game.png`).
