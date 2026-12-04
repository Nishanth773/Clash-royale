"""Arena calibration: landmark positions saved as resolution-independent fractions.

    python -m royalevoice vision calibrate      (simulator running, nothing covering the arena)

Detection already runs on every frame; calibration is the fallback when a
landmark is hidden (a tower covered, the window partly off-screen) and it
lets you nudge deploy spots with ``position_overrides`` (u, v in 0..1 of the
arena, u = left->right, v = enemy side (top) -> your side (bottom)).
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Optional

import numpy as np

from ..config.settings import default_user_dir
from .geometry import Rect
from .screen_detector import ScreenLayout, ScreenStatus

CALIBRATION_VERSION = 1


def default_calibration_path() -> Path:
    return default_user_dir() / "calibration.json"


@dataclass
class Landmarks:
    """Everything as fractions of the arena rectangle (u = x, v = y)."""

    river_top: float = 0.4643  # defaults = the simulator's design, used only if nothing else is known
    river_bottom: float = 0.5143
    bridge_left_u: float = 0.25
    bridge_right_u: float = 0.75
    towers: dict[str, list[float]] = field(default_factory=lambda: {  # name: [u, v, w, h]
        "enemy_king": [0.5, 0.0804, 0.1524, 0.1], "enemy_left": [0.25, 0.2143, 0.1143, 0.0786],
        "enemy_right": [0.75, 0.2143, 0.1143, 0.0786], "player_left": [0.25, 0.7857, 0.1143, 0.0786],
        "player_right": [0.75, 0.7857, 0.1143, 0.0786], "player_king": [0.5, 0.9196, 0.1524, 0.1]})

    @staticmethod
    def from_layout(layout: ScreenLayout) -> tuple["Landmarks", list[str]]:
        """Landmarks measured in one frame; returns the names of fields that were measured."""
        lm, measured = Landmarks(), []
        a = layout.arena.arena
        if a is None:
            return lm, measured
        if layout.arena.river is not None:
            r = layout.arena.river
            lm.river_top, lm.river_bottom = (r.y - a.y) / a.h, (r.bottom - a.y) / a.h
            measured += ["river_top", "river_bottom"]
        if len(layout.arena.bridges) == 2:
            lm.bridge_left_u = (layout.arena.bridges[0].center[0] - a.x) / a.w
            lm.bridge_right_u = (layout.arena.bridges[1].center[0] - a.x) / a.w
            measured += ["bridge_left_u", "bridge_right_u"]
        for name, t in layout.arena.towers.items():
            lm.towers[name] = [(t.center[0] - a.x) / a.w, (t.center[1] - a.y) / a.h, t.w / a.w, t.h / a.h]
            measured.append(f"tower:{name}")
        return lm, measured


@dataclass
class Calibration:
    version: int = CALIBRATION_VERSION
    created: str = ""
    frames_used: int = 0
    frame_size: Optional[list[int]] = None  # capture size when calibrated
    arena_in_frame: Optional[list[float]] = None  # arena rect as fractions of the frame [x, y, w, h]
    landmarks: Landmarks = field(default_factory=Landmarks)
    position_overrides: dict[str, list[float]] = field(default_factory=dict)

    def arena_rect_for(self, frame_size: tuple[int, int]) -> Optional[Rect]:
        """Arena rectangle for a frame of this size, if the window looks the same."""
        if not self.arena_in_frame or not self.frame_size:
            return None
        fw, fh = frame_size
        cw, ch = self.frame_size
        if abs(fw / fh - cw / ch) > 0.02:  # different aspect ratio: letterboxing differs
            return None
        x, y, w, h = self.arena_in_frame
        return Rect(int(x * fw), int(y * fh), int(w * fw), int(h * fh))

    def save(self, path: Optional[Path] = None) -> Path:
        path = Path(path or default_calibration_path())
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), indent=2))
        return path

    @staticmethod
    def load(path: Optional[Path] = None) -> Optional["Calibration"]:
        path = Path(path or default_calibration_path())
        if not path.exists():
            return None
        d = json.loads(path.read_text())
        if d.get("version") != CALIBRATION_VERSION:
            return None
        lm = Landmarks(**d.get("landmarks", {}))
        return Calibration(d["version"], d.get("created", ""), d.get("frames_used", 0), d.get("frame_size"),
                           d.get("arena_in_frame"), lm, d.get("position_overrides", {}))


def calibrate(layouts: list[ScreenLayout], min_frames: int = 3) -> Calibration:
    """Median landmarks over several clean gameplay frames."""
    good = [l for l in layouts if l.status is ScreenStatus.GAMEPLAY and l.arena.arena is not None
            and len(l.arena.bridges) == 2 and len(l.arena.towers) == 6 and l.arena.river is not None]
    if len(good) < min_frames:
        raise ValueError(f"need {min_frames} clean gameplay frames, got {len(good)} "
                         "(start the simulator, press SPACE so it is running, keep the window visible)")
    lms = [Landmarks.from_layout(l)[0] for l in good]
    med = lambda xs: float(np.median(xs))  # noqa: E731
    lm = Landmarks(
        river_top=med([x.river_top for x in lms]), river_bottom=med([x.river_bottom for x in lms]),
        bridge_left_u=med([x.bridge_left_u for x in lms]), bridge_right_u=med([x.bridge_right_u for x in lms]),
        towers={k: [med([x.towers[k][i] for x in lms]) for i in range(4)] for k in lms[0].towers},
    )
    fw, fh = good[-1].frame_size
    a = good[-1].arena.arena
    return Calibration(created=time.strftime("%Y-%m-%d %H:%M:%S"), frames_used=len(good), frame_size=[fw, fh],
                       arena_in_frame=[a.x / fw, a.y / fh, a.w / fw, a.h / fh], landmarks=lm)
