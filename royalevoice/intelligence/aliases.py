"""Configurable card alias system.

Built-in aliases and common mis-hearings come from config/cards.json.
User aliases ("skarm" -> "Skeleton Army") are stored in a separate JSON
file in the user folder and can be added, edited and removed at runtime.
"""

from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from ..config.catalog import Catalog
from .normalizer import normalize_phrase


class AliasError(ValueError):
    pass


@dataclass(frozen=True)
class AliasEntry:
    phrase: str  # normalised
    card: str  # canonical card name
    source: str  # "name" | "alias" | "pronunciation" | "user"


class AliasStore:
    def __init__(self, catalog: Catalog, user_path: Optional[Path] = None) -> None:
        self.catalog = catalog
        self.user_path = Path(user_path) if user_path else None
        self._lock = threading.RLock()
        self._builtin: dict[str, AliasEntry] = {}
        self._user: dict[str, AliasEntry] = {}
        self._version = 0
        self._build_builtin()
        if self.user_path and self.user_path.exists():
            self._load_user()

    # ----- building -----
    def _add_builtin(self, phrase: str, card: str, source: str) -> None:
        key = normalize_phrase(phrase)
        if not key:
            return
        existing = self._builtin.get(key)
        if existing and existing.card != card:
            raise AliasError(
                f"built-in alias '{key}' maps to both {existing.card} and {card}; fix cards.json"
            )
        if not existing or source == "name":
            self._builtin[key] = AliasEntry(key, card, source)

    def _build_builtin(self) -> None:
        for card in self.catalog.cards.values():
            self._add_builtin(card.name, card.name, "name")
            for a in card.aliases:
                self._add_builtin(a, card.name, "alias")
            for p in card.pronunciations:
                self._add_builtin(p, card.name, "pronunciation")

    def _load_user(self) -> None:
        assert self.user_path is not None
        try:
            with open(self.user_path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            raise AliasError(f"cannot read user aliases {self.user_path}: {e}") from e
        for phrase, card in (data.get("aliases") or {}).items():
            # Skip (don't crash on) entries pointing at removed cards.
            if card in self.catalog.cards:
                key = normalize_phrase(phrase)
                if key:
                    self._user[key] = AliasEntry(key, card, "user")
        self._version += 1

    def _save_user(self) -> None:
        if not self.user_path:
            return
        self.user_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.user_path.with_suffix(".tmp")
        data = {"aliases": {k: e.card for k, e in sorted(self._user.items())}}
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        tmp.replace(self.user_path)

    # ----- queries -----
    @property
    def version(self) -> int:
        """Bumps on every change so the parser can rebuild its index."""
        return self._version

    def canonical_card(self, name: str) -> Optional[str]:
        """Accepts a canonical name case-insensitively or any alias."""
        for c in self.catalog.cards:
            if c.lower() == name.strip().lower():
                return c
        return self.resolve(name)

    def resolve(self, phrase: str) -> Optional[str]:
        key = normalize_phrase(phrase)
        with self._lock:
            e = self._user.get(key) or self._builtin.get(key)
            return e.card if e else None

    def entries(self) -> list[AliasEntry]:
        """All phrases. User aliases override built-ins with the same phrase."""
        with self._lock:
            merged = dict(self._builtin)
            merged.update(self._user)
            return list(merged.values())

    def user_aliases(self) -> dict[str, str]:
        with self._lock:
            return {k: e.card for k, e in sorted(self._user.items())}

    # ----- edits -----
    def add(self, phrase: str, card: str, overwrite: bool = False) -> AliasEntry:
        canonical = self.canonical_card(card)
        if canonical is None:
            raise AliasError(f"unknown card '{card}'")
        key = normalize_phrase(phrase)
        if not key:
            raise AliasError("alias is empty")
        with self._lock:
            builtin = self._builtin.get(key)
            if builtin and builtin.card != canonical and not overwrite:
                raise AliasError(
                    f"'{key}' already means {builtin.card}; pass overwrite=True to remap it"
                )
            user = self._user.get(key)
            if user and user.card != canonical and not overwrite:
                raise AliasError(f"'{key}' is already your alias for {user.card}; use edit")
            entry = AliasEntry(key, canonical, "user")
            self._user[key] = entry
            self._version += 1
            self._save_user()
            return entry

    def edit(self, phrase: str, card: str) -> AliasEntry:
        key = normalize_phrase(phrase)
        with self._lock:
            if key not in self._user:
                raise AliasError(f"'{key}' is not one of your aliases")
        return self.add(phrase, card, overwrite=True)

    def remove(self, phrase: str) -> None:
        key = normalize_phrase(phrase)
        with self._lock:
            if key not in self._user:
                raise AliasError(f"'{key}' is not one of your aliases (built-ins can't be removed)")
            del self._user[key]
            self._version += 1
            self._save_user()
