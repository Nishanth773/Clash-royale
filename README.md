# RoyaleVoice AI

Offline voice command engine for a Clash Royale assistant.

- **Phase 1**: microphone capture, voice activity detection, offline speech recognition,
  intent parsing, aliases and validation.
- **Phase 2**: a project-owned **training simulator** plus computer vision that reads the
  simulator's rendered screen (cards, elixir, arena) into a `GameState`, and checks Phase 1
  commands against it. Recommendations only.
- **Phase 3**: optional **execution in the training simulator**. A spoken command is
  validated on a fresh GameState, the card is played with the mouse in the window titled
  exactly "RoyaleVoice Training Simulator", and vision confirms it. **Off by default**
  (`run --execute`). Never connects to, or sends input to, the original game.
- **Phase 4**: the **desktop app** (`python -m royalevoice hud`). One window that runs the
  Phase 1 voice engine, the Phase 2 vision and the Phase 3 executor together and shows the
  live simulator, detected cards, elixir, arena, each command's progress, history and
  measured performance. STOP / Pause / Resume / Cancel buttons. Execution still off by default.

> **The training simulator is not Clash Royale.** It is an original, Clash Royale-inspired
> practice arena written for this project (`royalevoice/simulator/`). All of its graphics,
> including the card art, are drawn from code. No Clash Royale assets are used, copied or
> distributed, and nothing in this project connects to or has been tested against the original game.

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
   python -m pytest -q            # about 320 pass; real-model and live-display tests skip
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

## Phase 2: training simulator and vision

Everything below runs offline. `pip install -r requirements.txt` already installs
pygame, opencv-python, mss and psutil.

**1. Start the simulator** (its own window, resizable):
```powershell
python -m royalevoice simulator                 # 540x960, seed 7, starts running
python -m royalevoice simulator --width 1080 --height 1920 --seed 3 --stopped
```
Keys: `1`-`4` select a card, `Shift+1`-`4` (or select then click the arena) play it,
`Space` start/stop, `R` reset, `S` save a screenshot plus a ground-truth JSON to
`logs/screenshots/`, `Esc` quit. You play the cards yourself; Phase 2 never does.

**2. Watch what the vision sees** (development-only debug window, second terminal):
```powershell
python -m royalevoice vision debug                       # live: boxes, names, confidences, elixir, positions, latency
python -m royalevoice vision debug --snapshot dbg.png    # one annotated frame, no window
python -m royalevoice vision debug --images tests\data\sim_screens --loop   # replay saved screenshots
```
The capture finds the window titled "RoyaleVoice Training Simulator". If it can't, it grabs
the whole monitor and the detector finds the arena in it; `--region x,y,w,h` pins a region.

**3. Calibrate** (optional; positions also work without it):
```powershell
python -m royalevoice vision calibrate     # saves calibration.json next to settings.json
```

**4. Voice or typed commands checked against what's on screen:**
```powershell
python -m royalevoice assist --once "Fireball the left bridge"
python -m royalevoice assist --voice       # microphone -> Phase 1 -> GameState check
```
Each command comes back as `valid`, `card_unavailable`, `insufficient_elixir` (with a wait
estimate), `unknown_position`, `invalid_placement`, `low_recognition_confidence`,
`simulator_disconnected`, `stale_state` or `not_in_gameplay`, with the card's slot and the
target screen pixel. Every recommendation has `"execute": false`. Log: `logs/recommendations.jsonl`.

**5. Performance:** `python -m royalevoice vision bench --seconds 20 --output perf.json`.

**Card reference images** live in `royalevoice/assets/cards/templates/` (one PNG per card plus
`index.json`). Regenerate them all with `python -m royalevoice vision templates --from-renderer`,
or add one from a screenshot:
`python -m royalevoice vision templates --from-screenshot shot.png --slot 2 --card "Fireball"`.

**Tests:** `python -m pytest -q`. The two live tests in `tests/test_live_simulator.py` open the
real simulator and capture the screen; they run on a desktop and skip on a headless machine
(on Linux use `xvfb-run -a python -m pytest -q`).

Details: [docs/PHASE2_REPORT.md](docs/PHASE2_REPORT.md), [docs/PHASE3_INTEGRATION_GUIDE.md](docs/PHASE3_INTEGRATION_GUIDE.md).

## Phase 3: voice-controlled execution in the training simulator

Open the simulator first (`python -m royalevoice simulator`), then in a second terminal:

```powershell
python -m royalevoice window-check                    # finds the simulator window; sends no input
python -m royalevoice run                             # Mode A: typed commands -> recommendations, no clicks
python -m royalevoice run --execute                   # Mode B: typed commands are PLAYED in the simulator
python -m royalevoice run --execute --voice           # Mode B with the microphone (typing still works)
python -m royalevoice run --execute --once "Knight left bridge and Fireball right bridge"
```

What happens for each card: Phase 1 parses the phrase, then for every deploy, in Phase 1's
dispatch order, the latest GameState (captured after the previous play) is validated again
(connected, gameplay, under 1 s old, card in hand and recognised, elixir, position). The
simulator window is re-checked (exact title, point inside it, nothing covering it, active
window). Then the card slot is clicked, then the target. Vision must see the slot change
within `confirm_timeout_s` (default 2.5 s), otherwise the result is `confirmation_timeout`
and nothing is retried.

