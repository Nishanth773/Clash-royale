# Phase 2 completion report: training simulator and computer vision

**Result: 15 of 16 acceptance criteria PASS, 1 PARTIAL, 0 FAIL.**
The PARTIAL is #11 (voice). Spoken audio was not run through a real microphone and speech
model, for the same reason as the Phase 1 audit: this sandbox has neither.

> **The training simulator is not Clash Royale.** It is an original, Clash Royale-inspired
> practice arena. All graphics, including the 47 card faces, are drawn from code
> (`royalevoice/simulator/cards.py`, `render.py`). No Clash Royale assets are extracted,
> copied or distributed. **No testing against the original game has been done**, and
> nothing in Phase 2 connects to it.

Phase 2 validates and recommends only. Every `ActionRecommendation` has `"execute": false`
and `"mode": "recommendation_only"`. Nothing selects, taps, clicks or deploys a card.
There is no execution queue and no HUD.

## 1. Existing repository analysis (before Phase 2)

- One package, `royalevoice/`, containing:
  - `voice/`: microphone and file sources, high-pass filter, VAD, preprocessing, Whisper and Vosk recognisers, and `VoiceEngine` threads
  - `intelligence/`: normaliser, matcher, parser, aliases and `CommandValidator`
  - `config/`: `cards.json` (47 cards) and `positions.json` (11 positions)
  - `models.py`
  - the CLI
- 171 tests.
- **The Phase 1 interface** is `ValidationReport.to_dict()`, `schema_version` "1.0", defined in
  `docs/command_schema.json`:
  - Each command has `action` (deploy, pause, stop, resume, cancel, correct), `card`,
    `position`, `verdict` (executable, needs_clarification, rejected), `priority`,
    `confidence` and `reasons`.
  - Phase 2 reads this format and does not change it (`integration/phase1_adapter.py`).
- **Phase 1 files modified:** only `royalevoice/cli.py`, with 9 added lines to register the
  Phase 2 subcommands, and `tests/conftest.py`, where fixtures were added. No Phase 1 logic
  changed. All 171 Phase 1 tests still pass.

## 2. What was built

| Module | Files | What it does |
|---|---|---|
| A Simulator | `simulator/config.py, cards.py, elixir.py, game.py, render.py, main.py` | Pygame window "RoyaleVoice Training Simulator": two-lane arena, river, 2 bridges, 6 towers, player and enemy halves, 4 card slots plus next card, elixir bar and number, rotation (played card goes to the back of the queue), resizable letterboxed window, R reset, Space start/stop, S screenshot plus ground truth. Cards are played by the user with keys or mouse. |
| B Capture | `vision/screen_capture.py` | MSS grab of the window (Win32 or xdotool title lookup), a fixed region, or the whole monitor (the detector then finds the arena in it). Background thread, configurable FPS, ring buffer, timestamps, frame index, resolution and resize events, error counting. `ImageFolderSource` replays saved screenshots, `ArraySource` replays in-memory frames. |
| C Screen detection | `vision/arena_detector.py, screen_detector.py, geometry.py` | OpenCV HSV segmentation: arena block, river, bridges, 6 towers, player and enemy halves, hand panel, 4 slots plus next slot, elixir bar and number. Status: gameplay, overlay (stopped), partial or no_game. Works at any window size. |
| D Cards | `vision/card_templates.py, card_detector.py, card_tracker.py`, `assets/cards/templates/` | Colour NCC against 47 reference images, with a grey tie-break on the name strip when two cards are close. Reports score, margin and a dimmed flag. Below `min_score` 0.75 or `min_margin` 0.03 a slot is **unknown**, never guessed. The tracker debounces over frames, records slot changes and infers which card was played. |
| E Elixir | `vision/elixir_detector.py`, `assets/digits/` | Two separate readings, bar fill fraction and digit templates 0–10, cross-checked. Confidence drops and an issue is raised when they disagree. |
| F Positions | `vision/coordinate_mapper.py, calibration.py` | Normalised arena coordinates from detected landmarks. All 11 Phase 1 positions plus left, right, left_lane, right_lane, front and back, mapped to frame and desktop pixels. Calibration is saved as normalised JSON with optional per-position overrides. |
| G GameState | `game/game_state.py, simulator_connection.py`, `vision/pipeline.py` | `GameState` holds connection, resolution, screen status, 4 cards with confidence, rotation, elixir with confidence, arena, towers, bridges, positions, timestamp and per-stage latency. `GameStateStore` is thread-safe. `VisionService` updates it continuously. |
| H Phase 1 integration | `integration/phase1_adapter.py, command_validator.py, runner.py` | Phase 1 report → commands in dispatch order → checks for hand, elixir (projected through multi-card phrases), position and placement, confidence, connection, staleness and stopped state → recommendation. `assist --voice` connects the Phase 1 `VoiceEngine`. |
| I Debug | `vision/debug_view.py` | OpenCV window or `--snapshot`: screenshot with slot boxes, names, confidences, elixir, arena, towers, bridges, positions, latency and the GameState JSON. Development only. |
| J Tests | `tests/test_simulator.py, test_vision.py, test_gamestate_integration.py, test_live_simulator.py`, `tests/data/sim_screens/` | See section 3. |
| CLI | `phase2_cli.py` | `simulator`, `vision debug / templates / calibrate / bench`, `assist`. |

