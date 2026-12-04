"""Elixir model: continuous regeneration up to a cap."""

from __future__ import annotations


class ElixirModel:
    def __init__(self, start: float = 5.0, maximum: float = 10.0, per_second: float = 1 / 2.8) -> None:
        self.maximum = maximum
        self.per_second = per_second
        self.value = min(start, maximum)

    def tick(self, dt: float) -> None:
        self.value = min(self.maximum, self.value + dt * self.per_second)

    def can_afford(self, cost: float) -> bool:
        return self.value + 1e-9 >= cost

    def spend(self, cost: float) -> None:
        if not self.can_afford(cost):
            raise ValueError(f"not enough elixir: {self.value:.2f} < {cost}")
        self.value -= cost

    @property
    def whole(self) -> int:
        return int(self.value + 1e-9)
