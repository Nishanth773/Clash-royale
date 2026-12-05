"""Gameplay screen detection: where the arena, card hand and elixir UI are.

Works on any capture size: first the arena is found by colour (arena_detector),
then the hand panel is searched in the band directly below it, and the card
slots / elixir bar are found inside that band from their own pixels.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

import cv2
import numpy as np

from .arena_detector import ArenaDetector, ArenaLayout, _components
from .config import hsv_mask, load_vision_config
from .geometry import Rect


class ScreenStatus(str, Enum):
    GAMEPLAY = "gameplay"  # arena, hand and elixir visible and unobstructed
    OVERLAY = "overlay"  # arena found but covered (e.g. simulator stopped)
    PARTIAL = "partial"  # arena found but hand/elixir UI missing
    NO_GAME = "no_game"  # nothing that looks like the simulator


@dataclass
class ScreenLayout:
    frame_size: tuple[int, int]
    status: ScreenStatus
    arena: ArenaLayout
    hand_region: Optional[Rect] = None
    card_slots: list[Rect] = field(default_factory=list)  # exactly 4 when found, left -> right
    next_slot: Optional[Rect] = None
    elixir_bar: Optional[Rect] = None  # interior of the bar
    elixir_number: Optional[Rect] = None
    confidence: float = 0.0
    issues: list[str] = field(default_factory=list)
    detect_ms: float = 0.0

    def to_dict(self) -> dict:
        return {
            "frame_size": list(self.frame_size),
            "status": self.status.value,
            "arena": self.arena.to_dict(),
            "hand_region": self.hand_region.to_dict() if self.hand_region else None,
            "card_slots": [r.to_dict() for r in self.card_slots],
            "next_slot": self.next_slot.to_dict() if self.next_slot else None,
            "elixir_bar": self.elixir_bar.to_dict() if self.elixir_bar else None,
            "elixir_number": self.elixir_number.to_dict() if self.elixir_number else None,
            "confidence": round(self.confidence, 3),
            "issues": list(self.issues),
        }


class ScreenDetector:
    def __init__(self, cfg: Optional[dict] = None) -> None:
        self.cfg = cfg or load_vision_config()
        self.arena_detector = ArenaDetector(self.cfg)

    def detect(self, image: np.ndarray) -> ScreenLayout:
        t0 = time.perf_counter()
        H, W = image.shape[:2]
        arena = self.arena_detector.detect(image)
        layout = ScreenLayout((W, H), ScreenStatus.NO_GAME, arena, issues=list(arena.issues))
        if arena.arena is None:
            layout.detect_ms = (time.perf_counter() - t0) * 1000
            return layout
        a = arena.arena
        # The hand panel sits directly below the arena, about 0.36 arena-heights tall.
        margin = int(a.w * 0.06)
        hand = Rect(a.x - margin, a.bottom, a.w + 2 * margin, int(a.h * self.cfg["hand_height_ratio"]) + 2).clip(W, H)
        if hand.h < a.h * 0.2:
            layout.status = ScreenStatus.PARTIAL
            layout.issues.append("hand panel outside the captured image")
        else:
            layout.hand_region = hand
            self._find_cards(image, layout)
            self._find_elixir(image, layout)
        ok_cards = len(layout.card_slots) == 4
        ok_elixir = layout.elixir_bar is not None
        if layout.status is not ScreenStatus.PARTIAL:
            if arena.grass_value < self.cfg["overlay_grass_value"]:
                layout.status = ScreenStatus.OVERLAY
                layout.issues.append("arena is covered (simulator stopped or a menu is open)")
            elif ok_cards and ok_elixir:
                layout.status = ScreenStatus.GAMEPLAY
            else:
                layout.status = ScreenStatus.PARTIAL
        layout.confidence = float(np.mean([arena.confidence, 1.0 if ok_cards else 0.0, 1.0 if ok_elixir else 0.0]))
        layout.detect_ms = (time.perf_counter() - t0) * 1000
        return layout

    # ------------------------------------------------------------------ hand
    def _find_cards(self, image: np.ndarray, layout: ScreenLayout) -> None:
        hand = layout.hand_region
        assert hand is not None
        crop = hand.crop(image)
        top = crop[: int(crop.shape[0] * 0.66)]  # cards live in the upper two thirds
        # panel colour = the most common (quantised) colour in the band
        q = (top[::2, ::2] // 8).reshape(-1, 3).astype(np.int32)
        keys = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
        mode = np.bincount(keys).argmax()
        panel = np.array([(mode // 1024) * 8 + 4, ((mode // 32) % 32) * 8 + 4, (mode % 32) * 8 + 4])
        diff = np.abs(top.astype(np.int16) - panel.astype(np.int16)).sum(axis=2)
        mask = (diff > 45).astype(np.uint8) * 255
        comps = _components(mask, int(top.shape[0] * top.shape[1] * 0.01))
        cands = [r for r, _ in comps if 0.55 <= r.w / max(1, r.h) <= 1.0]
        if len(cands) < 4:
            layout.issues.append(f"found {len(cands)} card shapes in the hand")
            return
        cands.sort(key=lambda r: -r.area)
        big = cands[:4]
        ref = np.median([r.h for r in big])
        big = [r for r in big if abs(r.h - ref) < ref * 0.2]
        if len(big) != 4:
            layout.issues.append("card slots have inconsistent sizes")
            return
        layout.card_slots = sorted((r.offset(hand.x, hand.y) for r in big), key=lambda r: r.x)
        small = [r for r in cands[4:] if r.h < ref * 0.8 and r.x + hand.x < layout.card_slots[0].x]
        if small:
            layout.next_slot = max(small, key=lambda r: r.area).offset(hand.x, hand.y)

    # ---------------------------------------------------------------- elixir
    def _find_elixir(self, image: np.ndarray, layout: ScreenLayout) -> None:
        hand = layout.hand_region
        assert hand is not None
        y0 = int(hand.h * 0.55)
        crop = image[hand.y + y0 : hand.bottom, hand.x : hand.right]
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        outline = hsv_mask(hsv, "bar_outline", self.cfg)
        cw = crop.shape[1]
        # The bar never touches the sides of the hand band (the elixir number sits on its left);
        # a full-width line is something else, e.g. a taskbar edge caught in the capture.
        comps = [(r, a) for r, a in _components(outline, 10)
                 if r.w > 6 * r.h and r.w > hand.w * 0.4 and r.x > 0 and r.right < cw]
        if not comps:
            layout.issues.append("elixir bar not found")
            return
        bar, _ = max(comps, key=lambda c: c[0].w)
        # outline thickness ~ 7% of bar height: step inside it
        t = max(1, int(round(bar.h * 0.12)))
        layout.elixir_bar = Rect(bar.x + t, bar.y + t, bar.w - 2 * t, bar.h - 2 * t).offset(hand.x, hand.y + y0)
        left = hsv[:, : bar.x]
        num = []
        if left.size:
            elix = hsv_mask(left, "elixir", self.cfg)
            num = [(r, a) for r, a in _components(elix, 10) if 0.7 <= r.w / max(1, r.h) <= 1.4]
        if num:
            r, _ = max(num, key=lambda c: c[1])
            layout.elixir_number = r.offset(hand.x, hand.y + y0)
        else:
            layout.issues.append("elixir number not found")