**Statuses returned:** valid, card_unavailable, insufficient_elixir (with wait estimate),
unknown_position, invalid_placement, low_recognition_confidence, simulator_disconnected,
stale_state, not_in_gameplay, not_executable (Phase 1 refused or asked to clarify), control
(pause, stop, resume, cancel) and nothing_to_correct.

**Pixels only.** Runtime vision, game and integration code never imports the simulator.
`test_runtime_vision_code_does_not_read_simulator_state` checks this. The simulator's
`ground_truth()` is used only by tests to grade what vision reported.

**Differences from the suggested structure:**
- The simulator's `arena.py` and `simulator_config.py` became `render.py` (drawing) and `config.py` (layout and settings).
- Assets live in `royalevoice/assets/` so they ship with the package.
- Runtime logs go to `logs/`, which is git-ignored.

## 3. Test results

Commands: `xvfb-run -a python -m pytest -q`, run on Python 3.13 and 3.11.
Result: **252 passed, 2 skipped** on both versions. The 2 skips are the Phase 1 real speech-model
tests, which need a downloaded Whisper or Vosk model.

| Kind | Where | Result |
|---|---|---|
| Phase 1 unit tests (unchanged) | test_parser, test_aliases, test_validator, test_output_schema, test_voice, test_misc, test_recognizer_integration | 171 passed, 2 skipped |
| Phase 2 unit tests on rendered frames and prerecorded screenshots | test_simulator (17), test_vision (32), test_gamestate_integration (30) | 79 passed |
| **Simulator integration** (real simulator window + real MSS screen capture) | test_live_simulator (2) | 2 passed under Xvfb. Skipped automatically on machines with no display. |
| **Original Clash Royale game** | none | **Not tested. Not supported in Phase 2.** |

Coverage by requirement:
- **Simulator:** initialisation, deck and rotation, elixir regeneration, start/stop, reset, play rules, resizing and rendering.
- **Capture:** buffer, FPS, timestamps, resize events, error counting, folder replay, finding the game in a full desktop image.
- **Screen detection:** resolutions 300x540 to 1920x1080 including landscape, stopped overlay, non-game images (black, noise, random), partially covered UI.
- **Cards:** all cards, dimmed cards, unknown card not fabricated, covered slot, adding a template, rotation through real plays, debounce.
- **Elixir:** full range sweep, partial bars, bar and digit disagreement, missing UI.
- **Positions:** every Phase 1 position mapped, sides, resolution independence, window origin, calibration round trip and overrides.
- **GameState:** built from pixels, continuous updates by `VisionService`, connection states, snapshot copies.
- **Phase 1 integration:** reads real Phase 1 output, rejects unknown formats, every validator status, projected elixir, corrections, `AssistSession` text and voice-engine paths.

**Accuracy sweep** (`scripts/vision_accuracy.py`, saved in `docs/perf/accuracy.json`). These
are rendered simulator frames, graded against simulator ground truth:
- **Cards:** 576/576 correct, 0 unknown, 0 wrong. That covers all 47 cards, 6 window sizes (300x540, 400x700, 540x960, 720x1280, 1280x720, 1080x1920) and both affordable and dimmed states. The smallest winning margin was 0.125.
- **Elixir:** 246/246 readings within 0.15 of the true value (max error 0.081) across 41 values from 0 to 10 at the same 6 sizes. The digit was correct 246/246.

