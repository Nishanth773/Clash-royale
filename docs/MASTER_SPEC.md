# RoyaleVoice AI — master spec (as given by the project owner, condensed)

**Vision.** A voice-controlled Clash Royale assistant that understands spoken instructions,
observes the game screen, identifies the four cards in hand, maps arena positions, tracks
elixir, and plans validated actions. Windows desktop, Android via ADB (observation),
emulators.

**Stack.** Python 3.11; Faster-Whisper or Vosk; sounddevice; OpenCV; MSS; ADB; PyAutoGUI;
ONNX Runtime (optional); PyQt6; NumPy; SQLite; pytest. Simplest reliable implementation first.

**Modules.** voice/, intelligence/, vision/, game_state/, execution/, queue/, hud/, config/,
assets/, tests/ — independent, connected by structured data models.

**Non-negotiable.**
1. Offline speech recognition. 2. Offline intent interpretation. 3. Offline vision.
4. No cloud LLMs for real-time commands. 5. No gameplay screenshots to cloud services.
6. Validate every command before planning. 7. Never execute uncertain card/coordinate predictions.
8. Never assume a fixed hand order. 9. Support changing resolutions. 10. Responsive UI.
11. Background threads / async. 12. Pause and Cancel are high priority. 13. Record real latency.
14. Comprehensive error handling. 15. Automated tests. 16. Preserve completed work.
17. Don't present mocks as real. 18. Keep documentation current.

**Execution policy.**
- LIVE GAME MODE: observe, recognise, understand voice, compute recommended card and
  placement, show it in the HUD. Do not inject automated input into Clash Royale.
- SIMULATOR MODE: a training environment owned by this project; executes selection and
  placement, demonstrates voice-to-action, queueing and cancellation.
- Execution adapters stay separate so simulated commands can't reach the live game.

**Per phase.** Inspect repo, read CLAUDE.md, reuse, plan, implement, test, fix, verify earlier
phases, update docs, report changed files and results. Don't restart, delete working code,
skip tests, or move on before verification.

**Owner's note on APIs.** Google / Gemini APIs may be used; other cloud LLM APIs may not.
Within the rules above that means: optional, off by default, text only, never in a
real-time-critical path.

## Phase 1 — core AI foundation
A. Microphone engine: init, device selection, continuous capture, VAD, preprocessing, noise
handling, offline recognition, timestamps, confidence, error handling, background processing.
B. Clash Royale terminology (Valkyrie, Hog Rider, Fireball, Skeleton Army, Musketeer,
Mini P.E.K.K.A, The Log, Knight, Wizard, Arrows, Goblin Barrel); short natural instructions.
C. Intent parser → `{"commands": [{"action", "card", "position"}]}`; single, multiple,
aliases, position synonyms, corrections, ambiguous, invalid, pause, resume, cancel.
D. Configurable aliases (Skarmy, Hog, Mini P, Log …), add and edit.
E. Validation: card, position, missing info, ambiguity, ordering, confidence thresholds.
F. 40+ parsing tests. No vision, execution or HUD in this phase.
