"""Small geometry types shared by the vision modules."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Optional


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @property
    def center(self) -> tuple[float, float]:
        return self.x + self.w / 2, self.y + self.h / 2

    @property
    def area(self) -> int:
        return self.w * self.h

    def shrink(self, px: int) -> "Rect":
        return Rect(self.x + px, self.y + px, max(1, self.w - 2 * px), max(1, self.h - 2 * px))

    def clip(self, width: int, height: int) -> "Rect":
        x0, y0 = max(0, self.x), max(0, self.y)
        x1, y1 = min(width, self.right), min(height, self.bottom)
        return Rect(x0, y0, max(0, x1 - x0), max(0, y1 - y0))

    def crop(self, img):
        r = self.clip(img.shape[1], img.shape[0])
        return img[r.y : r.bottom, r.x : r.right]

    def offset(self, dx: int, dy: int) -> "Rect":
        return Rect(self.x + dx, self.y + dy, self.w, self.h)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: Optional[dict]) -> Optional["Rect"]:
        return Rect(int(d["x"]), int(d["y"]), int(d["w"]), int(d["h"])) if d else None


@dataclass(frozen=True)
class Point:
    x: float
    y: float

    def to_dict(self) -> dict:
        return {"x": round(self.x, 1), "y": round(self.y, 1)}
