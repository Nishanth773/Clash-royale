"""Arena detection: boundaries, river, bridges and towers, by colour segmentation."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

from .config import hsv_mask, load_vision_config
from .geometry import Point, Rect


@dataclass
class ArenaLayout:
    arena: Optional[Rect] = None
    river: Optional[Rect] = None
    bridges: list[Rect] = field(default_factory=list)  # sorted left -> right
    towers: dict[str, Rect] = field(default_factory=dict)  # enemy_left, enemy_king, ..., player_king
    grass_value: float = 0.0  # mean brightness of grass: low = something covers the arena
    confidence: float = 0.0
    issues: list[str] = field(default_factory=list)
    detect_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "arena": self.arena.to_dict() if self.arena else None,
            "river": self.river.to_dict() if self.river else None,
            "bridges": [b.to_dict() for b in self.bridges],
            "towers": {k: v.to_dict() for k, v in self.towers.items()},
            "confidence": round(self.confidence, 3),
            "issues": list(self.issues),
        }


def _components(mask: np.ndarray, min_area: int) -> list[tuple[Rect, int]]:
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    out = []
    for i in range(1, n):
        x, y, w, h, a = stats[i]
        if a >= min_area:
            out.append((Rect(int(x), int(y), int(w), int(h)), int(a)))
    return out


class ArenaDetector:
    def __init__(self, cfg: Optional[dict] = None) -> None:
        self.cfg = cfg or load_vision_config()

    def detect(self, image: np.ndarray) -> ArenaLayout:
        t0 = time.perf_counter()
        cfg = self.cfg
        out = ArenaLayout()
        H, W = image.shape[:2]
        # work on at most ~detection_pixels pixels: big captures are shrunk, the arena stays >= ~250 px wide
        scale = min(1.0, (cfg["detection_pixels"] / float(W * H)) ** 0.5)
        small = cv2.resize(image, (int(W * scale), int(H * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else image
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        inv = 1.0 / scale
        up = lambda r: Rect(int(r.x * inv), int(r.y * inv), int(round(r.w * inv)), int(round(r.h * inv)))  # noqa: E731

        grass = hsv_mask(hsv, "grass", cfg)
        river = hsv_mask(hsv, "river", cfg)
        bridge = hsv_mask(hsv, "bridge", cfg)
        enemy = cv2.bitwise_or(hsv_mask(hsv, "enemy_low", cfg), hsv_mask(hsv, "enemy_high", cfg))
        player = hsv_mask(hsv, "player", cfg)
        field_mask = grass | river | bridge | enemy | player
        k = max(3, int(small.shape[1] * 0.01)) | 1
        field_mask = cv2.morphologyEx(field_mask, cv2.MORPH_CLOSE, np.ones((k, k), np.uint8))
        comps = _components(field_mask, int(small.shape[0] * small.shape[1] * 0.03))
        lo, hi = cfg["arena_aspect"]
        cands = []
        for r, a in comps:
            if not lo <= r.w / max(1, r.h) <= hi or a < 0.6 * r.area:  # arena is a solid block
                continue
            if float((r.crop(grass) > 0).mean()) < 0.35:  # ... and mostly grass
                continue
            cands.append((r, a))
        if not cands:
            out.issues.append("arena not found")
            out.detect_ms = (time.perf_counter() - t0) * 1000
            return out
        arena_s, _ = max(cands, key=lambda c: c[1])
        out.arena = up(arena_s)
        sub = lambda m: arena_s.crop(m)  # noqa: E731
        g = sub(grass)
        v = sub(hsv[:, :, 2])
        out.grass_value = float(v[g > 0].mean()) if np.any(g) else 0.0
        conf = [min(1.0, float((g > 0).mean()) / 0.6)]  # grass covers ~75% when nothing overlaps

        # river: rows mostly river-coloured
        rv = sub(river)
        rows = (rv > 0).mean(axis=1)
        idx = np.where(rows > 0.35)[0]
        if idx.size:
            # longest run of consecutive rows
            runs = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
            run = max(runs, key=len)
            out.river = up(Rect(arena_s.x, arena_s.y + int(run[0]), arena_s.w, int(run[-1] - run[0] + 1)))
            centre = (run[0] + run[-1]) / 2 / arena_s.h
            conf.append(1.0 - min(1.0, abs(centre - 0.5) * 4))
        else:
            out.issues.append("river not found")
            conf.append(0.0)

        # bridges: brown blobs overlapping the river band
        bcomp = _components(sub(bridge), max(4, int(arena_s.w * arena_s.h * 0.002)))
        if out.river is not None:
            ry0 = (out.river.y * scale) - arena_s.y
            ry1 = ry0 + out.river.h * scale
            bcomp = [c for c in bcomp if c[0].y <= ry1 and c[0].bottom >= ry0]
        bcomp = sorted(bcomp, key=lambda c: -c[1])[:2]
        out.bridges = sorted((up(r.offset(arena_s.x, arena_s.y)) for r, _ in bcomp), key=lambda r: r.x)
        conf.append(len(out.bridges) / 2)
        if len(out.bridges) != 2:
            out.issues.append(f"found {len(out.bridges)} bridges")

        # towers
        min_t = max(4, int(arena_s.w * arena_s.h * 0.004))
        for side, mask in (("enemy", enemy), ("player", player)):
            tc = sorted(_components(sub(mask), min_t), key=lambda c: -c[1])[:3]
            rects = [up(r.offset(arena_s.x, arena_s.y)) for r, _ in tc]
            found = 0
            if rects:
                king = max(rects, key=lambda r: r.area)
                cx = out.arena.center[0]
                if abs(king.center[0] - cx) < out.arena.w * 0.12:
                    out.towers[f"{side}_king"] = king
                    found += 1
                    rects = [r for r in rects if r is not king]
                for r in rects:
                    name = f"{side}_left" if r.center[0] < cx else f"{side}_right"
                    if name not in out.towers:
                        out.towers[name] = r
                        found += 1
            conf.append(found / 3)
            if found < 3:
                out.issues.append(f"{side}: {found}/3 towers visible")
        out.confidence = float(np.mean(conf))
        out.detect_ms = (time.perf_counter() - t0) * 1000
        return out


def tower_centers(layout: ArenaLayout) -> dict[str, Point]:
    return {k: Point(*r.center) for k, r in layout.towers.items()}
