# Phase 5 testing results

Status: **in progress.** Nothing has been tested against the original game yet: Stage A needs
the user's Windows PC.

| Stage | Status | Evidence |
|---|---|---|
| A: Connection (detect host, window, capture) | **Not tested on the real game.** Code implemented; Windows code paths not run | Waiting for `scripts/phase5_probe.py` output from the user's PC |
| B: Observation (real-game vision, calibration) | Not started: needs real screenshots | none |
| B2: Coordinate mapping on the real arena | Not started | none |
| C: Input to the original game | **Blocked by platform terms** (Supercell ToS section 1.1): not implemented by decision | `tests/test_original_target.py`: the executor refuses a "Clash Royale" window; the original target never creates an executor |
| D: Real microphone plus Whisper or Vosk | Not tested: no audio device or model download in the build environment | none |
| E: Full system (observation) | Not started | none |

## Tested successfully (Linux, fake window lists and synthetic pixels; plumbing only, not real-game evidence)

`tests/test_original_target.py` (17) and `tests/test_hud_ui.py::test_game_target_selector_original_is_read_only` (1):

- exact-title window selection, never the simulator, RoyaleVoice's own window or own process;
- not running, two or more windows, minimised and too small are reported with a reason;
- capture of the game's client area only, with no fallback to the whole monitor;
- frozen and black frame detection; covered-window and foreground issues;
- the uncalibrated original-game state recognises nothing, and commands are rejected with
  `not_in_gameplay`;
- the original target never builds an executor, even with execution on at launch, and
  `set_execution(True)` is refused;
- target switching rebuilds services, execution is never carried over, and no threads leak;
- the `royalevoice/targets/` package imports no input API.

Regression: **349 passed, 2 skipped** on Python 3.13 and 3.11 (`xvfb-run`). The 2 skips are the
real speech-model tests.

The app was launched with `--target original` and no game running: exit 0, header "not running",
and a reason shown in the preview (`docs/screenshots/phase5/hud_original_target_no_game.png`).

## Stage A Windows readiness audit (code inspection, 2026-12-04)

This section separates what was **read** from what was **run**. No Windows code was executed:
the build environment is Linux, and running the Windows Python build under Wine was refused
by the environment's permission policy. Nothing here shows that capture works on Windows.

Found by code inspection and fixed:

1. The Win32 ctypes calls had no `argtypes`/`restype`, so 64-bit window handles could be
   truncated and `WindowFromPoint` got the wrong argument layout. All calls are now declared.
2. An exception inside the `EnumWindows` callback would silently stop enumeration (ctypes
   returns 0). The callback now catches errors per window and records them.
3. Cloaked windows (other virtual desktops, suspended UWP apps) counted as visible. They are now
   marked `cloaked` and skipped by the game finder.
4. The probe used its own window selection, not the app's. It now uses `OriginalGameFinder`,
   so its result is what the app would pick.
5. The probe had no frozen, covered or off-screen checks, and its foreground check always saw
   the terminal. Added these checks and `--delay`.
6. Frames from an earlier run were mixed with new ones. They are now deleted at the start.
7. `top_window_at_win32` existed twice. It now lives only in `windows_enum.py`.

Run on Linux (fake window lists, synthetic X11 windows): `tests/test_phase5_probe.py` (4):
no game window (exit 1, `not_running`), minimised game not captured, client-area-only capture of
a black 320 x 480 window flagged `looks_black`, and the probe contains no input calls.

Not run anywhere: `_list_win32`, `_cloaked`, `child_windows_win32`, `top_window_at_win32`,
the DPI-awareness call and the registry scan. These need the user's PC.

## Stage A, first run on the user's PC (2026-12-04, Windows 11 build 26300, Google Play Games)

Executed by the user, results read from their screenshots:

- `scripts/phase5_probe.py --delay 5` ran without errors (`errors: []`) and listed 21 windows:
  the Win32 enumeration code path works on real Windows.
