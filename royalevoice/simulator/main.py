"""Run the training simulator window.

    python -m royalevoice simulator [--width 540 --height 960] [--deck "Knight,Valkyrie,..."]

Controls (a person plays; nothing here is automated):
  1-4      select a card (toggle)   click card   select it   right-click   clear selection
  click arena   play the selected card there
  Shift+1..4  play that card immediately in the middle of your side
  SPACE    start / stop         R             reset
  S        save screenshot + ground-truth JSON (for offline vision tests)
  ESC      quit
Window is resizable; the arena is letterboxed to keep its proportions.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from typing import Optional

from . import config as C
from .config import SimulatorConfig
from .game import SimulatorGame


def save_screenshot(surface, game: SimulatorGame, folder: str) -> Path:
    import pygame

    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
    png = out / f"sim_{stamp}_{surface.get_width()}x{surface.get_height()}.png"
    pygame.image.save(surface, str(png))
    png.with_suffix(".json").write_text(json.dumps(game.ground_truth(), indent=2))
    return png


def handle_click(game: SimulatorGame, renderer, window_size, pos, button: int) -> None:
    """Mouse controls. Left click on a card selects it (always selects; keys 1-4 toggle),
    left click in the arena plays the selected card there, right click clears the selection."""
    if button == 3:
        game.selected = None
        return
    if button != 1:
        return
    lx, ly = renderer.to_logical(window_size, *pos)
    ax, ay, aw, ah = C.ARENA
    for i, (sx, sy, sw, sh) in enumerate(C.CARD_SLOTS):
        if sx <= lx <= sx + sw and sy <= ly <= sy + sh:
            game.selected = i
            _log(f"click {pos} -> select slot {i + 1} ({game.deck.hand[i].name})")
            return
    if game.selected is not None and ax <= lx <= ax + aw and ay <= ly <= ay + ah:
        card = game.play(game.selected, lx, ly)
        _log(f"click {pos} -> play at ({lx:.0f}, {ly:.0f}): {game.message if card is None else 'played ' + card.name}")
    else:
        _log(f"click {pos} -> logical ({lx:.0f}, {ly:.0f}): nothing "
             f"({'no card selected' if game.selected is None else 'outside the arena'})")


def _log(msg: str) -> None:
    """One line per click on stdout (the app saves it to simulator.log): shows exactly what
    the simulator received when a play didn't happen."""
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def _keep_on_top() -> None:
    """Windows: keep the simulator's own window above other windows, so the app's screen
    capture always sees it (a covered simulator can't be read). Window placement only."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        from ctypes import wintypes

        import pygame

        hwnd = pygame.display.get_wm_info().get("window")
        if not hwnd:
            return
        u = ctypes.WinDLL("user32")
        u.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, wintypes.UINT]
        u.SetWindowPos.restype = wintypes.BOOL
        HWND_TOPMOST, SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = -1, 0x0001, 0x0002, 0x0010
        u.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
    except Exception:
        pass


def _work_area() -> Optional[tuple[int, int, int, int]]:
    """Windows: the desktop area without the taskbar, in this process's own (unscaled)
    pixels, i.e. the same units as the window size we ask for. None elsewhere."""
    if not sys.platform.startswith("win"):
        return None
    try:
        import ctypes
        from ctypes import wintypes

        rc = wintypes.RECT()
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rc), 0):  # SPI_GETWORKAREA
            return rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top
    except Exception:
        pass
    return None


def fit_to_area(width: int, height: int, pos: Optional[tuple[int, int]],
                area: Optional[tuple[int, int, int, int]], title: int = 40) -> tuple[int, int, Optional[tuple[int, int]]]:
    """Shrink the window (keeping its shape) and move it so all of it, title bar included,
    is on screen. With display scaling a 960-high window is taller than a 1080p screen, and
    the app can't read a hand or elixir bar that is off screen."""
    if area is None:
        return width, height, pos
    ax, ay, aw, ah = area
    k = min(1.0, (ah - title - 8) / height, (aw - 16) / width)
    w, h = max(225, int(width * k)), max(400, int(height * k))
    if pos is None:
        pos = (ax + aw - w - 8, ay + title)  # right side of the screen
    x = min(max(pos[0], ax), ax + aw - w)
    y = min(max(pos[1], ay + title), ay + ah - h)
    return w, h, (x, y)


