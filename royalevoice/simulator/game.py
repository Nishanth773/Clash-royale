"""Simulator state: deck rotation, elixir, start/stop, human card plays.

There is no automation here. Cards are played only by a person using the
keyboard or mouse in the simulator window (or by tests).
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from ..config import load_catalog
from .cards import CardSpec, Deck
from .config import SimulatorConfig
from .elixir import ElixirModel


@dataclass
class Deployment:
    card: str
    x: float  # logical coordinates
    y: float
    at: float


@dataclass
class SimulatorGame:
    config: SimulatorConfig = field(default_factory=SimulatorConfig)

    def __post_init__(self) -> None:
        cat = load_catalog()
        self.config.validate(cat.cards)
        self._specs = [CardSpec(n, cat.cards[n].elixir, cat.cards[n].kind) for n in self.config.deck]
        self.reset()

    def reset(self) -> None:
        self.deck = Deck(self._specs, self.config.seed)
        self.elixir = ElixirModel(self.config.start_elixir, self.config.max_elixir, self.config.elixir_per_second)
        self.running = self.config.start_running
        self.selected: Optional[int] = None
        self.deployments: list[Deployment] = []
        self.clock = 0.0
        self.message = "reset"

    # ---- time ----
    def tick(self, dt: float) -> None:
        if not self.running:
            return
        self.clock += dt
        self.elixir.tick(dt)
        self.deployments = [d for d in self.deployments if self.clock - d.at < 2.0]

    def toggle_running(self) -> None:
        self.running = not self.running
        self.message = "started" if self.running else "stopped"

    # ---- human input ----
    def select(self, slot: int) -> None:
        if not 0 <= slot < 4:
            return
        self.selected = None if self.selected == slot else slot

    def can_play(self, slot: int) -> bool:
        return self.running and self.elixir.can_afford(self.deck.hand[slot].elixir)

    def play(self, slot: int, x: float = 225, y: float = 450) -> Optional[CardSpec]:
        """Play the card in ``slot`` at logical (x, y). Returns None if not possible."""
        if not 0 <= slot < 4 or not self.can_play(slot):
            self.message = "not enough elixir" if self.running else "simulator stopped"
            return None
        card = self.deck.hand[slot]
        self.elixir.spend(card.elixir)
        self.deck.play(slot)
        self.deployments.append(Deployment(card.name, x, y, self.clock))
        self.selected = None
        self.message = f"played {card.name}"
        return card

    # ---- ground truth (for evaluation only; vision never reads this) ----
    def ground_truth(self) -> dict:
        return {
            "hand": [c.name for c in self.deck.hand],
            "next": self.deck.next_card.name,
            "elixir": round(self.elixir.value, 3),
            "running": self.running,
            "selected": self.selected,
            "time": time.time(),
        }
