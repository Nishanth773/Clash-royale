"""Four-card recognition by normalised cross-correlation against templates.

Each slot crop is resized to the template size, the outer border is
ignored (a selection highlight or dimming frame must not matter), and the
zero-mean / unit-norm grey images are compared with a dot product. NCC is
invariant to brightness and contrast, so cards the player can't afford
(drawn darker) are still recognised; that darkening is reported separately.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

import cv2
import numpy as np

from .card_templates import TemplateLibrary
from .config import load_vision_config
from .geometry import Rect

BORDER = 0.10  # fraction of width/height ignored on each side
COMPARE_SIZE = (68, 87)
STRIP_SIZE = (96, 20)
INITIALS_SIZE = (48, 28)


@dataclass
class CardMatch:
    card: Optional[str]  # None = not recognised confidently
    score: float  # NCC of the best template, -1..1
    margin: float  # best - second best
    confidence: float  # 0..1
    candidates: list[tuple[str, float]] = field(default_factory=list)  # top 3
    dimmed: bool = False  # drawn darker than its template (looks unaffordable)
    rect: Optional[Rect] = None

    def to_dict(self) -> dict:
        return {
            "card": self.card,
            "confidence": round(self.confidence, 3),
            "score": round(self.score, 3),
            "margin": round(self.margin, 3),
            "candidates": [[c, round(s, 3)] for c, s in self.candidates],
            "dimmed": self.dimmed,
            "rect": self.rect.to_dict() if self.rect else None,
        }


@dataclass
class HandDetection:
    slots: list[CardMatch]
    next_card: Optional[CardMatch]
    detect_ms: float

    @property
    def names(self) -> list[Optional[str]]:
        return [m.card for m in self.slots]


class CardRecognizer:
    def __init__(self, library: Optional[TemplateLibrary] = None, cfg: Optional[dict] = None) -> None:
        self.library = library or TemplateLibrary()
        cm = (cfg or load_vision_config())["card_match"]
        self.min_score = cm["min_score"]
        self.min_margin = cm["min_margin"]
        self.tiebreak_margin = cm.get("tiebreak_margin", 0.06)
        self.refresh()

    def refresh(self) -> None:
        self.names = sorted(self.library.images)
        if not self.names:
            self._mat = np.zeros((0, 1), np.float32)
            self._bright = np.zeros(0, np.float32)
            return
        vecs, bright = [], []
        for n in self.names:
            v, b = self._prep(self.library.images[n])
            vecs.append(v)
            bright.append(b)
        self._mat = np.stack(vecs)
        self._bright = np.array(bright, np.float32)
        self._strips = np.stack([self._strip(self.library.images[n]) for n in self.names])

    @staticmethod
    def _prep(img: np.ndarray) -> tuple[np.ndarray, float]:
        """Colour NCC vector: each BGR channel zero-mean/unit-norm, inner 80 %
        of the card at 68x87 px, lightly blurred so rendering differences between
        sizes (anti-aliasing, 1 px offsets) don't matter. Chosen by measuring
        all 47 cards at 4 resolutions (docs/PHASE2_REPORT.md)."""
        bx, by = int(round(img.shape[1] * BORDER)), int(round(img.shape[0] * BORDER))
        inner = img[by : img.shape[0] - by, bx : img.shape[1] - bx]
        small = cv2.resize(inner, COMPARE_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)
        small = cv2.GaussianBlur(small, (0, 0), 1.0)
        bright = float(small.mean())
        parts = []
        for c in range(3):
            ch = small[:, :, c] - small[:, :, c].mean()
            n = float(np.linalg.norm(ch))
            parts.append((ch / n if n > 1e-6 else ch).ravel() / np.sqrt(3))
        return np.concatenate(parts), bright

    @staticmethod
    def _strip(img: np.ndarray) -> np.ndarray:
        """Grey, sharper views of the printed text: the big initials (readable even on
        the small NEXT preview) and the name strip, each normalised, concatenated."""
        h, w = img.shape[:2]
        parts = []
        for (y0, y1, x0, x1), size in (((0.22, 0.58, 0.18, 0.82), INITIALS_SIZE), ((0.70, 0.92, 0.08, 0.92), STRIP_SIZE)):
            s = img[int(h * y0) : int(h * y1), int(w * x0) : int(w * x1)]
            g = cv2.resize(cv2.cvtColor(s, cv2.COLOR_BGR2GRAY), size, interpolation=cv2.INTER_AREA).astype(np.float32)
            g = cv2.GaussianBlur(g, (0, 0), 0.7)
            g -= g.mean()
            n = float(np.linalg.norm(g))
            parts.append((g / n if n > 1e-6 else g).ravel() / np.sqrt(2))
        return np.concatenate(parts)

    def recognize(self, crop: np.ndarray, rect: Optional[Rect] = None) -> CardMatch:
        if crop.size == 0 or not self.names:
            return CardMatch(None, 0.0, 0.0, 0.0, rect=rect)
        v, bright = self._prep(crop)
        scores = np.einsum("ij,j->i", self._mat, v)  # no BLAS threads: avoids busy-wait CPU burn
        order = np.argsort(scores)[::-1]
        best, second = float(scores[order[0]]), float(scores[order[1]]) if len(order) > 1 else -1.0
        margin = best - second
        if margin < self.tiebreak_margin and len(order) > 1:
            # Close call between similar-looking cards: compare the printed initials and
            # name in sharper detail and re-rank the top 3 by the combined score.
            top = order[:3]
            strip = self._strip(crop)
            combined = [(0.5 * float(scores[i]) + 0.5 * float(np.dot(self._strips[i], strip)), i) for i in top]
            combined.sort(reverse=True)
            order = np.array([i for _, i in combined] + [i for i in order if i not in top])
            best, second = combined[0][0], combined[1][0]
            margin = best - second
        name = self.names[order[0]]
        # confidence: how far above the acceptance bar the match is, scaled by distinctiveness
        conf = float(np.clip((best - 0.6) / 0.35, 0, 1) * np.clip(margin / 0.06, 0, 1))
        ok = best >= self.min_score and margin >= self.min_margin
        dimmed = bool(bright < self._bright[order[0]] * 0.8)
        cands = [(self.names[i], float(scores[i])) for i in order[:3]]
        return CardMatch(name if ok else None, best, margin, conf if ok else min(conf, 0.3), cands, dimmed, rect)

    def recognize_hand(self, image: np.ndarray, slots: list[Rect], next_slot: Optional[Rect] = None) -> HandDetection:
        t0 = time.perf_counter()
        matches = [self.recognize(r.crop(image), r) for r in slots]
        nxt = self.recognize(next_slot.crop(image), next_slot) if next_slot is not None else None
        return HandDetection(matches, nxt, (time.perf_counter() - t0) * 1000)