**Live checks** under Xvfb, with the simulator in its own process and the whole 1280x1024 screen captured:
- `vision debug --snapshot`, `vision calibrate` and `assist --once` all worked.
- `assist --once` example:
  - "Valkyrie" → card_unavailable
  - "Fireball left bridge" → valid, slot 2, desktop pixel computed
- The 150-frame bench classified 150/150 frames as gameplay.

## 4. Performance

Measured in this sandbox: Linux, 4 vCPU, no GPU, Xvfb display. Capture was the whole
1280x1024 screen with the live simulator, because the title lookup can't see the window
under Xvfb. Raw data: `docs/perf/live_monitor_10fps.json` and `live_monitor_unpaced.json`.

| Stage (ms) | p50 | p95 |
|---|---|---|
| Screen capture (MSS, 1280x1024) | 8.2 | 11.4 |
| Arena detection | 5.8 | 8.2 |
| Screen/hand detection | 3.4 | 4.3 |
| Card recognition (4 slots + next) | 4.2 | 5.6 |
| Elixir detection | 0.5 | 0.8 |
| Coordinate mapping | 0.1 | 0.2 |
| **Total vision (excluding capture)** | **14.1** | **18.5** |
| Phase 1 command → recommendation | under 1 | |

- **At 10 FPS:** 9.98 FPS achieved, CPU 35% of one core, RSS 95 MB.
- **Unpaced:** 32.7 FPS.
- **Memory:** stable over 2,200 frames (76–77 MB). The growth in the first seconds is one-time warm-up.
- **Earlier window-region capture** of 540x960: capture 3.7 ms p50, total vision 15 ms.

**Bottlenecks found and fixed:**
1. **CPU at 3.2–3.4 cores at 10 FPS.** OpenBLAS busy-waiting on the template matrix product. Switched to `einsum`, which brought it down to about 0.35 of a core.
2. **Arena detection on large frames.** Detection now runs on a downscaled copy capped at 200,000 pixels (`detection_pixels`). Results are mapped back to full resolution.

**Remaining bottleneck:** capturing the whole screen. Capturing just the window (the normal
case on Windows) is about 2x faster.

## 5. Honest limits

- **Windows not run by us.** The target is Windows, but everything was run on Linux. The
  Win32 window-title lookup (`_find_window_win32`) has never been executed. If it fails,
  capture falls back to the whole monitor, which works but is slower. Please run
  `python -m pytest -q` and `python -m royalevoice vision bench` once on the PC.
- **Spoken voice → recommendation, end to end.** Not run with a real microphone and Whisper
  (no mic or model download here). The path from the Phase 1 `VoiceEngine` into Phase 2 *is*
  tested: real VAD, engine and parser, with a scripted recogniser in place of Whisper
  (`test_assist_session_receives_voice_engine_results`).
- **Same art for recognition and display.** Recognition is matched to this simulator's own
  card art. It would not recognise the original game's cards, and it isn't meant to.
- **Off-screen frames in unit tests.** Unit tests render frames off-screen, which gives the
  same pixels a capture would see. The two live tests and the bench use real screen capture.

## 6. Acceptance criteria