- The game window is titled **"Clash Royale - SilkenVariant11"**, process **crosvm.exe**. The
  exact-title finder therefore returned `not_running`. It was also minimised during the run
  (client -32000,-32000, 195x30), so no frame was captured.
- Fix: titles of the form "Clash Royale - <suffix>" are accepted only from a host whose profile
  allows it (Google Play Games, crosvm.exe). Browser tabs such as
  "Clash Royale AI Controller - Google Chrome" still never match. The executor still refuses
  any such window (tested).
- Not yet shown: capture of the game's pixels (needs a run with the window restored).

## Stage A, second run on the user's PC (2026-12-04, after the title fix)

From the user's screenshot of the probe output:

- `app_selection.status: ok`: "Connected to 'Clash Royale - SilkenVariant11' (Google Play Games for PC)".
- Capture: `looks_black: false`, `looks_uniform: false`, mean brightness 104.1, std 70.7, so the
  host does **not** block screen capture.
- Grab times 83.2, 38.9 and 31.5 ms; `frames_identical_over_1s: false` (the picture is live).
- `errors: []`.
- Still to confirm: `frame_000.png` shows the game itself and not a window covering it.

Stage A verdict: **window detection and client-area capture work on real Windows 11 with
Google Play Games**, pending a look at the saved frame.

## Stage A, saved frame checked (2026-12-04)

`frame_000.png` (user's screenshot of it) shows the real game: a Training battle against "Trainer
Earl" with the King's tutorial bubble "Play CARDS to defend your TOWERS!". **Stage A passes**:
the app finds the Google Play Games window and captures live game pixels on Windows 11.

Seen in the frame, to handle in Stage B (calibration), not now:

- The capture also contains Google Play Games' own title bar ("Clash Royale - SilkenVariant11"
  with minimise/maximise/close) and its left toolbar. Google Play Games draws these inside the
  window's client area, so "client area" is larger than the game picture. Stage B must find the
  game viewport inside the client area.
- The bottom strip shows the Windows taskbar: the game window extends behind the taskbar, so
  that part of the game was covered. The window should sit fully above the taskbar.

## Stage B, first frame set (2026-12-04, 40 frames, every 3 s; kept off the repo)

Probe: `ok`, window 470x738 at (146,198), client 466x734, nothing covering it at the start,
not off screen, grab 27-50 ms, `errors: []`.

What the 40 frames show (viewed as contact sheets):

- 0-2 victory screen, 3 and 23 loading screens, 4-11 chest opening, 12-14 and 18-22 menus
  and card upgrade, 17 blank.
- 15-16: another app's pop-up (an antivirus notice) on top of the game. The probe's covered
  check runs only at the start, so it did not flag this.
- Only **24-27** show a battle with the card hand and elixir bar. 28-39 are the King's tutorial
  overlay ("Spells like Fireball deal direct damage!") covering the lower half.
- The client area contains Google Play Games' title bar (about 36 px) and left toolbar (about
  66 px); the game picture is about 400 x 698 px inside it.

Verdict: enough to confirm the layout, **not enough to calibrate**: 4 usable battle frames at a
small window size. A second recording is needed: a battle past the tutorial, a taller window,
and frames taken only while the battle runs.

## Stage B, part 1: reading the real battle screen (2026-12-05)

New: `royalevoice/targets/original_vision.py` (read-only), used by the app for the original
target, and `scripts/phase5_card_templates.py` (the user teaches the app their cards on their
PC). Measured on the user's own pictures, which stay off the repository:

- **A**: the probe's 40 app captures (window client 466 x 734, Windows 11, Google Play Games).
- **B**: the user's 2.5-minute screen recording (604 x 1040, 74 frames at 1 per 2 s).

Layout: game picture inside the window = below the black title bar, right of the toolbar
(found automatically on A: x 80, y 45, 386 x 689). Card slots, elixir bar and arena were
measured on A and checked by overlaying them on A and B.

