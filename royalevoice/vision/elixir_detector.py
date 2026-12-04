"""Visual elixir reading: bar fill fraction + the number, cross-checked.

- Bar: for every pixel column inside the bar, is it elixir-coloured? The
  fill ends at the rightmost run of filled columns; value = fraction x 10.
  Partially filled segments give fractional values (e.g. 6.4).
- Number: the white digits in the purple circle, matched against digit
  templates (0-10).
Both are independent readings of the same pixels-on-screen quantity; when
they agree the confidence is high, when they don't it is reported low.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from .config import hsv_mask, load_vision_config
from .geometry import Rect

DIGIT_DIR = Path(__file__).resolve().parents[1] / "assets" / "digits"
DIGIT_SIZE = (40, 32)  # w, h


@dataclass
class ElixirReading:
    value: Optional[float]  # best estimate, 0..10 (None = not readable)
    bar_value: Optional[float]
    digit_value: Optional[int]
    digit_score: float
    bar_consistency: float  # 0..1 how cleanly filled-left / empty-right the bar looks
    confidence: float
    agree: bool
    issues: list[str] = field(default_factory=list)
    detect_ms: float = 0.0

    def to_dict(self) -> dict:
        r = lambda v: None if v is None else round(v, 2)  # noqa: E731
        return {"value": r(self.value), "bar_value": r(self.bar_value), "digit_value": self.digit_value,
                "digit_score": round(self.digit_score, 3), "confidence": round(self.confidence, 3),
                "agree": self.agree, "issues": list(self.issues)}


def generate_digit_templates(folder: Path = DIGIT_DIR) -> int:
    """Digits rendered with Pygame's bundled font (the same free font the simulator uses)."""
    import os

    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame

    pygame.font.init()
    f = pygame.font.Font(None, 120)
    folder.mkdir(parents=True, exist_ok=True)
    for v in range(11):
        img = f.render(str(v), True, (255, 255, 255), (0, 0, 0))
        arr = np.transpose(pygame.surfarray.array3d(img), (1, 0, 2))[:, :, 0]
        ys, xs = np.where(arr > 128)
        crop = arr[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
        cv2.imwrite(str(folder / f"{v}.png"), crop)
    (folder / "index.json").write_text(json.dumps({"note": "white-on-black digit glyphs, tight crop", "values": list(range(11))}))
    return 11


class ElixirDetector:
    def __init__(self, cfg: Optional[dict] = None, digit_dir: Path = DIGIT_DIR) -> None:
        self.cfg = cfg or load_vision_config()
        self.max = float(self.cfg["elixir"]["max"])
        self.digits: dict[int, np.ndarray] = {}
        for p in sorted(Path(digit_dir).glob("*.png")):
            img = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)
            if img is not None:
                self.digits[int(p.stem)] = img

    # ---------------------------------------------------------------- bar
    def read_bar(self, image: np.ndarray, bar: Rect) -> tuple[Optional[float], float]:
        crop = bar.crop(image)
        if crop.size == 0:
            return None, 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        mask = hsv_mask(hsv, "elixir", self.cfg) > 0
        # ignore the top/bottom 20 % (outline anti-aliasing)
        h = mask.shape[0]
        cols = mask[int(h * 0.2) : max(int(h * 0.8), int(h * 0.2) + 1)].mean(axis=0) > 0.5
        n = cols.size
        if not cols.any():
            return 0.0, 1.0 if mask.mean() < 0.02 else 0.5
        right = int(np.where(cols)[0].max()) + 1
        # thin divider lines inside the fill are expected; count gaps wider than 2 % as errors
        left_part = cols[:right]
        consistency = float(left_part.mean()) * (1.0 - float(cols[right:].mean()) if right < n else 1.0)
        consistency = min(1.0, consistency / 0.9)
        return right / n * self.max, consistency

    # ------------------------------------------------------------- digits
    def read_digits(self, image: np.ndarray, rect: Rect) -> tuple[Optional[int], float]:
        if not self.digits:
            return None, 0.0
        crop = rect.crop(image)
        if crop.size == 0:
            return None, 0.0
        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        white = hsv_mask(hsv, "white", self.cfg)
        ys, xs = np.where(white > 0)
        if ys.size < 5:
            return None, 0.0
        glyph = white[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]
        best, best_s, second = None, -1.0, -1.0
        for v, t in self.digits.items():
            # aspect ratio must be plausible ("1" vs "10" differ mostly here)
            ar_g, ar_t = glyph.shape[1] / glyph.shape[0], t.shape[1] / t.shape[0]
            if not 0.6 < ar_g / ar_t < 1.6:
                continue
            a = cv2.resize(glyph, DIGIT_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)
            b = cv2.resize(t, DIGIT_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32)
            a -= a.mean()
            b -= b.mean()
            s = float((a * b).sum() / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-6))
            if s > best_s:
                best, best_s, second = v, s, best_s
            elif s > second:
                second = s
        if best is None:
            return None, 0.0
        score = best_s * min(1.0, max(0.0, (best_s - second) / 0.1)) if second > -1 else best_s
        return best, max(0.0, score)

    # --------------------------------------------------------------- both
    def detect(self, image: np.ndarray, bar: Optional[Rect], number: Optional[Rect]) -> ElixirReading:
        t0 = time.perf_counter()
        issues = []
        bar_v, cons = (self.read_bar(image, bar) if bar is not None else (None, 0.0))
        dig, dscore = (self.read_digits(image, number) if number is not None else (None, 0.0))
        if bar is None:
            issues.append("elixir bar not located")
        if number is None:
            issues.append("elixir number not located")
        agree = False
        if bar_v is not None and dig is not None:
            # number shows whole elixir; bar may be up to 1 above it (partial segment)
            agree = bool(dig - 0.25 <= bar_v <= dig + 1.25)
            if agree:
                value = float(np.clip(bar_v, dig, dig + 0.999))
                # two independent readings agree: the bar (precise) carries most weight
                conf = min(1.0, 0.6 * cons + 0.4 * dscore)
            else:
                value = bar_v
                conf = 0.25 * min(cons, dscore)
                issues.append(f"bar says {bar_v:.1f} but number says {dig}")
        elif bar_v is not None:
            value, conf = bar_v, 0.6 * cons
        elif dig is not None:
            value, conf = float(dig), 0.6 * dscore
        else:
            value, conf = None, 0.0
        return ElixirReading(value, bar_v, dig, dscore, cons, float(conf), agree, issues, (time.perf_counter() - t0) * 1000)
