"""Loads the card catalogue and arena position vocabulary from JSON."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

CONFIG_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True)
class CardInfo:
    name: str
    elixir: int
    kind: str  # troop | spell | building
    deploy_anywhere: bool = False
    aliases: tuple[str, ...] = ()
    pronunciations: tuple[str, ...] = ()


@dataclass(frozen=True)
class PositionInfo:
    name: str
    side: str  # own | bridge | enemy
    synonyms: tuple[str, ...] = ()


@dataclass
class Catalog:
    cards: dict[str, CardInfo] = field(default_factory=dict)
    positions: dict[str, PositionInfo] = field(default_factory=dict)
    ambiguous_positions: dict[str, tuple[str, ...]] = field(default_factory=dict)

    def card(self, name: str) -> Optional[CardInfo]:
        return self.cards.get(name)

    def position(self, name: str) -> Optional[PositionInfo]:
        return self.positions.get(name)

    def vocabulary(self) -> list[str]:
        """Canonical card names, used to bias speech recognition."""
        return sorted(self.cards)


def load_catalog(
    cards_path: Optional[Path] = None, positions_path: Optional[Path] = None
) -> Catalog:
    cards_path = Path(cards_path or CONFIG_DIR / "cards.json")
    positions_path = Path(positions_path or CONFIG_DIR / "positions.json")
    with open(cards_path, encoding="utf-8") as f:
        raw_cards = json.load(f)["cards"]
    with open(positions_path, encoding="utf-8") as f:
        raw_pos = json.load(f)

    cat = Catalog()
    for c in raw_cards:
        info = CardInfo(
            name=c["name"],
            elixir=int(c["elixir"]),
            kind=c["kind"],
            deploy_anywhere=bool(c.get("deploy_anywhere", False)),
            aliases=tuple(c.get("aliases", ())),
            pronunciations=tuple(c.get("pronunciations", ())),
        )
        if info.name in cat.cards:
            raise ValueError(f"duplicate card in catalogue: {info.name}")
        cat.cards[info.name] = info
    for p in raw_pos["positions"]:
        cat.positions[p["name"]] = PositionInfo(p["name"], p["side"], tuple(p.get("synonyms", ())))
    for phrase, cands in raw_pos.get("ambiguous", {}).items():
        if phrase.startswith("_"):
            continue
        cat.ambiguous_positions[phrase] = tuple(cands)
    return cat
