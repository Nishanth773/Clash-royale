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
Phase 2+ adds: vision/, game_state/, queue/, execution/, hud/ (not created yet on purpose).

## Workflow per phase
1. Read this file, docs/ARCHITECTURE.md and the relevant modules.
2. Plan, implement, run `python -m pytest -q` (all must pass), update docs, report changed files.
3. Don't delete working functionality. Don't start the next phase until this one is verified.

## Commands
python -m pytest -q
python -m royalevoice parse "hog left bridge then log right"
python -m royalevoice bench samples/tts --realtime