| Check | Result | How it was checked |
|---|---|---|
| Battle vs other screens | A: 4/4 battle frames found, 0 of 36 other screens (victory, chests, menus, tutorial overlay, loading) called battle. B: 41/41 battle, 0/33 false | compared with what each frame shows (viewed by me) |
| Elixir (whole number) | B: **41/41** equal to the number the game prints next to the bar; A: 4/4 | each bar viewed next to the reading |
| Cards, same capture (B) | colour cards 96/99 right, 3 Unknown, **0 wrong**; greyed (not affordable) 23/24 right, 1 Unknown, 0 wrong; empty slot 8/8 | 8 templates cut from B, labelled by me; optimistic, since templates and test frames come from the same video |
| Cards, other capture size (templates from B, read on A) | 11 of 13 cards right, 2 Unknown, **0 wrong**; 3/3 empty slots | the honest cross-check: different window size and capture method |
| Vision time | about 23 ms per frame (Linux container) | `latency_ms.vision_total` |
| Validator on A | e.g. "Giant left bridge" at elixir 6 with Giant in hand: `valid` (recommendation, execute=false); "Knight left bridge" at 2.1 elixir: `insufficient_elixir`; "Giant" not in hand: `card_unavailable` | `GameStateValidator` on real frames |

Unknown cards came from cards that were moving (just dealt, being dragged, refill animation) or
covered by the mouse pointer. Unknown is shown as such; the app never guesses a name.

