# Architecture (Phase 1)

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
