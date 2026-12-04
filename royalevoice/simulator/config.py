"""Simulator settings and the logical layout it is drawn from.

The simulator renders a 450x800 logical screen and scales it to fit any
window (letterboxed). The vision code does NOT import this module: it has
to find everything on the rendered pixels by itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

LOGICAL_W, LOGICAL_H = 450, 800
WINDOW_TITLE = "RoyaleVoice Training Simulator"

DEFAULT_DECK = [
    "Valkyrie", "Hog Rider", "Fireball", "Skeleton Army",
    "Musketeer", "Mini P.E.K.K.A", "The Log", "Knight",
]

# --- palette (RGB) -----------------------------------------------------------
BG = (16, 16, 20)
TOPBAR = (28, 32, 46)
BORDER = (105, 105, 115)
GRASS_A = (88, 168, 78)
GRASS_B = (80, 156, 72)
RIVER = (70, 175, 215)
BRIDGE = (150, 100, 55)
BRIDGE_DARK = (110, 70, 35)
ENEMY_TOWER = (205, 60, 60)
ENEMY_DARK = (130, 35, 35)
PLAYER_TOWER = (70, 90, 200)
PLAYER_DARK = (40, 50, 130)
PANEL = (34, 38, 54)
CARD_FRAME = (235, 228, 205)
ELIXIR = (205, 70, 225)
BAR_BG = (62, 44, 72)
BAR_OUTLINE = (235, 205, 250)
SELECT = (255, 215, 0)
WHITE = (255, 255, 255)

# --- logical layout (x, y, w, h) -----------------------------------------------
TOP_BAR = (0, 0, 450, 40)
ARENA = (15, 40, 420, 560)
RIVER_RECT = (15, 306, 420, 28)
BRIDGES = [(97, 298, 46, 44), (307, 298, 46, 44)]
TOWERS = {  # name: (center_x, center_y, w, h, side)
    "enemy_king": (225, 85, 64, 56, "enemy"),
    "enemy_left": (120, 160, 48, 44, "enemy"),
    "enemy_right": (330, 160, 48, 44, "enemy"),
    "player_left": (120, 480, 48, 44, "player"),
    "player_right": (330, 480, 48, 44, "player"),
    "player_king": (225, 555, 64, 56, "player"),
}
HAND_PANEL = (0, 600, 450, 200)
NEXT_SLOT = (12, 622, 50, 64)
CARD_SLOTS = [(75 + i * 92, 616, 84, 108) for i in range(4)]
ELIXIR_NUMBER = (37, 756, 20)  # circle centre x, y, radius
ELIXIR_BAR = (75, 742, 360, 28)


@dataclass
class SimulatorConfig:
    width: int = 540
    height: int = 960
    deck: list[str] = field(default_factory=lambda: list(DEFAULT_DECK))
    seed: Optional[int] = 7
    start_elixir: float = 5.0
    max_elixir: float = 10.0
    elixir_per_second: float = 1 / 2.8
    fps: int = 30
    start_running: bool = True
    screenshot_dir: str = "logs/screenshots"

    def validate(self, known_cards: dict) -> None:
        if len(self.deck) != 8:
            raise ValueError(f"deck must have 8 cards, got {len(self.deck)}")
        unknown = [c for c in self.deck if c not in known_cards]
        if unknown:
            raise ValueError(f"unknown cards in deck: {unknown}")
        if len(set(self.deck)) != 8:
            raise ValueError("deck has duplicate cards")
        if self.width < 225 or self.height < 400:
            raise ValueError("window must be at least 225x400")
