"""Canonical arena positions -> normalised arena coords -> screen pixels.

Normalised coords: u = 0 at the arena's left edge, 1 at the right; v = 0 at
the enemy (top) edge, 1 at your (bottom) edge. Positions are defined from
landmarks (river, bridges, towers), so they follow the arena at any window
size. Every Phase 1 position name is supported, plus left/right, lanes,
front and back.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .calibration import Calibration, Landmarks
from .geometry import Rect
from .screen_detector import ScreenLayout

# name -> side; Phase 1 names first (royalevoice/config/positions.json)
POSITION_SIDES = {
    "center": "own", "left_bridge": "bridge", "right_bridge": "bridge", "back_center": "own",
    "back_left": "own", "back_right": "own", "left_tower": "own", "right_tower": "own",
    "enemy_left_tower": "enemy", "enemy_right_tower": "enemy", "enemy_king_tower": "enemy",
    # Phase 2 extras
    "left": "bridge", "right": "bridge", "left_lane": "own", "right_lane": "own", "front": "own", "back": "own",
}
ALIASES = {"left": "left_bridge", "right": "right_bridge", "back": "back_center"}


@dataclass
class MappedPosition:
    name: str
    side: str
    u: float
    v: float
    x: int  # pixel in the captured frame
    y: int
    screen_x: int  # pixel on the desktop (frame origin added)
    screen_y: int

    def to_dict(self) -> dict:
        return {"side": self.side, "u": round(self.u, 4), "v": round(self.v, 4), "x": self.x, "y": self.y,
                "screen_x": self.screen_x, "screen_y": self.screen_y}


@dataclass
class Mapping:
    arena: Optional[Rect]
    source: str  # detected | calibration | none
    landmark_source: dict[str, str] = field(default_factory=dict)
    positions: dict[str, MappedPosition] = field(default_factory=dict)
    confidence: float = 0.0

    def get(self, name: str) -> Optional[MappedPosition]:
        return self.positions.get(name) or self.positions.get(ALIASES.get(name, ""))


def position_uv(name: str, lm: Landmarks) -> tuple[float, float]:
    t = lm.towers
    rb = lm.river_bottom
    king_top = t["player_king"][1] - t["player_king"][3] / 2
    king_bot = t["player_king"][1] + t["player_king"][3] / 2
    pl_top = t["player_left"][1] - t["player_left"][3] / 2
    pr_top = t["player_right"][1] - t["player_right"][3] / 2
    step = 0.035  # just past the river onto your side
    table = {
        "left_bridge": (lm.bridge_left_u, rb + step),
        "right_bridge": (lm.bridge_right_u, rb + step),
        "left_lane": (lm.bridge_left_u, (rb + pl_top) / 2),
        "right_lane": (lm.bridge_right_u, (rb + pr_top) / 2),
        "center": (0.5, (rb + king_top) / 2),
        "front": (0.5, rb + step),
        "back_center": (0.5, min(0.99, king_bot + (1 - king_bot) / 2)),
        "back_left": (0.06, 0.95),
        "back_right": (0.94, 0.95),
        "left_tower": (t["player_left"][0], pl_top - 0.04),
        "right_tower": (t["player_right"][0], pr_top - 0.04),
        "enemy_left_tower": tuple(t["enemy_left"][:2]),
        "enemy_right_tower": tuple(t["enemy_right"][:2]),
        "enemy_king_tower": tuple(t["enemy_king"][:2]),
    }
    if name in table:
        return table[name]
    if name in ALIASES:
        return table[ALIASES[name]]
    raise KeyError(name)


class CoordinateMapper:
    def __init__(self, calibration: Optional[Calibration] = None) -> None:
        self.calibration = calibration

    def map(self, layout: ScreenLayout, origin: tuple[int, int] = (0, 0)) -> Mapping:
        arena, source = layout.arena.arena, "detected"
        if arena is None and self.calibration is not None:
            arena, source = self.calibration.arena_rect_for(layout.frame_size), "calibration"
        if arena is None:
            return Mapping(None, "none")
        live, measured = Landmarks.from_layout(layout) if source == "detected" else (Landmarks(), [])
        base = self.calibration.landmarks if self.calibration else Landmarks()
        lm = Landmarks(base.river_top, base.river_bottom, base.bridge_left_u, base.bridge_right_u, dict(base.towers))
        src = {}
        default = "calibration" if self.calibration else "default"
        for f in ("river_top", "river_bottom", "bridge_left_u", "bridge_right_u"):
            if f in measured:
                setattr(lm, f, getattr(live, f))
            src[f] = "detected" if f in measured else default
        for k in lm.towers:
            if f"tower:{k}" in measured:
                lm.towers[k] = live.towers[k]
            src[f"tower:{k}"] = "detected" if f"tower:{k}" in measured else default
        out = Mapping(arena, source, src)
        overrides = self.calibration.position_overrides if self.calibration else {}
        for name, side in POSITION_SIDES.items():
            u, v = overrides.get(name) or position_uv(name, lm)
            x, y = self.to_pixels(arena, u, v)
            out.positions[name] = MappedPosition(name, side, u, v, x, y, x + origin[0], y + origin[1])
        n_det = sum(1 for s in src.values() if s == "detected")
        out.confidence = (1.0 if source == "detected" else 0.6) * (0.5 + 0.5 * n_det / len(src))
        return out

    @staticmethod
    def to_pixels(arena: Rect, u: float, v: float) -> tuple[int, int]:
        return int(round(arena.x + u * arena.w)), int(round(arena.y + v * arena.h))

    @staticmethod
    def to_normalized(arena: Rect, x: float, y: float) -> tuple[float, float]:
        return (x - arena.x) / arena.w, (y - arena.y) / arena.h

    @staticmethod
    def region_of(u: float, v: float, lm: Optional[Landmarks] = None) -> str:
        lm = lm or Landmarks()
        if not (0 <= u <= 1 and 0 <= v <= 1):
            return "outside"
        if v < lm.river_top:
            return "enemy"
        if v <= lm.river_bottom:
            return "river"
        return "own"