Not done yet (at that point): the next-card preview, tower health, and anything on the user's PC with their own
templates (the card tool has only been run here, on the user's recording, with my labels).
Arena positions are a fixed layout measured on A (mapping confidence 0.6), not detected live.

Tests (synthetic pictures only, not real-game evidence): `tests/test_original_vision.py` (14).

### Card tool on the user's PC (2026-12-05, from the user's screenshot)

`scripts\phase5_card_templates.py` ran on the user's Windows PC on their screen recording
(`--viewport 31,15,545,973`): 148 pictures, 74 in battle, 212 clear hand cards, 13 groups. The
user named 8; `--list` reports "8 cards learned ... Archers, Arrows, Fireball, Giant, Knight,
Mini P.E.K.K.A, Minions, Musketeer". Live reading in the app with these templates is not tested
yet (the game could not reach Supercell's servers at the time).

## Stage B, part 2: next card and a replay check (2026-12-05)

- **Next-card preview** (bottom-left): read with the same user templates. On recording B, every
  colour preview was named right (30/30), 0 wrong; the greyed previews with a countdown on top
  stay Unknown. On A: 3 of 4 named right (Minions, Arrows, Arrows), 1 Unknown.
- **`scripts/phase5_replay.py`** runs the app's own reading (`observe_state`) and the command
  check on recorded pictures or a video, so the full chain can be checked without the game
  running. On recording B with the 8 templates and "knight left bridge": `valid` when Knight is
  in hand with 3+ elixir, `insufficient_elixir` at 0-2 elixir, and `low_recognition_confidence`
  while Knight isn't seen and a slot can't be read (it doesn't guess). Read-only; writes
  `phase5_replay/` with marked-up pictures and `replay.json`.

Still not done: tower health; the live app with the game running on the user's PC.

## Simulator voice play on the user's PC (2026-12-05, from the user's screenshot)

- The app opened with "Simulator: connected" and Execution on. Typed "Knight left bridge" was parsed as
  deploy Knight → left_bridge (confidence 1.00).
- It was **rejected** before any input: screen status "partial", no card slots, elixir unreadable.
  Vision ran at 10.1 FPS (capture 18 ms).
- Cause (from the code): the simulator's pygame window is not DPI aware. With Windows display
  scaling above 100%, `GetClientRect` returns its unscaled size while `ClientToScreen` returns
  real screen pixels. So the capture took only the top part of the stretched window. The arena
  was visible, but the hand and elixir bar were cut off.
- Fix: the client rectangle now comes from both corners through `ClientToScreen`, in screen
  capture, the Win32 input backend and the window list. A new unit test covers the 125% case.
  This has **not** been re-tested on Windows yet.

### Second try (2026-12-05)

- With the full window captured, the app crashed in `screen_detector._find_elixir`. The error was
  `cv2.error ... inRange` on an empty image. A line spanning the whole hand band, probably the
  taskbar edge under the simulator, was taken for the elixir bar at x=0.
- Fix:
  - Bar candidates that touch the band's sides are ignored, and an empty strip is skipped.
  - The vision pipeline turns any detector error into a "screen could not be read" state instead
    of stopping the app.
  - The simulator is placed with more room above the taskbar.
- The crash was reproduced in a new test, which fails before the fix and passes after it. This
  has **not** been re-tested on Windows yet.

### Third try (2026-12-05)

- The app reported "Simulator: no window" because the simulator didn't start from the app. The
  reason was hidden, so its output now goes to `simulator.log` and is shown in the app.
- Started by hand, the simulator worked. Display scaling made its default 540x960 window about
  1,200 px tall on a 1080p screen, though, so the hand and elixir bar were off screen. The
  simulator now shrinks and moves itself to fit the Windows work area. Not re-tested on Windows yet.

### Fourth try (2026-12-05): first fully validated command on Windows

- With the simulator in full view, the app read it correctly:
  - Cards: The Log, Knight, Fireball, Musketeer (confidence 0.98 to 1.00), next card Valkyrie.
  - Elixir: 10, with the bar and the digit agreeing.
  - Arena: 6 of 6 towers and 2 of 2 bridges, mapping confidence 1.00.
  - Vision ran at 10 FPS.
- "knight left bridge" passed validation and execution started. It then **failed** with
  `window_not_foreground`, because Windows refused to bring the simulator to the front.
- Fix:
  - `Win32Backend.activate` now waits briefly for the switch, then retries with
    AttachThreadInput and BringWindowToTop.
  - As a last resort it taps Alt, but only while this app's own window is in front, so no key
    ever goes to another program.
  - Not re-tested on Windows yet.

### Fifth try (2026-12-05): first voice-app play in the simulator on Windows ✅

- After the foreground fix, a typed "knight left bridge" **played the Knight** in the simulator
  on the user's PC. The app showed "last played: Knight", and the hand cycled to The Log,
  Valkyrie, Fireball and Musketeer, with Skeleton Army next.
- Sending the same command again was correctly rejected: "Knight is not in hand" (card unavailable).
- Microphone listening started ("Listening. Speak a command"). No spoken play has been checked yet.
- Next, "valkyrie left bridge" **failed** with `window_covered`. The command had been typed in the
  app, which made the app the active window, partly in front of the simulator. The covered-point
  check ran before the simulator was brought forward.
- Fix: the simulator is activated first. The covered-point check follows, with a short wait for
  the z-order to catch up, and still runs before every press. Not re-tested on Windows yet.
- After that fix, a typed "knight left bridge" selected the Knight (highlighted) but the placing
  click did not play it, ending in `confirmation_timeout`. The exact cause is not known. Changes:
  - The Alt-tap fallback is removed. It can put the window into menu mode, which swallows the next click.
  - Each press now waits 30 ms after the cursor moves and holds the button for 50 ms, like a person.
  - The simulator logs every click it receives, and what it did with it, to `simulator.log`.
  - Not re-tested on Windows yet.

### Sixth try (2026-12-05): typed commands play reliably in the simulator on Windows ✅

- With the person-like clicks, the user reports **four typed commands in a row completed**. The
  screenshot shows "fireball enemy right tower": validated, executed and confirmed ("completed").
  The hand cycled to The Log, Skeleton Army, Mini P.E.K.K.A and Hog Rider, with Knight next.
- Still to check on Windows: spoken commands from start to finish.
