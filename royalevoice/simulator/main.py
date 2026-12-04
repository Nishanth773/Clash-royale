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
            return
    if game.selected is not None and ax <= lx <= ax + aw and ay <= ly <= ay + ah:
        game.play(game.selected, lx, ly)


def run(config: Optional[SimulatorConfig] = None, max_seconds: Optional[float] = None) -> int:
    import pygame

    from .render import Renderer

    config = config or SimulatorConfig()
    game = SimulatorGame(config)
    pygame.display.init()  # no audio subsystem needed
    pygame.font.init()
    pygame.display.set_caption(C.WINDOW_TITLE)
    screen = pygame.display.set_mode((config.width, config.height), pygame.RESIZABLE)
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
    a = ap.parse_args(argv)
    cfg = SimulatorConfig(width=a.width, height=a.height, seed=a.seed, start_running=not a.stopped)
    if a.deck:
        cfg.deck = [c.strip() for c in a.deck.split(",")]
    os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
    return run(cfg, a.seconds)


if __name__ == "__main__":
    raise SystemExit(main())
