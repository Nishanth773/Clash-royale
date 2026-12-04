# Phase 5: watching the original Clash Royale (setup)

RoyaleVoice AI can watch the **original Clash Royale** on your PC and check your spoken or typed
commands against the game window. It **never plays cards** in the original game: Supercell's
Terms of Service (section 1.1) forbid automation software and bots, and accounts that use them
can be banned permanently. In the original game you play the cards yourself. The app tells you
whether a command is valid (card in hand, enough elixir, position on the arena). Automatic
play remains available in the RoyaleVoice Training Simulator.

What the app does with the game: it lists desktop windows, finds the one titled exactly
"Clash Royale", and copies that window's pixels from the screen (the same as a screenshot).
It does not touch the game's process, memory, files or network traffic, and it sends no
keyboard or mouse input to it.

## 1. Find out how the game runs on your PC (Stage A, read-only)

1. `git pull` and `pip install -r requirements.txt`.
2. Start Clash Royale the way you normally do and wait for the home screen.
3. `python scripts\phase5_probe.py`
4. Send `phase5_probe\probe.json` and `phase5_probe\frame_000.png`.

The probe lists windows (title, process, size, minimised or foreground), checks a few install
folders and the installed-programs list for Google Play Games and common emulators, and saves a
screenshot of the game window. If the screenshot is black, the game host blocks screen capture.
The probe says so (`looks_black`).

## 2. Watch the game in the app

```powershell
python -m royalevoice hud --target original
```

Or pick **Game → Original Clash Royale** in the header. Keep the game window visible and
not covered: put RoyaleVoice beside it or on a second monitor. The header shows:

| Badge | Meaning |
|---|---|
| not running | no window titled "Clash Royale" |
| minimised | restore the game window |
| 2+ windows | more than one "Clash Royale" window; close the extras |
| too small | make the game window bigger (at least 300 × 300) |
| connected | capturing the game |
| stale | the picture stopped changing for 3 s (frozen or paused) |
| no gameplay | the captured window is black (capture blocked by the host) |

Until Stage B calibrates vision on real screenshots, the app shows the live game but recognises
nothing: cards, elixir and arena stay **N/A**, and every command is answered with
`not_in_gameplay`. That is deliberate. The simulator's templates and colours are never
applied to the real game, so nothing is guessed.

## 3. Screenshots for Stage B (calibration)

`python scripts\phase5_probe.py --save 40 --every 3` during a **Training Camp** battle (against
the AI, not other players) saves 40 frames. Card artwork in these frames belongs to Supercell.
The card templates made from them stay on your PC (`%APPDATA%\RoyaleVoice\original_templates`)
and are never committed to the public repository.