Say or type **stop** (halt now, drop the queue), **cancel** / **cancel the fireball**,
**pause**, **resume**. Ctrl+C also stops. If the microphone or voice engine fails, execution
stops and stays stopped until you say or type *resume*.

Your mouse pointer really moves while a card is played. Keep the simulator window visible,
and don't move it while you speak. Every action is logged to `logs/execution.jsonl`.
Settings: `execution.json` next to `settings.json`, see `royalevoice/execution/config.py`. It can
raise thresholds but never lower Phase 2's.

On Windows, if Windows refuses to bring the simulator forward, the action is refused with
`window_not_foreground`. Click the simulator once and try again. Display scaling (DPI) is
handled; a mismatch is refused with `cursor_mismatch`. See [docs/PHASE3_REPORT.md](docs/PHASE3_REPORT.md).

## Phase 4: the desktop app

```powershell
pip install -r requirements.txt       # adds PySide6 (Qt) for the window
python -m royalevoice hud             # or: royalevoice-hud after `pip install -e .`
python -m royalevoice hud --open-simulator --execute
```

`--open-simulator` also starts the training simulator; `--execute` starts with execution on
(otherwise use the **Execution** switch at the top right, which asks before turning it on).
Put the app and the simulator side by side so they don't overlap: vision reads the simulator
window's pixels from the screen. The dashboard needs about 1440 x 860 pixels; on a smaller
screen it scrolls.

What you see (everything comes from the running modules; anything not measured or not
detected yet shows **N/A**):

- **Header**: app status, simulator connection (connected / stale / no window / disconnected),
  microphone status, the Execution switch, Settings.
- **Live simulator**: the captured frames, with the detected arena, river, bridges, towers,
  card slots and named positions drawn on top (Overlay box). Frame number and age underneath.
- **Detected cards**: the four slots as vision reads them, each cropped from the live frame,
  with confidence, elixir cost and whether it is affordable. A slot vision can't read says
  **Unknown**. Next card and last played card.
- **Elixir** (value, confidence, bar and digit readings) and **Arena and positions**.
- **Voice control**: Start / Stop listening (one microphone session at a time), last phrase
  heard, how it was parsed, and a text box that takes typed commands down the same path.
- **Command execution**: the latest phrase moving through Received, Interpreted, GameState
  checked, Validated, Execution started, then Completed / Rejected / Failed / Cancelled.
  **Completed only appears after vision has seen the card leave the hand.** Below it: STOP,
  Pause, Resume, Cancel pending.
- **Command history**: time, what was said, action and card, position, validation result,
  outcome.
- **Performance**: vision FPS, capture time, vision processing time, lowest card confidence,
  speech recognition time, speech end to command, command validation time, command to card
  placed, card placed to confirmed. Only values actually measured in this session.

**Voice controls** work as in Phase 3: say *stop*, *pause*, *resume*, *cancel* or
*cancel the fireball*. The buttons do the same. STOP aborts the card being played (the
selection is undone), drops everything queued and holds until Resume.

**Settings** page: microphone, recogniser (auto / Whisper / Vosk), Whisper model, Vosk model
folder, pause that ends a phrase, minimum speech confidence (saved to `settings.json`, used
the next time you press Start listening); execution thresholds (saved to `execution.json`;
they can only be made stricter than Phase 2's, never looser); vision configuration (read
only); simulator window check; startup options (start vision, open the simulator, start
listening, turn execution on) and capture / refresh rates (saved to `hud.json`).

Closing the window stops taking commands, stops the microphone, cancels anything pending,
stops the executor and vision, closes the simulator if the app opened it, and waits for every
worker thread.

Limits: the app has been run on Linux (X11) with the real simulator window, real screen
capture and real mouse input. It has **not** been run on Windows yet, and never with a real
microphone or Whisper model (none in the build environment). See
[docs/PHASE4_REPORT.md](docs/PHASE4_REPORT.md).

To check it on your PC: `python scripts/hud_live_audit.py --out audit.json` (simulator and app
side by side; tests STOP / PAUSE / RESUME / CANCEL, stale state, CPU and memory with real
input), then add `--real-voice --skip-safety` and speak when asked to test your microphone.

## Phase 5: watching the original Clash Royale (read-only, in progress)

`python -m royalevoice hud --target original` (or **Game → Original Clash Royale** in the header)
watches the window titled "Clash Royale" and checks your commands against it. It never sends
input to the original game: Supercell's Terms of Service forbid automation software and bots.
You play the cards; the app recommends. During a battle it reads elixir, arena positions and,
after you teach it your cards with `scripts/phase5_card_templates.py`, your hand. Setup, the
read-only probe and card learning: [docs/phase5_original_game_setup.md](docs/phase5_original_game_setup.md).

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
- docs/PHASE2_REPORT.md — Phase 2 completion report, acceptance criteria, test and performance results
- docs/PHASE3_INTEGRATION_GUIDE.md — what Phase 3 builds on and the rules it must keep
- docs/phase3_implementation_plan.md — Phase 3 plan written before coding
- docs/PHASE3_REPORT.md — Phase 3 architecture, test results, Windows notes, limitations
- docs/phase4_implementation_plan.md — Phase 4 plan written before coding
- docs/PHASE4_REPORT.md — Phase 4 desktop app: architecture, tests, performance, limitations
- docs/screenshots/ — screenshots of the desktop app
- docs/perf/*.json — raw Phase 2 performance runs
- docs/MASTER_SPEC.md — the project brief
- CLAUDE.md — rules for future development phases
