# Phase 1 audit

Audited 2026-12-04 against commit 0f47dc7. Fixes from this audit are in the following commit.
Test run after fixes: `python -m pytest -q` → **171 passed, 2 skipped** on Python 3.11 and 3.13.
The 2 skipped tests need a downloaded speech model (see #1 and #12).

| # | Requirement | Result |
|---|---|---|
| 1 | Offline microphone capture and speech recognition | **PARTIAL** |
| 2 | Voice activity detection and audio preprocessing | **PASS** |
| 3 | Clash Royale card vocabulary recognition | **PASS** (text side) |
| 4 | Natural-language command interpretation | **PASS** |
| 5 | Multiple sequential commands in one sentence | **PASS** |
| 6 | Card aliases and position synonyms | **PASS** |
| 7 | Correction and ambiguity handling | **PASS** |
| 8 | Pause, Resume, Cancel and Stop | **PASS** (Stop fixed in this audit) |
| 9 | Command validation and confidence thresholds | **PASS** |
| 10 | Standardized structured JSON output | **PASS** (schema added in this audit) |
| 11 | At least 40 command parsing tests | **PASS** (101) |
| 12 | Actual recognition and parsing latency | **PARTIAL** |

## Evidence

**1. Offline capture + recognition: PARTIAL.**
Implemented: `voice/devices.py` (`list_input_devices`, `select_input_device`),
`voice/sources.py` (`MicrophoneSource` on a PortAudio callback thread, bounded queue,
resampling), `voice/recognizer.py` (`FasterWhisperRecognizer`, `VoskRecognizer`,
`create_recognizer` auto-selection by benchmark), `voice/engine.py` (`VoiceEngine`, 2 threads).
Timestamps and confidence: `Transcript.start_time/end_time/words/confidence`.
Tested: engine threading, error isolation and responsiveness in `tests/test_voice.py`
(with a scripted recogniser); missing-model and missing-PortAudio errors.
Missing: the real models and a real microphone were never run, because the build sandbox
blocks model downloads and has no audio device. `tests/test_recognizer_integration.py`
(2 tests) is ready and skips until `ROYALEVOICE_WHISPER_MODEL` is set. Needs one run on the PC.

**2. VAD + preprocessing: PASS.** `voice/vad.py` `EnergyVAD` (300 ms calibration, adaptive
floor, pre-roll, hang-over, min/max length); `voice/preprocess.py` (`HighPassFilter`,
`spectral_gate`, `normalize_gain`, `prepare_utterance`). 10 tests in `tests/test_voice.py`;
VAD found 13/13 phrases in the synthetic-speech clips.

**3. Card vocabulary: PASS for text, see #1 for audio.** 47 cards in `config/cards.json` incl.
all 11 named in the spec, with aliases and mis-hearings; Whisper is biased with
`build_prompt` + hotwords, Vosk with a restricted grammar (`app.vosk_phrases`).
Tests: `test_every_card_name_parses_to_itself`, `test_prompt_contains_terminology`,
10 pronunciation cases in `test_parser.py`.

**4. Natural language: PASS.** `intelligence/normalizer.py`, `matcher.py`, `parser.py`
(`IntentParser.parse`): verbs optional, fillers ignored, "right now" not a position, position
before or after the card. 18 single-command cases + 6 filler/noise cases.

**5. Multiple commands: PASS.** `IntentParser._split` (then / and then / after that / next /
and / punctuation) and `_inherit_positions` ("knight and musketeer in the middle").
7 multi-command cases incl. the spec example, `test_spec_example_exact_output`.

**6. Aliases + position synonyms: PASS.** `intelligence/aliases.py` `AliasStore`
(add / edit / remove / persist, conflict checks), `config/positions.json` (11 positions,
~80 synonyms, ambiguous phrases), CLI `alias` command. 12 tests in `test_aliases.py`,
8 alias cases + CLI test.

**7. Corrections + ambiguity: PASS.** `IntentParser._apply_correction` (no / actually / I mean /
make that / instead; cross-phrase `correct` action), ambiguous cards ("goblin", "spirit") and
positions ("the bridge"), fuzzy ties. 6 correction cases, 13 refusal cases.

**8. Pause / Resume / Cancel / Stop: PASS (fixed).**
Before: "stop" was just a synonym of pause, so there was no distinct Stop command.
Fix: new `Action.STOP` (pause AND clear everything queued, priority 110, the highest);
"stop the hog" still cancels only the hog. Files: `models.py`, `vocabulary.py` (`STOP_PHRASES`),
`parser.py` (`_control`), `validator.py` (`PRIORITY`, in-phrase stop), `engine.py`
(`_apply_controls`). Tests: 21 control cases, `test_stop_halts_and_drops_commands_in_same_phrase`,
`test_stop_with_low_confidence_still_executes`, `test_engine_stop_pauses`.

**9. Validation + thresholds: PASS.** `intelligence/validator.py` `CommandValidator`: card and
position validity, troops not on enemy side, missing info, ambiguity, in-phrase cancels,
priority ordering, thresholds from `ValidationSettings` (speech 0.55, card/position match 0.86,
stop/pause/cancel 0.40). 11 tests in `test_validator.py` + low-confidence parser tests.
Only `executable` verdicts may ever be acted on.

**10. Structured JSON: PASS (fixed).**
Before: output was consistent (`Command.to_dict`, `ValidationReport.to_dict`) but had no
written, versioned contract.
Fix: `docs/command_schema.json` (JSON Schema 2020-12), `schema_version: "1.0"` in every report,
`tests/test_output_schema.py` (18 tests) validates real parser output against it, including the
rule that an executable deploy always has a card and a position.

**11. 40+ parsing tests: PASS.** `tests/test_parser.py`: 101 tests.

**12. Latency: PARTIAL.** Measured (`scripts/measure_pipeline_latency.py`, sandbox Linux 4 vCPU):
VAD 0.12 ms per 30 ms frame, preprocessing 1.3 ms p50, parse + validate 0.05 ms p50,
VAD-end → validated commands 2.1 ms p50 / 4.0 ms p95 without the speech model, plus the
350 ms end-of-speech wait. Recording per utterance is built in (`voice/latency.py`,
`listen --latency-log`, `bench`). Missing: speech-model time, for the same reason as #1.
Run `python -m royalevoice bench samples\tts --realtime` on the PC to close this.

## Ready for Phase 2?
Yes, for the command output. Phase 2 should consume `ValidationReport.to_dict()` (or the
dataclasses directly), act only on `verdict == "executable"`, dispatch with
`CommandValidator.ordered`, and treat `correct` as "amend the last queued command, then
re-check with `CommandValidator.check_placement`". Card and position names are stable
identifiers from `config/cards.json` and `config/positions.json`.

Open before relying on voice in a match: #1 and #12 need one run on the Windows PC.