def run(config: Optional[SimulatorConfig] = None, max_seconds: Optional[float] = None,
        pos: Optional[tuple[int, int]] = None, on_top: bool = False) -> int:
    import pygame

    from .render import Renderer

    config = config or SimulatorConfig()
    game = SimulatorGame(config)
    config.width, config.height, pos = fit_to_area(config.width, config.height, pos, _work_area())
    if pos is not None:  # where the window opens (desktop pixels), e.g. beside the app
        os.environ["SDL_VIDEO_WINDOW_POS"] = f"{int(pos[0])},{int(pos[1])}"
    pygame.display.init()  # no audio subsystem needed
    pygame.font.init()
    pygame.display.set_caption(C.WINDOW_TITLE)
    screen = pygame.display.set_mode((config.width, config.height), pygame.RESIZABLE)
    if on_top:
        _keep_on_top()
    renderer = Renderer()
    clock = pygame.time.Clock()
    started = time.monotonic()
    while True:
        dt = clock.tick(config.fps) / 1000.0
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                pygame.quit()
                return 0
            if ev.type == pygame.VIDEORESIZE:
                w, h = max(225, ev.w), max(400, ev.h)
                screen = pygame.display.set_mode((w, h), pygame.RESIZABLE)
                if on_top:
                    _keep_on_top()
            elif ev.type == pygame.KEYDOWN:
                if ev.key == pygame.K_ESCAPE:
                    pygame.quit()
                    return 0
                if ev.key == pygame.K_SPACE:
                    game.toggle_running()
                elif ev.key == pygame.K_r:
                    game.reset()
                elif ev.key == pygame.K_s:
                    print(f"saved {save_screenshot(screen, game, config.screenshot_dir)}")
                elif pygame.K_1 <= ev.key <= pygame.K_4:
                    slot = ev.key - pygame.K_1
                    if ev.mod & pygame.KMOD_SHIFT:
                        game.play(slot)
                    else:
                        game.select(slot)
            elif ev.type == pygame.MOUSEBUTTONDOWN:
                handle_click(game, renderer, screen.get_size(), ev.pos, ev.button)
        game.tick(dt)
        renderer.draw(screen, game)
        pygame.display.flip()
        if max_seconds is not None and time.monotonic() - started > max_seconds:
            pygame.quit()
            return 0


def main(argv=None) -> int:
    import argparse

    ap = argparse.ArgumentParser(prog="royalevoice simulator", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--width", type=int, default=540)
    ap.add_argument("--height", type=int, default=960)
    ap.add_argument("--deck", help="8 comma-separated card names")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--stopped", action="store_true", help="start in the stopped state")
    ap.add_argument("--seconds", type=float, help="quit automatically after N seconds")
    ap.add_argument("--x", type=int, help="window position on the desktop (left edge)")
    ap.add_argument("--y", type=int, help="window position on the desktop (top edge)")
    ap.add_argument("--on-top", action="store_true", help="keep the window above other windows (Windows)")
    a = ap.parse_args(argv)
    cfg = SimulatorConfig(width=a.width, height=a.height, seed=a.seed, start_running=not a.stopped)
    if a.deck:
        cfg.deck = [c.strip() for c in a.deck.split(",")]
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    pos = (a.x, a.y) if a.x is not None and a.y is not None else None
    return run(cfg, a.seconds, pos=pos, on_top=a.on_top)


if __name__ == "__main__":
    raise SystemExit(main())
