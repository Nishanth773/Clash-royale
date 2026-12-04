"""Deck rotation and ORIGINAL placeholder card illustrations.

Every card face is generated from code: a colour derived from the card
name, a simple glyph for its type, big initials, the name and its elixir
cost. No artwork from any commercial game is used.
"""

from __future__ import annotations

import colorsys
import hashlib
import random
from dataclasses import dataclass
from typing import Optional

import pygame

from .config import CARD_FRAME, ELIXIR, WHITE


@dataclass(frozen=True)
class CardSpec:
    name: str
    elixir: int
    kind: str  # troop | spell | building


class Deck:
    """8 cards: 4 in hand, 4 waiting. A played card goes to the back of the queue."""

    def __init__(self, cards: list[CardSpec], seed: Optional[int] = None) -> None:
        if len(cards) != 8:
            raise ValueError("a deck has 8 cards")
        order = list(cards)
        random.Random(seed).shuffle(order)
        self.hand: list[CardSpec] = order[:4]
        self.queue: list[CardSpec] = order[4:]
        self.plays = 0

    @property
    def next_card(self) -> CardSpec:
        return self.queue[0]

    def play(self, slot: int) -> CardSpec:
        if not 0 <= slot < 4:
            raise IndexError(f"slot {slot} out of range")
        card = self.hand[slot]
        self.hand[slot] = self.queue.pop(0)
        self.queue.append(card)
        self.plays += 1
        return card


def _hash(name: str) -> int:
    return int(hashlib.md5(name.encode()).hexdigest(), 16)


def _style_index(name: str) -> int:
    """Stable per-card index used to give every card a DIFFERENT colour/pattern combination
    (a pure hash can give two cards near-identical art)."""
    from ..config import load_catalog

    names = sorted(load_catalog().cards)
    return names.index(name) if name in names else _hash(name) % 997


def card_colour(name: str) -> tuple[int, int, int]:
    i = _style_index(name)
    h = (i * 0.61803398875) % 1.0  # golden-ratio steps spread hues evenly
    r, g, b = colorsys.hsv_to_rgb(h, 0.55, 0.85)
    return int(r * 255), int(g * 255), int(b * 255)


def card_colour2(name: str) -> tuple[int, int, int]:
    """Second colour: a contrasting hue and darker value."""
    i = _style_index(name)
    h = (i * 0.61803398875 + 0.38 + (i % 3) * 0.12) % 1.0
    r, g, b = colorsys.hsv_to_rgb(h, 0.70, 0.45 + (i % 2) * 0.2)
    return int(r * 255), int(g * 255), int(b * 255)


def _pattern(surf: "pygame.Surface", rect: "pygame.Rect", name: str) -> None:
    """Two-tone background pattern; kind and band count cycle with the card index
    so neighbouring hues never share a pattern."""
    i = _style_index(name)
    kind = i % 4
    n = 2 + (i // 4) % 3
    col = card_colour2(name)
    if kind == 0:  # horizontal bands
        for k in range(0, n * 2, 2):
            pygame.draw.rect(surf, col, (rect.left, rect.top + rect.height * k // (n * 2), rect.width, rect.height // (n * 2)))
    elif kind == 1:  # vertical bands
        for k in range(0, n * 2, 2):
            pygame.draw.rect(surf, col, (rect.left + rect.width * k // (n * 2), rect.top, rect.width // (n * 2), rect.height))
    elif kind == 2:  # checks
        for a in range(n):
            for b in range(n + 1):
                if (a + b) % 2 == 0:
                    pygame.draw.rect(surf, col, (rect.left + rect.width * a // n, rect.top + rect.height * b // (n + 1),
                                                 rect.width // n + 1, rect.height // (n + 1) + 1))
    else:  # diagonal half
        pygame.draw.polygon(surf, col, [rect.topleft, rect.topright, (rect.left, rect.bottom)] if n % 2 else
                            [rect.topright, rect.bottomright, rect.bottomleft])


def initials(name: str) -> str:
    words = [w for w in name.replace(".", "").replace("-", " ").split() if w.lower() != "the"]
    if len(words) == 1:
        return words[0][:2].upper()
    return (words[0][0] + words[1][0]).upper()


_FONTS: dict[int, pygame.font.Font] = {}


def font(size: int) -> pygame.font.Font:
    size = max(6, int(size))
    if not pygame.font.get_init():
        pygame.font.init()
        _FONTS.clear()
    if not _FONTS:
        # after pygame.quit() cached Font objects are dead (using them crashes): drop them
        pygame.register_quit(_FONTS.clear)
    if size not in _FONTS:
        _FONTS[size] = pygame.font.Font(None, size)  # Pygame's bundled free font
    return _FONTS[size]


def _blit_centered(surf, text, size, colour, center, max_w=None):
    img = font(size).render(text, True, colour)
    if max_w and img.get_width() > max_w:
        scale = max_w / img.get_width()
        img = pygame.transform.smoothscale(img, (max(1, int(img.get_width() * scale)), max(1, int(img.get_height() * scale))))
    surf.blit(img, img.get_rect(center=center))


def draw_card_face(card: CardSpec, w: int, h: int) -> pygame.Surface:
    """Card face at any pixel size; proportions are resolution independent."""
    s = pygame.Surface((w, h))
    s.fill(CARD_FRAME)
    pad = max(2, round(w * 0.06))
    inner = pygame.Rect(pad, pad, w - 2 * pad, h - 2 * pad)
    base = card_colour(card.name)
    pygame.draw.rect(s, base, inner)
    _pattern(s, inner, card.name)
    dark = tuple(int(c * 0.55) for c in base)
    cx, cy = inner.centerx, inner.top + inner.height * 0.40
    r = inner.width * 0.30
    if card.kind == "spell":  # star
        import math

        pts = []
        for i in range(10):
            ang = -math.pi / 2 + i * math.pi / 5
            rr = r if i % 2 == 0 else r * 0.45
            pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
        pygame.draw.polygon(s, dark, pts)
    elif card.kind == "building":  # tower block
        pygame.draw.rect(s, dark, pygame.Rect(cx - r * 0.8, cy - r, r * 1.6, r * 2))
    else:  # shield
        pts = [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r * 0.2), (cx, cy + r * 1.1), (cx - r, cy + r * 0.2)]
        pygame.draw.polygon(s, dark, pts)
    _blit_centered(s, initials(card.name), h * 0.30, WHITE, (cx, cy))
    # name strip
    strip = pygame.Rect(inner.left, inner.bottom - inner.height * 0.24, inner.width, inner.height * 0.24)
    pygame.draw.rect(s, (25, 25, 30), strip)
    _blit_centered(s, card.name.upper(), h * 0.15, WHITE, strip.center, max_w=strip.width - 2)
    # elixir cost drop
    rad = max(4, round(w * 0.14))
    c = (inner.left + rad - 1, inner.top + rad - 1)
    pygame.draw.circle(s, ELIXIR, c, rad)
    _blit_centered(s, str(card.elixir), rad * 1.8, WHITE, c)
    return s
