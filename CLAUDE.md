# RoyaleVoice AI — working notes for Claude

Read this before changing anything. The master spec lives in docs/MASTER_SPEC.md.

## Rules (from the master spec)
- Core speech, intent and vision must work offline. No cloud LLM in a real-time path.
  The only cloud piece is `intelligence/cloud_fallback.py` (Gemini, text only, OFF by default,
  output still validated). Never send audio or screenshots anywhere.
- Every command goes through `CommandValidator` before anything acts on it.
  Uncertain (ambiguous, low confidence, missing info) = NEEDS_CLARIFICATION, never EXECUTABLE.
- Live-game mode is recommendation-only. Only the project's own simulator may receive input.
  Keep live and simulator execution adapters in separate modules.
- Don't assume a fixed card-hand order. Support any screen resolution.
- Pause and Cancel are high priority (validator PRIORITY table, engine applies them first).
- Don't claim mocked features are real. Tests that use fakes say so.
- Keep modules independent; talk through `royalevoice/models.py` dataclasses.
- The JSON command output is a contract: change docs/command_schema.json and bump
  SCHEMA_VERSION together, and keep tests/test_output_schema.py green.

## Layout
royalevoice/config        card catalogue (cards.json), positions (positions.json), Settings
royalevoice/intelligence  normalizer -> matcher -> parser -> validator; aliases; optional Gemini fallback
royalevoice/voice         sources (mic/file) -> HPF -> VAD -> preprocess -> recognizer -> engine; latency
royalevoice/app.py        builds the text pipeline from Settings
royalevoice/cli.py        `python -m royalevoice ...`
tests/                    pytest; real-model tests skip unless a model is configured
royalevoice/simulator     Phase 2 training simulator (pygame). NOT Clash Royale; all art drawn from code
royalevoice/vision        capture (MSS) -> arena/screen detection -> cards, elixir -> coordinates; pipeline, debug view
royalevoice/game          GameState, GameStateStore (thread-safe), connection status
royalevoice/integration   Phase 1 report -> commands -> GameStateValidator -> recommendations (execute=false)
royalevoice/assets        card + digit reference images (regenerate: vision templates --from-renderer)
royalevoice/execution     Phase 3: SimulatorAdapter (exact window, input), ActionExecutor, VisualConfirmer, Runtime
royalevoice/targets       Phase 5 game targets: simulator | original (read-only window finder + capture)
royalevoice/hud           Phase 4 desktop app: AppController (no Qt) + PySide6 MainWindow, history, metrics

## Phase 2 rules
- Vision reads pixels only. Nothing under royalevoice/vision, game or integration may import
  royalevoice.simulator (test_runtime_vision_code_does_not_read_simulator_state enforces it).
  Ground truth from the simulator is for tests only.
- Never invent a recognition: below min_score or min_margin a slot is `null`/unknown.
- Phase 2 only recommends. ActionRecommendation.to_dict() always has execute=false.
- Never claim testing against the original game; there is none.

## Phase 3 rules
- Input goes ONLY to the window titled exactly "RoyaleVoice Training Simulator", via
  royalevoice/execution. Nothing outside execution/ may import it (tests enforce this).
- Execution is off by default (ExecutionConfig.enabled False; `run --execute` turns it on).
- Before every action: fresh GameState + GameStateValidator + window checks + emergency flags.
- Confirmation only from vision (CardTracker changes). Never retry automatically.
- Config may tighten Phase 2 thresholds, never loosen them.

## Phase 4 rules
- The HUD never re-implements voice, vision or execution: AppController builds ONE store,
  ONE pipeline/VisionService, ONE Runtime/executor, at most ONE VoiceEngine session.
- Widgets are only touched on the GUI thread (QTimer pull); workers only feed history/metrics.
- A command is shown "completed" only after executor confirmation == "confirmed".
- Metrics are measured values or None (shown N/A). Never placeholder numbers.
- hud/ must not import input APIs, ADB or royalevoice.simulator (test enforces it).

## Phase 5 rules
- The ORIGINAL Clash Royale is a read-only target: window lookup, screen capture, vision,
  recommendations. No input path (Supercell ToS 1.1 forbids automation software/bots).
  royalevoice/targets must not import execution or any input API (test enforces it).
- Never apply simulator templates/colours to real-game frames. Real-game reading lives in
  targets/original_vision.py (layout measured on the user's captures); cards come only from the
  user's own templates, otherwise Unknown.
- Real-game card templates are Supercell artwork: keep them in the user folder, never commit them.
- Don't claim anything about the real game from fakes; real-game results come from the user's PC.

## Workflow per phase
1. Read this file, docs/ARCHITECTURE.md and the relevant modules.
2. Plan, implement, run `python -m pytest -q` (all must pass), update docs, report changed files.
3. Don't delete working functionality. Don't start the next phase until this one is verified.

## Commands
python -m pytest -q
python -m royalevoice parse "hog left bridge then log right"
python -m royalevoice bench samples/tts --realtime
python -m royalevoice simulator
python -m royalevoice vision debug
python -m royalevoice assist --once "fireball left bridge"
python -m royalevoice run --execute --once "knight left bridge"   # simulator must be open
python -m royalevoice hud [--open-simulator] [--execute]          # Phase 4 desktop app
xvfb-run -a python -m pytest -q   # Linux headless: includes the live simulator tests
