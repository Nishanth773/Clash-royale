"""Test harness: the real simulator game logic, rendered off-screen, behind a fake desktop.

- Frames: ``SimulatorGame`` rendered to pixels exactly as the window draws it; the vision
  pipeline only ever sees these pixels (nothing reads the game state at runtime).
- Input: ``FakeBackend`` presses are passed to the simulator's own mouse handler
  (``simulator.main.handle_click``) with window-relative coordinates, just as SDL would.
Used where real OS input is unsafe or unavailable (headless CI). The live test in
tests/test_live_execution.py uses the real window, real capture and real mouse input.
"""

from __future__ import annotations

import os
import threading
import time

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from royalevoice.execution import SIMULATOR_WINDOW_TITLE
from royalevoice.execution.windows import FakeBackend, WindowInfo
from royalevoice.simulator import SimulatorConfig, SimulatorGame
from royalevoice.simulator.main import handle_click
from royalevoice.simulator.render import Renderer, render_frame
from royalevoice.vision.geometry import Rect
from royalevoice.vision.screen_capture import Frame


class VirtualSimulator:
    def __init__(self, origin=(100, 40), size=(540, 960), **cfg) -> None:
        cfg.setdefault("seed", 7)
        self.game = SimulatorGame(SimulatorConfig(**cfg))
        self.origin, self.size = origin, size
        self.renderer = Renderer()
        self.lock = threading.Lock()
        self.frozen = False  # True: frames stop changing (simulates a hung window)
        self.ignore_input = False  # True: clicks do nothing (simulates lost input)
        self.window = WindowInfo("sim-1", SIMULATOR_WINDOW_TITLE, Rect(origin[0], origin[1], size[0], size[1]))
        self.backend = FakeBackend([self.window], on_press=self._press)
        self._last = time.monotonic()
        self._idx = 0
        self._frozen_img = None

    # ---- FakeBackend -> simulator mouse handler
    def _press(self, win, x, y, button) -> None:
        if self.ignore_input:
            return
        with self.lock:
            handle_click(self.game, self.renderer, self.size, (x - self.origin[0], y - self.origin[1]),
                         1 if button == "left" else 3)

    # ---- frame source for ScreenCapture
    def grab(self) -> Frame:
        with self.lock:
            now = time.monotonic()
            self.game.tick(now - self._last)
            self._last = now
            if self.frozen and self._frozen_img is not None:
                img = self._frozen_img
            else:
                img = render_frame(self.game, self.size)[:, :, ::-1].copy()
                self._frozen_img = img
        self._idx += 1
        return Frame(img, time.time(), self._idx, "window", self.origin, 0.0)

    def close(self) -> None:
        pass

    def truth(self) -> dict:  # for assertions only
        with self.lock:
            return self.game.ground_truth()
