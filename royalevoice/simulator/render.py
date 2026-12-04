"""Draws the simulator at any window size (letterboxed 9:16 logical screen)."""

from __future__ import annotations

import pygame

from . import config as C
from .cards import CardSpec, draw_card_face, font, initials
from .game import SimulatorGame


class Renderer:
    def __init__(self) -> None:
        self._face_cache: dict[tuple[str, int, int], pygame.Surface] = {}

    @staticmethod
    def viewport(size: tuple[int, int]) -> tuple[float, int, int]:
        """scale, x offset, y offset of the logical screen inside the window."""
        w, h = size
        s = min(w / C.LOGICAL_W, h / C.LOGICAL_H)
        return s, int((w - C.LOGICAL_W * s) / 2), int((h - C.LOGICAL_H * s) / 2)

    def to_logical(self, size, px: int, py: int) -> tuple[float, float]:
        s, ox, oy = self.viewport(size)
        return (px - ox) / s, (py - oy) / s

    def _rect(self, r, s, ox, oy) -> pygame.Rect:
        x, y, w, h = r
        return pygame.Rect(round(ox + x * s), round(oy + y * s), max(1, round(w * s)), max(1, round(h * s)))

    def _face(self, card: CardSpec, w: int, h: int) -> pygame.Surface:
        key = (card.name, w, h)
        if key not in self._face_cache:
            if len(self._face_cache) > 200:
                self._face_cache.clear()
            self._face_cache[key] = draw_card_face(card, w, h)
        return self._face_cache[key]

    def draw(self, surf: pygame.Surface, game: SimulatorGame) -> None:
        size = surf.get_size()
        s, ox, oy = self.viewport(size)
        R = lambda r: self._rect(r, s, ox, oy)  # noqa: E731
        surf.fill(C.BG)

        # top bar
        tb = R(C.TOP_BAR)
        pygame.draw.rect(surf, C.TOPBAR, tb)
        label = font(16 * s).render("TRAINING SIMULATOR - not Clash Royale", True, (200, 200, 210))
        surf.blit(label, label.get_rect(center=tb.center))

        # arena border + checkered grass
        arena = R(C.ARENA)
        pygame.draw.rect(surf, C.BORDER, R((0, 40, 450, 560)))
        tile = 35
        ax, ay, aw, ah = C.ARENA
        for j in range(ah // tile):
            for i in range(aw // tile):
                col = C.GRASS_A if (i + j) % 2 == 0 else C.GRASS_B
                pygame.draw.rect(surf, col, R((ax + i * tile, ay + j * tile, tile, tile)))
        pygame.draw.rect(surf, C.RIVER, R(C.RIVER_RECT))
        for b in C.BRIDGES:
            rb = R(b)
            pygame.draw.rect(surf, C.BRIDGE, rb)
            for k in range(1, 4):  # planks
                yy = rb.top + rb.height * k // 4
                pygame.draw.line(surf, C.BRIDGE_DARK, (rb.left, yy), (rb.right - 1, yy), max(1, round(s)))
        for name, (cx, cy, w, h, side) in C.TOWERS.items():
            col, dark = (C.ENEMY_TOWER, C.ENEMY_DARK) if side == "enemy" else (C.PLAYER_TOWER, C.PLAYER_DARK)
            r = R((cx - w / 2, cy - h / 2, w, h))
            pygame.draw.rect(surf, col, r)
            pygame.draw.rect(surf, dark, r, max(2, round(3 * s)))
            if "king" in name:
                pygame.draw.circle(surf, dark, r.center, max(3, round(10 * s)))

        # deployments (visual feedback of the player's own plays)
        for d in game.deployments:
            c = (round(ox + d.x * s), round(oy + d.y * s))
            pygame.draw.circle(surf, (245, 245, 245), c, max(4, round(12 * s)))
            img = font(14 * s).render(initials(d.card), True, (20, 20, 20))
            surf.blit(img, img.get_rect(center=c))

        if not game.running:
            veil = pygame.Surface(arena.size, pygame.SRCALPHA)
            veil.fill((20, 20, 30, 170))
            surf.blit(veil, arena.topleft)
            msg = font(28 * s).render("STOPPED - press SPACE", True, C.WHITE)
            surf.blit(msg, msg.get_rect(center=arena.center))

        # hand panel
        pygame.draw.rect(surf, C.PANEL, R(C.HAND_PANEL))
        nx = R(C.NEXT_SLOT)
        surf.blit(self._face(game.deck.next_card, nx.w, nx.h), nx.topleft)
        lab = font(12 * s).render("NEXT", True, (190, 190, 200))
        surf.blit(lab, lab.get_rect(midbottom=(nx.centerx, nx.top - max(1, round(2 * s)))))
        for i, slot in enumerate(C.CARD_SLOTS):
            r = R(slot)
            if game.selected == i:
                r = r.move(0, -round(6 * s))
            card = game.deck.hand[i]
            surf.blit(self._face(card, r.w, r.h), r.topleft)
            if not game.elixir.can_afford(card.elixir):
                dim = pygame.Surface(r.size, pygame.SRCALPHA)
                dim.fill((0, 0, 0, 110))
                surf.blit(dim, r.topleft)
            if game.selected == i:
                pygame.draw.rect(surf, C.SELECT, r, max(2, round(3 * s)))

        # elixir number + bar
        ex, ey, er = C.ELIXIR_NUMBER
        c = (round(ox + ex * s), round(oy + ey * s))
        pygame.draw.circle(surf, C.ELIXIR, c, max(4, round(er * s)))
        num = font(30 * s).render(str(game.elixir.whole), True, C.WHITE)
        surf.blit(num, num.get_rect(center=c))
        bar = R(C.ELIXIR_BAR)
        pygame.draw.rect(surf, C.BAR_BG, bar)
        frac = game.elixir.value / game.elixir.maximum
        fill = pygame.Rect(bar.left, bar.top, round(bar.width * frac), bar.height)
        if fill.width > 0:
            pygame.draw.rect(surf, C.ELIXIR, fill)
        for k in range(1, 10):
            xx = bar.left + bar.width * k // 10
            pygame.draw.line(surf, C.BAR_BG, (xx, bar.top), (xx, bar.bottom - 1), max(1, round(s)))
        pygame.draw.rect(surf, C.BAR_OUTLINE, bar.inflate(max(2, round(4 * s)), max(2, round(4 * s))), max(1, round(2 * s)))


def render_frame(game: SimulatorGame, size: tuple[int, int]):
    """Render offscreen and return an RGB numpy array (H, W, 3). Used by tests
    to produce 'prerecorded screenshots' and by the template generator."""
    import numpy as np

    if not pygame.font.get_init():
        pygame.font.init()  # no audio/display init: works headless
    surf = pygame.Surface(size)
    Renderer().draw(surf, game)
    return np.transpose(pygame.surfarray.array3d(surf), (1, 0, 2)).copy()
