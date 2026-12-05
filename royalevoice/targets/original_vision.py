"""Phase 5 Stage B: reading the ORIGINAL Clash Royale screen (read-only).

Layout measured on the user's own captures (Windows 11, Google Play Games, 2026-12-04/05):
the game picture sits inside the host window's client area, below a black title bar and right
of a dark toolbar. Inside that picture (the "viewport"):

- card slots, the next-card preview and the elixir bar are anchored to the viewport's BOTTOM
  and measured in viewport WIDTHS (the UI scales with width);
- the arena is measured in fractions of the viewport (u = x / w, v = y / h).

Nothing here sends input to the game. Card identities come only from templates the user makes
on their own PC from their own screenshots (``scripts/phase5_card_templates.py``); those
pictures are Supercell's art and are never shipped in the repository.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from ..vision.card_templates import TEMPLATE_SIZE, TemplateLibrary
from ..vision.geometry import Rect

# --------------------------------------------------------------------------- layout
# x ranges as fractions of viewport width; y as distance from the viewport bottom in widths
SLOT_X = [(0.226, 0.400), (0.417, 0.589), (0.604, 0.778), (0.794, 0.967)]
SLOT_TOP_W, SLOT_BOTTOM_W = 0.293, 0.079
NEXT_X = (0.054, 0.132)  # the small "Next:" preview, bottom-left
NEXT_TOP_W, NEXT_BOTTOM_W = 0.111, 0.013
ELIXIR_X0, ELIXIR_X1 = 0.271, 0.976  # inside the bar, 10 segments
ELIXIR_Y_TOP_W, ELIXIR_Y_BOTTOM_W = 0.050, 0.018
# arena, as fractions of the viewport (measured on the user's Training Camp frames)
ARENA_X0, ARENA_X1, ARENA_Y0, ARENA_Y1 = 0.070, 0.935, 0.080, 0.765
ASPECT_RANGE = (0.50, 0.62)  # viewport w / h (measured 0.560 and 0.566)


def original_templates_dir(user_dir: Optional[Path] = None) -> Path:
    from ..config.settings import default_user_dir

    return Path(user_dir or default_user_dir()) / "original_templates"


def find_viewport(img: np.ndarray) -> Optional[Rect]:
    """The game picture inside the captured client area: strips the host's dark title bar and
    toolbar (and any black letterbox). None if what is left doesn't look like a portrait game."""
    h, w = img.shape[:2]
    if h < 50 or w < 50:
        return None
    dark = img.max(axis=2) < 40
    mid_rows = slice(int(h * 0.1), int(h * 0.9))
    mid_cols = slice(int(w * 0.25), int(w * 0.95))
    row_dark = dark[:, mid_cols].mean(axis=1)
    col_dark = dark[mid_rows, :].mean(axis=0)

    def edge(frac: np.ndarray, limit: int, reverse: bool = False) -> int:
        """Thickness of the dark band at one edge. A 1-2 px window border line and the
        host's title text/toolbar icons are tolerated: the band ends where two lines in a
        row are mostly not dark."""
        f = frac[::-1] if reverse else frac
        if f[:8].mean() < 0.3:
            return 0
        for i in range(1, min(limit, len(f) - 1)):
            if f[i] < 0.3 and f[i + 1] < 0.3:
                return i
        return 0

    top = edge(row_dark, h // 4)
    bottom = edge(row_dark, h // 8, reverse=True)
    left = edge(col_dark, w // 3)
    right = edge(col_dark, w // 4, reverse=True)
    vp = Rect(left, top, w - left - right, h - top - bottom)
    if vp.w < 100 or vp.h < 150 or not (ASPECT_RANGE[0] <= vp.w / vp.h <= ASPECT_RANGE[1]):
        return None
    return vp


def slot_rects(vp: Rect) -> list[Rect]:
    y0 = vp.bottom - SLOT_TOP_W * vp.w
    y1 = vp.bottom - SLOT_BOTTOM_W * vp.w
    return [Rect(int(vp.x + a * vp.w), int(y0), int((b - a) * vp.w), int(y1 - y0)) for a, b in SLOT_X]


def next_rect(vp: Rect) -> Rect:
    y0 = vp.bottom - NEXT_TOP_W * vp.w
    y1 = vp.bottom - NEXT_BOTTOM_W * vp.w
    return Rect(int(vp.x + NEXT_X[0] * vp.w), int(y0), int((NEXT_X[1] - NEXT_X[0]) * vp.w), int(y1 - y0))


def elixir_rect(vp: Rect) -> Rect:
    y0 = vp.bottom - ELIXIR_Y_TOP_W * vp.w
    y1 = vp.bottom - ELIXIR_Y_BOTTOM_W * vp.w
    return Rect(int(vp.x + ELIXIR_X0 * vp.w), int(y0), int((ELIXIR_X1 - ELIXIR_X0) * vp.w), max(2, int(y1 - y0)))


SLOT_PAD = 0.06


def pad_rect(r: Rect, pad: float) -> Rect:
    dx, dy = int(round(r.w * pad)), int(round(r.h * pad))
    return Rect(r.x - dx, r.y - dy, r.w + 2 * dx, r.h + 2 * dy)


def arena_rect(vp: Rect) -> Rect:
    return Rect(int(vp.x + ARENA_X0 * vp.w), int(vp.y + ARENA_Y0 * vp.h),
                int((ARENA_X1 - ARENA_X0) * vp.w), int((ARENA_Y1 - ARENA_Y0) * vp.h))


def _crop(img: np.ndarray, r: Rect) -> np.ndarray:
    r = r.clip(img.shape[1], img.shape[0])
    return img[r.y:r.bottom, r.x:r.right]


def _pink(hsv: np.ndarray) -> np.ndarray:
    hue = (hsv[..., 0] >= 135) & (hsv[..., 0] <= 175)
    # normal fill, or the pale flash the bar shows while a segment fills up
    return hue & (((hsv[..., 1] > 90) & (hsv[..., 2] > 110)) | ((hsv[..., 1] > 30) & (hsv[..., 2] > 190)))


def _blue(bgr: np.ndarray) -> np.ndarray:
    b, g, r = (bgr[..., i].astype(int) for i in range(3))
    return (b > r + 40) & (b > g + 10)


def read_elixir(img: np.ndarray, vp: Rect) -> tuple[Optional[float], float, dict]:
    """Elixir from how far the pink fill reaches along the 10-segment bar (no digit reading)."""
    bar = _crop(img, elixir_rect(vp))
    if bar.size == 0:
        return None, 0.0, {"reason": "bar outside the picture"}
    hsv = cv2.cvtColor(bar, cv2.COLOR_BGR2HSV)
    pink = _pink(hsv).mean(axis=0) > 0.5
    blue = _blue(bar).mean(axis=0) > 0.5
    covered = (pink | blue).mean()  # the bar is pink (filled) or blue (empty) everywhere
    n = len(pink)
    xs = np.where(pink)[0]
    fill = 0.0 if len(xs) == 0 else (xs.max() + 1) / n
    # pink must be one block from the left; scattered pink means it isn't the bar
    contiguous = 1.0 if len(xs) == 0 else pink[: xs.max() + 1].mean()
    value = round(min(10.0, max(0.0, fill * 10)), 2)
    conf = float(min(1.0, max(0.0, (covered - 0.6) / 0.3)) * min(1.0, max(0.0, (contiguous - 0.5) / 0.3)))
    return value, conf, {"fill": round(fill, 3), "covered": round(float(covered), 3),
                         "contiguous": round(float(contiguous), 3)}


def gameplay_score(img: np.ndarray, vp: Rect) -> tuple[float, dict]:
    """0..1: the blue card panel and the elixir bar are where a battle shows them."""
    slots = slot_rects(vp)
    gaps = []
    for a, b in zip(slots, slots[1:]):
        gaps.append(Rect(a.right + 1, a.y + a.h // 4, max(1, b.x - a.right - 2), a.h // 2))
    gap_blue = float(np.mean([_blue(_crop(img, g)).mean() for g in gaps]))
    left_panel = Rect(int(vp.x + 0.03 * vp.w), slots[0].y, int(0.15 * vp.w), slots[0].h // 3)
    panel_blue = float(_blue(_crop(img, left_panel)).mean())
    _, econf, ed = read_elixir(img, vp)
    # the arena's grass above the panel (menus and chest screens are blue too, but have no arena)
    ar = _crop(img, arena_rect(vp)).astype(int)
    green = float(((ar[..., 1] > ar[..., 2] + 15) & (ar[..., 1] > ar[..., 0] + 15)).mean()) if ar.size else 0.0
    score = (0.4 * min(1.0, gap_blue / 0.7) + 0.2 * min(1.0, panel_blue / 0.6) + 0.4 * econf) * min(1.0, green / 0.25)
    return score, {"gap_blue": round(gap_blue, 3), "panel_blue": round(panel_blue, 3), "elixir_conf": round(econf, 3),
                   "arena_green": round(green, 3)}


@dataclass
class SlotReading:
    index: int
    rect: Rect
    card: Optional[str]
    confidence: float
    dimmed: bool
    candidates: list = field(default_factory=list)


def _norm(img: np.ndarray) -> np.ndarray:
    g = cv2.cvtColor(cv2.resize(img, TEMPLATE_SIZE, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    return cv2.equalizeHist(g)


class CardMatcher:
    """Grey-level template matching against the user's own card templates (dimmed cards are
    grey, so colour isn't used for identity)."""

    def __init__(self, library: Optional[TemplateLibrary] = None, min_score: float = 0.55) -> None:
        self.library = library
        self.min_score = min_score
        self._grey = {c: _norm(im) for c, im in (library.images.items() if library else [])}

    def __len__(self) -> int:
        return len(self._grey)

    def match(self, crop: np.ndarray, pad: float = 0.0) -> tuple[Optional[str], float, list]:
        """``crop`` is the slot; with ``pad`` > 0 it holds that much extra margin on every side
        (fraction of the slot size) and the template may slide inside it, which absorbs small
        layout offsets between window sizes."""
        if not self._grey or crop.size == 0:
            return None, 0.0, []
        tw, th = TEMPLATE_SIZE
        size = (int(round(tw * (1 + 2 * pad))), int(round(th * (1 + 2 * pad))))
        g = cv2.equalizeHist(cv2.cvtColor(cv2.resize(crop, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY))
        scores = sorted(((float(cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED).max()), c)
                         for c, t in self._grey.items()), reverse=True)
        best, card = scores[0]
        second = scores[1][0] if len(scores) > 1 else -1.0
        cands = [{"card": c, "score": round(s, 3)} for s, c in scores[:3]]
        if best < self.min_score or best - second < 0.08:
            return None, max(0.0, best), cands
        # confidence: how good the best match is and how clearly it beats the runner-up
        conf = max(0.0, min(1.0, 0.5 * best + 0.5 + (best - second) - 0.25))
        return card, conf, cands


def is_dimmed(crop: np.ndarray) -> bool:
    if crop.size == 0:
        return False
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    return float(hsv[..., 1].mean()) < 45


@dataclass
class Reading:
    viewport: Optional[Rect]
    gameplay: bool
    gameplay_score: float
    elixir: Optional[float] = None
    elixir_confidence: float = 0.0
    slots: list[SlotReading] = field(default_factory=list)
    next_card: Optional[SlotReading] = None
    arena: Optional[Rect] = None
    detail: dict = field(default_factory=dict)


class OriginalVision:
    GAMEPLAY_MIN = 0.6

    def __init__(self, matcher: Optional[CardMatcher] = None, templates_dir: Optional[Path] = None) -> None:
        if matcher is None:
            folder = templates_dir or original_templates_dir()
            lib = TemplateLibrary(folder) if Path(folder).exists() else None
            matcher = CardMatcher(lib)
        self.matcher = matcher
        self._viewport: Optional[Rect] = None
        self._viewport_for: Optional[tuple] = None

    def viewport(self, img: np.ndarray) -> Optional[Rect]:
        vp = find_viewport(img)
        if vp is not None:
            self._viewport, self._viewport_for = vp, img.shape[:2]
            return vp
        # dark game screens (loading) hide the edges: reuse the last one for the same window size
        if self._viewport is not None and self._viewport_for == img.shape[:2]:
            return self._viewport
        return None

    def read(self, img: np.ndarray, viewport: Optional[Rect] = None) -> Reading:
        vp = viewport or self.viewport(img)
        if vp is None:
            return Reading(None, False, 0.0, detail={"reason": "no portrait game picture found in the window"})
        score, gd = gameplay_score(img, vp)
        rd = Reading(vp, score >= self.GAMEPLAY_MIN, score, detail={"gameplay": gd})
        if not rd.gameplay:
            return rd
        rd.elixir, rd.elixir_confidence, rd.detail["elixir"] = read_elixir(img, vp)
        for i, r in enumerate(slot_rects(vp)):
            crop = _crop(img, r)
            if _blue(crop).mean() > 0.6:  # the empty placeholder right after a card was played
                rd.slots.append(SlotReading(i, r, None, 0.0, False, [{"card": "(empty slot)"}]))
                continue
            card, conf, cands = self.matcher.match(_crop(img, pad_rect(r, SLOT_PAD)), pad=SLOT_PAD)
            rd.slots.append(SlotReading(i, r, card, conf, is_dimmed(crop), cands))
        nr = next_rect(vp)
        ncrop = _crop(img, nr)
        if ncrop.size and _blue(ncrop).mean() < 0.6:
            card, conf, cands = self.matcher.match(_crop(img, pad_rect(nr, SLOT_PAD)), pad=SLOT_PAD)
            rd.next_card = SlotReading(-1, nr, card, conf, False, cands)
        rd.arena = arena_rect(vp)
        return rd


# --------------------------------------------------------------------------- arena positions
def original_landmarks():
    """Arena landmarks of the real game as fractions of the arena rectangle, measured on the
    user's Training Camp frames (fixed layout: the game keeps its aspect ratio)."""
    from ..vision.calibration import Landmarks

    return Landmarks(river_top=0.508, river_bottom=0.547, bridge_left_u=0.197, bridge_right_u=0.798, towers={
        "enemy_king": [0.497, 0.080, 0.160, 0.160], "enemy_left": [0.197, 0.190, 0.139, 0.117],
        "enemy_right": [0.798, 0.190, 0.139, 0.117], "player_left": [0.197, 0.759, 0.139, 0.117],
        "player_right": [0.798, 0.759, 0.139, 0.117], "player_king": [0.497, 0.912, 0.160, 0.160]})


def map_positions(arena: Rect, origin: tuple[int, int] = (0, 0)) -> dict[str, dict]:
    from ..vision.coordinate_mapper import POSITION_SIDES, CoordinateMapper, MappedPosition, position_uv

    lm = original_landmarks()
    out = {}
    for name, side in POSITION_SIDES.items():
        u, v = position_uv(name, lm)
        x, y = CoordinateMapper.to_pixels(arena, u, v)
        out[name] = MappedPosition(name, side, u, v, x, y, x + origin[0], y + origin[1]).to_dict()
    return out
