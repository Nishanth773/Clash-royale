# RoyaleVoice AI

Offline voice command engine for a Clash Royale assistant. **Phase 1**: microphone capture,
voice activity detection, offline speech recognition, intent parsing, aliases and validation.
Vision, game state, queue, simulator execution and HUD come in later phases.

Everything runs on your PC. After the one-time model download, no audio or text leaves it
(the optional Gemini text fallback is off unless you turn it on).

```
> python -m royalevoice parse "Drop Valkyrie in the middle, then Fireball the right bridge"
{"commands": [{"action": "deploy", "card": "Valkyrie", "position": "center"},
              {"action": "deploy", "card": "Fireball", "position": "right_bridge"}]}
```

## Install (Windows 10/11)

1. Install **Python 3.11** (python.org, tick "Add to PATH").
2. In PowerShell, in this folder:
   ```powershell
   py -3.11 -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   python -m pytest -q            # 171 pass, 2 skipped (real-model tests, see below)
   ```
3. Download the speech model once (about 75 MB for `tiny.en`, 145 MB for `base.en`; needs internet this one time):
   ```powershell
   python -m royalevoice bench samples\tts --model base.en
   python -m royalevoice bench samples\tts --model tiny.en
   ```
   Pick the one whose `asr_ms.p50` is lowest while `intent_accuracy` stays high.
   `backend: auto` (the default) does this choice for you at start-up.

Optional, weak CPU: Vosk with a restricted grammar.
Download `vosk-model-small-en-us-0.15` from https://alphacephei.com/vosk/models, unzip, then
`python -m royalevoice listen --backend vosk --vosk-model C:\path\to\vosk-model-small-en-us-0.15`.

## Use

```powershell
python -m royalevoice devices                         # list microphones (* = default)
python -m royalevoice listen                          # default mic, auto model choice
python -m royalevoice listen --device "Headset" --model base.en --latency-log latency.csv
python -m royalevoice transcribe clip.wav --verbose   # one WAV file
python -m royalevoice parse "skarmy left bridge"      # typed text, no audio
python -m royalevoice alias add "piggy" "Hog Rider"   # aliases: add | edit | remove | list [--all]
```

Stay quiet for the first 0.3 s after `listen` starts: the VAD measures your room's
background noise then.

Settings live in `%APPDATA%\RoyaleVoice\settings.json` (aliases in `aliases.json` next to it).
The most useful knob is `audio.vad_hangover_ms` (default 350): how long a pause ends a phrase.
Lower is faster but may cut slow speakers. See `royalevoice/config/settings.py` for all keys.

## What it understands

- Cards: 47 cards incl. Valkyrie, Hog Rider, Fireball, Skeleton Army, Musketeer, Mini P.E.K.K.A,
  The Log, Knight, Wizard, Arrows, Goblin Barrel, with aliases (skarmy, hog, mini p, log, valk,
  e wiz …) and common mis-hearings (hog writer, mini pecker, musket ear, valkerie …).
  Edit `royalevoice/config/cards.json` to add cards.
- Positions: center, left/right bridge (also "left lane", plain "left"), back center/left/right,
  my left/right tower, enemy left/right tower, enemy king tower. Edit `positions.json`.
- Several commands: "hog left **then** log right", "knight **and** musketeer in the middle".
- Corrections: "Valkyrie left bridge, **no**, right bridge", "wizard, **actually** musketeer, middle",
  "make that valkyrie", "... instead". A correction spoken on its own ("no, right bridge")
  becomes a `correct` command for the queue.
- Controls: pause / hold on / wait; **stop** / stop everything / emergency stop (pauses AND clears the queue);
  resume / continue; cancel / never mind / undo / cancel the hog / stop the hog.

Every command gets a verdict. Only `executable` ones are ever acted on:
ambiguous ("hog at the bridge"), unknown ("drop banana"), impossible ("musketeer on their king
tower") or low-confidence speech is refused or flagged for clarification.

## Manual test checklist (on your PC)

1. `python -m royalevoice devices` lists your mic.
2. `python -m royalevoice listen`, then say each line and check the output:
   - "Drop Valkyrie in the middle, then Fireball the right bridge" → two OK lines.
   - "Skarmy left bridge" → Skeleton Army, left_bridge.
   - "Mini P.E.K.K.A right bridge" → Mini P.E.K.K.A.
   - "Hog at the bridge" → NEEDS_CLARIFICATION (which bridge?).
   - "Drop banana in the middle" → REJECTED.
   - "Pause" → state shows PAUSED; "Resume" → live.
   - "Hog left bridge, cancel that" → nothing executable.
   - Say something with the TV/music on; check nothing executable appears from background talk.
3. Look at `speech-end->command` in each line: that is the delay you feel.
4. `python -m royalevoice bench samples\tts --realtime --output bench.json` and keep the JSON.
5. Record your own voice: `python scripts\record_samples.py samples\my_voice`, then
   `python -m royalevoice bench samples\my_voice`. This is the honest accuracy number.

## Optional Gemini fallback (off by default)

Only for phrases the offline parser can't read at all, text only, never real-time critical,
and its output goes through the same validator. `pip install google-genai`, set
`GEMINI_API_KEY`, and set `"cloud_fallback": {"enabled": true}` in settings.json.
The model name is configurable (`cloud_fallback.model`); check Google's current model list.
This path has unit tests with a fake client only; it has not been run against the live API.

## Docs
- docs/ARCHITECTURE.md — modules and data flow
- docs/PHASE1_REPORT.md — files, dependencies, test results, measured latency
- docs/PHASE1_AUDIT.md — requirement-by-requirement audit
- docs/command_schema.json — JSON Schema of the command output (the Phase 2 contract)
- docs/MASTER_SPEC.md — the project brief
- CLAUDE.md — rules for future development phases
