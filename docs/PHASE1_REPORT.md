# Phase 1 report — core voice and intent foundation

Status: implemented and unit-tested. Live-microphone use and speech-model latency still
need to be verified on the target Windows PC (see "Not yet verified").

## Files created
New project, nothing pre-existing was modified.

| path | purpose |
|---|---|
| royalevoice/models.py | shared dataclasses (Utterance, Transcript, Command, ParseResult, ValidationReport …) |
| royalevoice/config/cards.json | 47 cards: elixir, kind, deploy-anywhere flag, aliases, mis-hearings |
| royalevoice/config/positions.json | 11 named positions with synonyms + ambiguous phrases |
| royalevoice/config/catalog.py, settings.py | loaders, Settings (audio, recogniser, validation, cloud fallback) |
| royalevoice/intelligence/normalizer.py, vocabulary.py | text normalisation, command vocabulary |
| royalevoice/intelligence/aliases.py | configurable, persistent alias store |
| royalevoice/intelligence/matcher.py | exact / fuzzy / partial card + position matching |
| royalevoice/intelligence/parser.py | intent parser |
| royalevoice/intelligence/validator.py | command validation and priorities |
| royalevoice/intelligence/cloud_fallback.py | optional Gemini text fallback (off by default) |
| royalevoice/voice/devices.py, sources.py | mic discovery/selection, mic + file sources |
| royalevoice/voice/vad.py, preprocess.py, audio.py | VAD, noise handling, WAV/resampling |
| royalevoice/voice/recognizer.py | Faster-Whisper and Vosk backends, auto selection by benchmark |
| royalevoice/voice/engine.py, latency.py | threaded engine, latency records |
| royalevoice/app.py, cli.py, bench.py, __main__.py | wiring, CLI, benchmark |
| scripts/make_tts_samples.py | 13 synthetic test clips (espeak-ng) → samples/tts |
| scripts/record_samples.py | record your own clips for an honest benchmark |
| scripts/measure_pipeline_latency.py | timing of every stage except the speech model |
| tests/ (6 files) | 150 tests |
| README.md, CLAUDE.md, docs/*.md, pyproject.toml, requirements.txt, .gitignore | docs and packaging |

## Dependencies
numpy, sounddevice, rapidfuzz, faster-whisper (core); vosk (optional); pytest (dev);
google-genai (optional, only if the Gemini fallback is enabled). Python 3.11+.

## Tests
`python -m pytest -q` → **171 passed, 2 skipped** (after the audit fixes; was 148) on Python 3.11.x and 3.13 (Linux).
- tests/test_parser.py: 101 parsing cases (spec example, single, aliases, pronunciation
  variants, multiple commands, corrections, pause/resume/cancel, unknown/ambiguous/invalid,
  filler/noise, low confidence, speed).
- tests/test_aliases.py (12), test_validator.py (11), test_voice.py (18: VAD, noise handling,
  threaded engine on synthetic speech with a scripted recogniser), test_misc.py (11: settings,
  Gemini fallback with a fake client, CLI).
- tests/test_recognizer_integration.py: 2 real-model tests, **skipped** here because no model
  could be downloaded (see below). Set `ROYALEVOICE_WHISPER_MODEL=base.en` to run them.

## Measured latency (build sandbox: Linux x86-64, 4 vCPU, Python 3.13)
Measured with `scripts/measure_pipeline_latency.py samples/tts` on 13 synthetic-voice clips:

| stage | measured |
|---|---|
| capture side (high-pass + VAD) per 30 ms frame | 0.12 ms |
| preprocessing per utterance | 1.4 ms p50, 5.3 ms max |
| parse + validate | 0.08 ms p50, 0.33 ms max |
| engine hand-off (VAD end → validated commands), excluding ASR | 1.7 ms p50, 3.1 ms p95 |
| VAD found the 13 phrases | 13 / 13 |
| intent accuracy on reference text | 13 / 13 |
| end-of-speech wait (setting) | 350 ms |

**Speech recognition time: not measured.** The build sandbox blocks downloads from
Hugging Face and alphacephei.com, so neither Whisper nor Vosk models could be loaded.
Felt latency = 350 ms endpoint wait + ASR time + ~2 ms. Run
`python -m royalevoice bench samples\tts --realtime` on the target PC to get the real figure.

## Not yet verified
- Live microphone capture (no audio device in the sandbox; the code paths are exercised
  with file sources, and error handling for missing PortAudio was checked).
- Recognition accuracy and latency of the speech models.
- The Gemini fallback against the live API (unit tests use a fake client).

## Design decisions
- Faster-Whisper `base.en` int8 is the default, `tiny.en` the automatic fallback when base is
  over the 600 ms budget, Vosk with a restricted grammar for weak CPUs. The choice is made by
  timing on the actual machine (`backend: auto`).
- Recognition is biased toward card names with an initial prompt and hotwords; card names
  that still come out wrong are caught by pronunciation aliases and fuzzy matching, and fuzzy
  matches below 86 % certainty are never executable.
- Pause and cancel accept lower speech confidence than deploy, because stopping is the safe side.
- Plain "left"/"right" mean the bridges ("hog left"); change in positions.json if you disagree.