| # | Criterion | Result | Evidence |
|---|---|---|---|
| 1 | Training simulator runs independently | **PASS** | `python -m royalevoice simulator`, a separate process and window. test_simulator.py (17). Launched as a subprocess in test_live_simulator.py. |
| 2 | Screen capture works | **PASS** | MSS live capture of the running simulator (test_live_simulator.py, bench 150/150 frames). Buffer, FPS, timestamps, resize and replay tests in test_vision.py. Tested on Linux only. Windows title lookup not run (section 5). |
| 3 | Actual rendered screen analysed | **PASS** | Pipeline input is only `Frame.image` pixels. A static import check proves vision doesn't read simulator state. Live tests read from the real screen. |
| 4 | Gameplay area detected | **PASS** | `ScreenDetector` statuses. Tests across 7 sizes, overlay, non-game and partial cases. Live: 150/150 frames gameplay. |
| 5 | Four cards recognised | **PASS** | 576/576 on all 47 cards, 6 sizes, dimmed and affordable. Live test reads the seed-7 hand from the real screen. Unknown is returned rather than guessed. |
| 6 | Card rotation tracked | **PASS** | `CardTracker`, tested through real plays in the simulator (slot change, played card, next card moving in, debounce). |
| 7 | Elixir detected visually | **PASS** | Bar plus digit, cross-checked. 246/246 within 0.15. Disagreement lowers confidence. |
| 8 | Arena regions identified | **PASS** | Arena, river, 2 bridges, 6 towers, player and enemy halves, hand and elixir regions. Shown in the debug view and tested. |
| 9 | Coordinate mapping works | **PASS** | 17 named positions, resolution-independent, desktop origin added, calibration saved and loaded, overrides. Live test checks the target lies inside the captured frame. |
| 10 | GameState updates continuously | **PASS** | `VisionService` thread → `GameStateStore`. Tested with frame indices increasing. Live bench at 10 FPS. |
| 11 | Phase 1 voice commands received | **PARTIAL** | Phase 1 structured output (dataclass or JSON, schema 1.0) is received and checked. `VoiceEngine` results are received through `AssistSession.handle_voice` (tested with a scripted recogniser). Speaking into a real mic with Whisper has not been run here. |
| 12 | Commands validated against GameState | **PASS** | `GameStateValidator`, with every status tested. Live: Fireball left bridge → valid, slot 2. |
| 13 | Recognition confidence reported | **PASS** | Per-card score, margin and dimmed flag. Elixir confidence with bar and digit detail. Screen confidence. All in GameState and recommendations. |
| 14 | Processing latency measured | **PASS** | Per-stage latency on every GameState. `vision bench` measures CPU, RSS and FPS (section 4, JSON in docs/perf). Measured in this sandbox, not yet on the Windows PC. |
| 15 | Automated tests pass | **PASS** | 252 passed, 2 skipped (Phase 1 real-model tests) on Python 3.11 and 3.13. |
| 16 | Documentation complete | **PASS** | README (install, run, test, simulator disclaimer), ARCHITECTURE.md, this report, PHASE3_INTEGRATION_GUIDE.md, CLAUDE.md. |

**To turn #11 into PASS, run on your PC:** `python -m royalevoice simulator` in one terminal, then
`python -m royalevoice assist --voice` in another, and say "Fireball left bridge".

## 7. Install, run, test

See README.md, section "Phase 2: training simulator and vision". In short:

```powershell
pip install -r requirements.txt
python -m pytest -q
python -m royalevoice simulator
python -m royalevoice vision debug
python -m royalevoice assist --voice
```

## 8. Files

**Created**
- royalevoice/simulator/: `__init__.py`, `config.py`, `cards.py`, `elixir.py`, `game.py`, `render.py`, `main.py`
- royalevoice/vision/: `__init__.py`, `geometry.py`, `config.py`, `vision_config.json`, `screen_capture.py`, `arena_detector.py`, `screen_detector.py`, `card_templates.py`, `card_detector.py`, `card_tracker.py`, `elixir_detector.py`, `calibration.py`, `coordinate_mapper.py`, `pipeline.py`, `debug_view.py`, `performance.py`
- royalevoice/game/: `__init__.py`, `game_state.py`, `simulator_connection.py`
- royalevoice/integration/: `__init__.py`, `phase1_adapter.py`, `command_validator.py`, `runner.py`
- royalevoice/`phase2_cli.py`
- royalevoice/assets/: `__init__.py`, `cards/templates/` (47 PNG plus `index.json`), `digits/` (0–10 PNG plus `index.json`)
- scripts/: `make_sim_screenshots.py`, `vision_accuracy.py`
- tests/: `test_simulator.py`, `test_vision.py`, `test_gamestate_integration.py`, `test_live_simulator.py`, `tests_helpers_voice.py`
- tests/data/sim_screens/: 6 PNG plus 6 ground-truth JSON
- docs/: `PHASE2_REPORT.md`, `PHASE3_INTEGRATION_GUIDE.md`, `perf/accuracy.json`, `perf/live_monitor_10fps.json`, `perf/live_monitor_unpaced.json`

**Modified**
- royalevoice/`cli.py`: registers the Phase 2 subcommands (+9 lines)
- tests/`conftest.py`: Phase 2 fixtures; SDL dummy driver for off-screen rendering
- `requirements.txt`, `pyproject.toml`: pygame, opencv-python, mss, psutil; package data for assets; version 0.2.0
- `.gitignore`: logs/
- `README.md`, `docs/ARCHITECTURE.md`, `CLAUDE.md`: Phase 2 sections
