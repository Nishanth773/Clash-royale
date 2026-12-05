# Phase 5: watching the original Clash Royale (setup)

RoyaleVoice AI can watch the **original Clash Royale** on your PC and check your spoken or typed
commands against the game window. It **never plays cards** in the original game: Supercell's
Terms of Service (section 1.1) forbid automation software and bots, and accounts that use them
can be banned permanently. In the original game you play the cards yourself. The app tells you
whether a command is valid (card in hand, enough elixir, position on the arena). Automatic
play remains available in the RoyaleVoice Training Simulator.

What the app does with the game: it lists desktop windows, finds the one titled exactly
"Clash Royale" (or "Clash Royale - <profile name>" when the window belongs to Google Play Games'
`crosvm.exe`, as seen on a real Windows 11 PC), and copies that window's pixels from the screen (the same as a screenshot).
It does not touch the game's process, memory, files or network traffic, and it sends no
keyboard or mouse input to it.

## 1. Find out how the game runs on your PC (Stage A, read-only)

Run these in PowerShell **from the repository folder** (the probe writes `phase5_probe\` there):

1. `git pull` and `pip install -r requirements.txt`.
2. Start Clash Royale the way you normally do and wait for the home screen. Do not minimise it.
3. `python scripts\phase5_probe.py --delay 5`, then click the game window within 5 seconds, so
   that the foreground check sees the game rather than PowerShell.
4. Send `phase5_probe\probe.json`, `phase5_probe\frame_000.png` and the console output.

Exit code 0 means the app's own finder picked one game window and captured it. Exit code 1 means
it did not (`app_selection.status` says why: `not_running`, `ambiguous`, `minimised` or
`too_small`). The probe never sends input to any window.

If the host's window is not titled exactly "Clash Royale" (for example an emulator's own title),
the finder reports `not_running`. `hint_matches` in `probe.json` then lists likely host windows
with their `handle`. Run `python scripts\phase5_probe.py --delay 5 --window <handle>` to capture
that window anyway, and send both runs.

`probe.json` holds: every visible window (title, process, pid, class, window and client
rectangles, minimised, foreground, cloaked), the app's selection, the host's child windows, which
points of the game are covered by other windows, whether it is partly off screen, install
folders found, and for the capture: size, brightness, `looks_black`, `looks_uniform`, grab
times, and `frames_identical_over_1s` (frozen check). Earlier `frame_*.png` files are deleted
at the start of each run. `probe.json` contains the titles of **all** your open windows, which
can include e-mail subjects or names: check it before sharing it anywhere public (the
repository's `.gitignore` already excludes `phase5_probe/`).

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
| no gameplay | no battle on screen (menu, chest, loading, an overlay), or the window is black |

During a battle the app reads, from the picture only: the elixir (from the pink bar), the four
hand cards (only after you teach it your cards, step 3; until then they show **Unknown**) and the
arena positions (left bridge, right tower, ...). Commands are checked against that and answered
as recommendations; you tap the cards yourself. The simulator's templates and colours are never
applied to the real game.

## 3. Teach the app your cards (Stage B)

1. Make the game window tall (fully above the taskbar), start a **Training Camp** battle and
   wait until your 4 cards and the elixir bar are visible.
2. `python scripts\phase5_probe.py --delay 5 --save 60 --every 2`, click the game, keep playing
   until it prints `full report`.
3. `python scripts\phase5_card_templates.py`
   It finds the battle screenshots, cuts out your hand cards, groups identical ones, and asks
   for each card's name once (a picture window opens; the file is also in
   `%APPDATA%\RoyaleVoice\original_templates\_review`). Type the name, e.g. `Knight` or
   `mini pekka`, or press Enter to skip. A second picture of a card you already named is skipped.
4. `python scripts\phase5_card_templates.py --list` shows what it knows. Restart the app.

Repeat steps 1–3 with other decks to add more cards. Card artwork belongs to Supercell: the
pictures stay on your PC (`%APPDATA%\RoyaleVoice\original_templates`) and are never committed
to the public repository. A screen recording (.mp4) also works:
`python scripts\phase5_card_templates.py recording.mp4 --viewport x,y,w,h` (x,y,w,h = where the
game picture is inside the video).

## 4. Check the reading without the game (replay)

`python scripts\phase5_replay.py --command "knight left bridge"` runs the app's reading on the
screenshots in `phase5_probe\` (or on a recording: add the file name and `--viewport x,y,w,h`)
and prints, per picture: battle or not, elixir, your 4 cards, the next card, and whether the
command could be played. Marked-up pictures go to `phase5_replay\`.
