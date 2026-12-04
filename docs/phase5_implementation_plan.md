# Phase 5 implementation plan: the original Clash Royale as a second game target

Written before any Phase 5 code, after auditing Phases 1 to 4 (CLAUDE.md, README,
ARCHITECTURE, PHASE1 to PHASE4 reports, and the code they describe).

## 0. Scope decision: observation and recommendations only, no input to the original game

The Phase 5 brief asks for automated input to the original game, but also says *"Never
bypass game security, anti-cheat or platform restrictions"* and *"Do not attempt to automate
protected or unsupported interactions"*. Supercell's Terms of Service forbid the input part.

- [Terms of Service](https://supercell.com/en/terms-of-service/en), effective 6 Nov 2024,
  §1.1, forbids: *"Use or take part (directly or indirectly) in the use of cheats,
  exploits, automation software, emulators, bots, hacks, mods or any unauthorized third-party
  software designed to modify or interfere with the Service"*. The listed consequences
  include *"terminating your Account"*, together with all purchased and earned items
  (§1.2).
- The [Safe and Fair Play](https://supercell.com/en/safe-and-fair-play/) page lists
  *"'Bots', or gameplay automation services or scripts"* as prohibited third-party software,
  which *"will result in a permanent ban for any offending account(s)."*

A program that clicks cards into the arena on your behalf is gameplay automation, even when
you give each command by voice, and Clash Royale battles are against real players. So:

| Brief item | Phase 5 decision |
|---|---|
| Detect the game, its window and its state (§3) | **Build.** Read-only: window list, window rect, foreground and minimised state, screen pixels |
| Real-time capture of the game window (§4) | **Build.** Same MSS capture as Phase 2, aimed at the game window |
| Vision on the real game: arena, towers, bridges, cards, elixir (§5) | **Build**, with separate original-game calibration, from your own screenshots |
| Coordinate mapping, validated against the real game (§6) | **Build and validate visually**: overlay plus your confirmation. No clicks |
| Input adapter and execution in the original game (§7, Stage C, input part of Stage E) | **Not built: blocked by the platform's terms.** The executor keeps refusing any window except the training simulator |
| HUD: target selector, status, live preview, cards, elixir, mapping (§8) | **Build.** For the original game the Execution switch is disabled with the reason shown, and commands produce recommendations |
| Real microphone plus Whisper or Vosk on Windows (§9) | **Build and test on your PC.** Works with both targets: simulator (execute) and original game (recommend) |

The project's own master spec already says this: *"Live-game mode is recommendation-only.
Only the project's own simulator may receive input."* Phase 5 keeps that rule and finally
makes the live-game recommendation mode real. The training simulator stays the place where
voice-to-action execution runs.

**Residual risk to flag:** the ToS also lists *"emulators"*. If Clash Royale on your PC runs
inside a third-party Android emulator, that is between you and Supercell. Phase 5 only reads
the screen and never touches the game's process, memory, files or network. Google Play Games
for PC is Google's own platform. Stage A finds out which one you have.

## 1. Audit: what is reused, what is simulator-specific

| Area | Module | Original game |
|---|---|---|
| Voice, parsing, aliases, validation | `voice/`, `intelligence/` | **Reuse unchanged.** Card names come from `config/cards.json` |
| Command contract | `models.py`, `docs/command_schema.json` | Reuse unchanged |
| GameState, GameStateStore, connection states | `game/` | Reuse. Add a `target` field (`simulator` or `original`) |
| Recommendation path (Mode A) | `integration/` (`GameStateValidator`, `runner.py`), `Runtime` Mode A | **Reuse unchanged.** This is the original-game "action" |
| Thresholds (min card confidence 0.35, elixir 0.5, mapping 0.5, max age 1 s) | `integration/command_validator.py` | Reuse. May be made stricter for the original game, never looser |
| Capture | `vision/screen_capture.py`: `MSSSource(title=...)` finds the window by **exact title** (Win32 `FindWindowW` / xdotool) | Mechanism reusable. **The lookup is simulator-specific:** a game host's title, class and process differ, so a target-specific window finder is needed |
| Arena detection | `vision/arena_detector.py`: HSV colour segmentation with thresholds tuned to the simulator's flat drawn colours (`vision_config.json`) | **Simulator-specific.** The real arena is textured and changes with arena and season. Needs its own config, re-tuned on real screenshots |
| Screen classification (gameplay, menu, overlay) | `vision/screen_detector.py` | Logic reusable. Hand band and elixir bar geometry must be re-measured for the real UI |
| Card recognition | `vision/card_detector.py` and templates in `assets/cards/templates` (generated from the simulator renderer) | Matcher reusable, **templates are simulator art.** Real templates must come from your own captures, stored locally and never committed (they are Supercell's copyrighted artwork and this repo is public) |
| Elixir | `vision/elixir_detector.py` (bar plus digit templates) | Re-measure the bar, collect new digit templates |
| Coordinate mapping | `vision/coordinate_mapper.py`, `config/positions.json` (normalised u, v in the arena) | Transform reusable. The u, v of each named position must be **re-validated on the real arena**; the river and bridge rows differ |
| Card tracker and rotation | `vision/card_tracker.py` | Reuse unchanged |
| Execution (input, executor, confirmation) | `execution/` | **Not used for the original game.** Title-locked to "RoyaleVoice Training Simulator"; nothing changes there |
| HUD | `hud/controller.py` builds `MSSSource()` (simulator title) and one Runtime | Add a target selection that picks the source and vision profile. The Runtime for the original game is always Mode A |

**Windows dependencies.** Nothing new is strictly needed: ctypes reaches `user32`
(EnumWindows, GetWindowThreadProcessId, IsIconic, WindowFromPoint) and `psutil`, already
a dependency, gives process names. On Windows, `mss` captures what is on screen, so the game
window must be visible and not covered. Some hosts render with GPU surfaces that `mss` might
capture as black; Stage A checks this.

**Is the current architecture compatible?** For observation, yes, if the game host is a
normal top-level window whose pixels are capturable. If capture comes back black, the
fallback is Windows Graphics Capture (the `windows-capture` package). That would be one new
dependency, justified only if Stage A shows it is needed.

## 2. Architecture

```
GameTarget (new, royalevoice/targets/)
  ├─ SimulatorTarget   title "RoyaleVoice Training Simulator", vision profile "simulator",
  │                    execution allowed (Phase 3, unchanged)
  └─ OriginalGameTarget  read-only:
        find(): EnumWindows -> candidates (title, class, process exe, rect, visible, minimised)
                -> match the host profile found in Stage A (e.g. Google Play Games or emulator)
                -> reject the simulator's title and RoyaleVoice's own windows
        status(): running / not_running / minimised / covered / not_foreground / ok
        capture rect: the window's client area (excluding the host's own toolbar)
        vision profile "original": vision_config_original.json + calibration_original.json
                                   + templates in %APPDATA%/RoyaleVoice/original_templates/
        execution: NOT AVAILABLE (reason string shown in the HUD)

AppController(target=...) -> source = target.capture_source(); pipeline = VisionPipeline(profile)
Runtime(execution=False for original)  -> recommendations (Mode A), same voice/text path
HUD: "Target: Training Simulator | Original Clash Royale" selector, target status badge,
     mapping status, Execution switch disabled for the original game with the reason
```

Frozen-frame detection is added to the shared capture: if the frame hash stays unchanged
for N seconds during gameplay, the state becomes stale. This also benefits the simulator.

## 3. Stages

| Stage | Work | Needs |
|---|---|---|
| **A: Connection** | `scripts/phase5_probe.py`, read-only: lists top-level windows with process name, class, rect, visible and minimised state, plus known install paths (Google Play Games, common emulators). It grabs one screenshot of the candidate window to check capture isn't black. No input of any kind. From that output, write the OriginalGameTarget host profile | Your Windows PC: run one script, or connect this thread to it |
| **B: Observation** | Collect 30 to 50 real screenshots (battle start, mid-battle, home, menus, end screen) with the probe's `--save` option; re-tune the arena, hand and elixir detection in `vision_config_original.json`; build card templates for your deck from captures (local only); verify per-element accuracy and confidence; show the live game in the HUD with the overlay | Your screenshots and your deck list |
| **B2: Mapping validation** | Overlay every named position (left_bridge, center, ...) on live frames; you confirm each sits where you would place a card, in several window sizes. Mapping confidence below threshold means Unknown | Your visual check |
| **C: Input** | **Not done (ToS).** Instead, regression-test that the executor refuses the original-game window (unit test plus Stage A live check) | none |
| **D: Voice** | Real mic plus Whisper (`base.en`/`tiny.en`) on Windows: `royalevoice bench`, `listen`, then HUD Start listening; measure speech-to-command; recogniser errors shown in the HUD | Your PC, one-time model download |
| **E: Full system (observation)** | Real mic → Whisper → parser → original-game vision → GameStateValidator → **recommendation** in the HUD ("Knight is in slot 2, 4.3 elixir, left bridge mapped: OK to play"). Execution end to end stays verified on the training simulator with the same voice path | Your PC |

Regression rule: the full suite runs after each stage. Simulator tests must stay green.

## 4. Risks

- Clash Royale may not be available in your PC environment in a capturable form.
  Stage A reports exactly what it finds.
- Real-game vision is much harder than the simulator: animations, troops over the river,
  season themes, and emotes over cards. Detection confidence will be lower; Unknown is the
  correct answer when unsure.
- The HUD window must not cover the game (pixel capture). Side by side, or a second monitor.
- Copyrighted art: real card templates stay on your PC (gitignored); docs show only your own
  screenshots that you choose to publish.

## 5. Acceptance criteria (Phase 5 as scoped above)

1. Stage A probe identifies the running game window on your PC, or reports exactly why not.
2. The HUD's Original Clash Royale target captures that window live, never the HUD itself or
   the simulator.
3. On a labelled set of your real screenshots: arena, river, bridges and towers detected;
   per-card accuracy and elixir error reported with confidence; uncertain cases show Unknown.
4. Named positions validated by you on live frames at 2 or more window sizes.
5. Real microphone plus Whisper or Vosk measured on Windows; voice and typed commands go through
   the same path.
6. Voice command on the original game produces a validated recommendation in the HUD, and
   no input is sent (tested).
7. The executor refuses any window other than the training simulator (tested).
8. All Phase 1 to 4 tests pass; simulator execution unchanged.
9. Windows results documented in `docs/phase5_testing_results.md` and `docs/perf/phase5_metrics.json`.

Not an acceptance criterion, by decision: input to, or actions executed in, the original game.
