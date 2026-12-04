# Architecture (Phases 1 to 4)

```
 microphone ──► MicrophoneSource ─┐          (PortAudio callback thread: copy only)
 WAV file   ──► FileSource ───────┤
                                  ▼
                       capture thread: HighPassFilter ─► EnergyVAD ──► Utterance queue
                                                                         │
                       speech thread:  prepare_utterance (DC, denoise, gain)
                                         ─► Recognizer (Faster-Whisper | Vosk) ─► Transcript
                                         ─► IntentParser ─► ParseResult
                                         ─► CommandValidator ─► ValidationReport
                                         ─► apply Pause/Resume, emit EngineResult to listeners
```

All data crossing a module boundary is a dataclass from `royalevoice/models.py`:
`Utterance`, `Transcript`, `Command`, `ParseResult`, `ValidatedCommand`, `ValidationReport`.

## voice/
| file | role |
|---|---|
| devices.py | list microphones, select by index / name substring / default (prefers WASAPI on Windows) |
| sources.py | `MicrophoneSource` (bounded queue, drops oldest on overflow, resamples if the device can't do 16 kHz), `FileSource` (real-time or fast replay) |
| vad.py | energy VAD: 300 ms background calibration, adaptive noise floor, 3-frame onset, 240 ms pre-roll, 350 ms hang-over, min/max length |
| preprocess.py | streaming high-pass, DC removal, light spectral gate from the VAD's noise estimate, gain normalisation with clip guard |
| recognizer.py | `FasterWhisperRecognizer` (int8 CPU, greedy, prompt + hotwords with all card names, segment/word timestamps, confidence = exp(avg_logprob)·(1−no_speech) or mean word probability), `VoskRecognizer` (grammar restricted to the command vocabulary), `create_recognizer(auto)` which benchmarks on this PC |
| engine.py | two background threads, error isolation, pause state, latency records |
| latency.py | per-stage timings, p50/p95, CSV/JSON export |

### Choosing the recogniser
`backend: "auto"` loads Whisper `base.en`, times it on a clip, and keeps it if it is under
`auto_latency_budget_ms` (600 ms). Otherwise it tries `tiny.en`, then Vosk if a model path is
set. Run `python -m royalevoice bench samples/tts` on the target PC to see the real numbers.

## intelligence/
| file | role |
|---|---|
| normalizer.py | lowercase, `P.E.K.K.A`→`pekka`, "right now" is not a position, "write bridge"→"right bridge", punctuation → clause marks |
| aliases.py | built-in aliases + mis-hearings from cards.json; user aliases in `%APPDATA%/RoyaleVoice/aliases.json`, add/edit/remove, conflict checks |
| matcher.py | exact longest-phrase match → fuzzy multi-word → partial single word → fuzzy single word |
| parser.py | clause split (`then`, `and`, `after that`, punctuation), corrections (`no`, `actually`, `I mean`, `make that`, `instead`), controls (pause/resume/cancel with scope), shared position (`knight and musketeer in the middle`) |
| validator.py | card/position validity, troop-on-enemy-side, missing/ambiguous info, confidence thresholds, in-phrase cancels, priority order |
| cloud_fallback.py | optional Gemini, text only, off by default; results re-validated |

### Verdicts
- `executable`: every field known, valid, confident.
- `needs_clarification`: missing, ambiguous, or below a confidence threshold.
- `rejected`: unknown card, impossible placement, or cancelled within the same phrase.

Priorities: stop 110, pause/cancel 100, resume 90, correct 50, deploy 0.
`stop` = pause + clear queue; `pause` keeps the queue.

Output contract: `ValidationReport.to_dict()`, versioned by `schema_version` and pinned by
`docs/command_schema.json` (tests/test_output_schema.py).

Stop, pause and cancel accept lower speech confidence (0.40) than deploy/resume (0.55)
because stopping is always the safe direction.

### Correction semantics
- Inside one phrase: `Valkyrie left bridge, no, right bridge` → one command, `corrected: true`.
- Across phrases: `no, right bridge` alone → `{"action": "correct", "position": "right_bridge"}`;
  the queue (Phase 3) applies it to the last queued command and re-runs `check_placement`.


# Phase 2: training simulator, vision, GameState

```
 simulator process (pygame window, "RoyaleVoice Training Simulator")      <- the user plays it
        |  pixels on screen only
        v
 vision/screen_capture  MSSSource (window | region | whole monitor) / ImageFolderSource / ArraySource
        |  Frame(image BGR, timestamp, index, source, origin, capture_ms)   ScreenCapture: thread, fps, ring buffer
        v
 vision/arena_detector  HSV segmentation: grass block, river, bridges, 6 towers -> ArenaLayout
 vision/screen_detector hand panel, 4 card slots + next slot, elixir bar/number; status gameplay|overlay|partial|no_game
 vision/card_detector   colour NCC vs templates (+ grey tie-break), min score/margin -> name or unknown, confidence, dimmed
 vision/card_tracker    debounce over frames, slot changes, played-card inference -> RotationInfo
 vision/elixir_detector bar fill fraction + digit templates, cross-checked -> value, confidence
 vision/coordinate_mapper + calibration   landmarks -> normalised (u, v) -> frame px -> desktop px
        v
 vision/pipeline        VisionPipeline.process(frame) -> GameState (+ per-stage latency)
                        VisionService: background thread -> game/GameStateStore (thread-safe, snapshots, listeners)
        v
 integration/phase1_adapter   Phase 1 ValidationReport (schema 1.0) -> IncomingCommand list in dispatch order
 integration/command_validator GameStateValidator: hand, elixir (projected through the phrase), position, confidence,
                               connection/staleness -> ActionRecommendation (mode recommendation_only, execute false)
 integration/runner            AssistSession: text or VoiceEngine results -> recommendations, JSONL log
```

Coordinates: `u` runs left to right across the arena, `v` from the enemy's back wall (0) to
yours (1). Named positions are computed from detected landmarks (bridges, river, towers), so
they follow the arena at any window size or aspect ratio. Calibration stores landmarks in
normalised form plus optional per-position overrides.

Separation from the simulator: the simulator is only a separate window. Runtime vision,
game and integration code never imports it; the simulator's `ground_truth()` is used only by
tests to check what vision reported.


# Phase 3: execution in the training simulator

```
VoiceEngine (Phase 1) ──EngineResult──> Runtime.on_voice_result        (speech thread, never blocks)
typed text ──CommandPipeline.interpret──> Runtime.handle_text
        │ commands_from_phase1(report)   (dispatch order: stop 110, pause/cancel 100, resume 90, correct 50, deploy 0)
        ├─ controls ──> ActionExecutor.stop / cancel / pause / resume   (immediately)
        └─ deploys ──> ActionExecutor.submit: plan = GameStateValidator.evaluate_all (projected elixir/hand)
                         queue of PlannedAction (unique ids)
ActionExecutor thread, per action:
  emergency flags → VisualConfirmer.wait_fresh (frame newer than last action)
  → GameStateValidator.evaluate on that snapshot → window still where the frame says
  → SimulatorAdapter.play(slot centre, target screen_x/y) — exact window, inside, uncovered, foreground,
    cursor really there — before each of the 2 clicks; flags checked between them
  → VisualConfirmer.confirm_play (CardTracker change in that slot, frame after the click)
  → ExecutionLogger (JSONL)
VisionService (Phase 2) keeps publishing GameState on its own thread; confirmation waits on a
store listener, so vision is never blocked.
```

Mode A (`run`, `assist`) builds no executor and no input backend. Mode B (`run --execute`)
is the only path that can send input, and only to the training simulator.

# Phase 4: desktop app (royalevoice/hud)

```
royalevoice hud ─> hud/app.py: QApplication + theme ─> AppController (no Qt) ─> MainWindow (Qt)

AppController owns exactly one of each (built from the existing modules, nothing re-implemented):
  GameStateStore ── shared by VisionService, Runtime, executor, validator and the window
  HudPipeline (VisionPipeline subclass; only adds "keep the last frame" for the preview)
  VisionService(ScreenCapture(MSSSource)) ── rv-vision / capture threads
  Runtime (Phase 3) ── Mode A recommend, or Mode B with the single ActionExecutor (rv-executor)
       set_execution(on/off) creates / tears down that one executor under a lock
  VoiceEngine (Phase 1), at most one session; created on rv-hud-voice-start (model loading),
       attached with Runtime.attach_voice (+ rv-voice-watchdog), removed with detach_voice
  Runtime echo callback ─> CommandHistory.feed + Metrics.on_record   (any thread, locked)
  GameStateStore listener ─> Metrics.on_state

MainWindow ── QTimer (preview_fps) on the GUI thread pulls: store.snapshot() (deep copy),
  pipeline.frame(), history.snapshot(), metrics.snapshot(), executor state, voice status.
  Buttons call controller methods, which call the existing executor stop/pause/resume/cancel.
  No worker thread touches a widget.
```

Command lifecycle shown in the HUD comes only from Runtime/executor log records:
`phrase` (received, interpreted, Phase 1 verdict) → `planned` / `rejected` (GameState checked,
validated) → `executing` (just before the first click) → `action` (result + vision
confirmation). Status `completed` is set only for `result == executed` and
`confirmation == confirmed`; an unconfirmed click is `failed`.

Additive changes to Phase 3 for this: `Runtime.set_execution`, `Runtime.detach_voice`,
transcript and timing fields in the `phrase` record, `validation_ms` in `submitted` /
`recommendation`, and an `executing` record in the executor. No safety check changed.

Startup: config → store, pipeline, vision service, runtime (execution falls back to
recommendations if no input backend) → optional simulator launch → vision → optional voice.
Shutdown: stop accepting commands → stop voice → let a typed command being checked finish →
executor.stop (abort + drop queue) → runtime.stop (executor and vision threads joined) →
close the simulator if the app launched it → verify no `rv-*` worker is alive.
