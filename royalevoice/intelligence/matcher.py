"""Finds card and position mentions in a token sequence.

Order of precedence (each step only sees tokens earlier steps left free):
1. exact phrase match (cards, positions, ambiguous positions), longest first;
2. partial match: a single distinctive word from a multi-word card name;
3. fuzzy match (RapidFuzz) for mis-recognised card names.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Optional

from rapidfuzz import fuzz

from ..config.catalog import Catalog
from .aliases import AliasStore
from .normalizer import normalize_phrase
from .vocabulary import CONTROL_WORDS, DEPLOY_VERBS, GENERIC_CARD_WORDS, STOPWORDS

FUZZY_ACCEPT = 0.72  # below this a window is not considered a card at all
FUZZY_TIE_MARGIN = 0.04  # two different cards this close -> ambiguous
PARTIAL_SCORE = 0.70  # single-word partial matches are always low confidence


@dataclass
class Mention:
    kind: str  # "card" | "position" | "ambiguous_position"
    start: int  # token index
    end: int  # exclusive
    value: Optional[str]  # canonical card / position name (None when ambiguous)
    score: float = 1.0
    candidates: list[str] = field(default_factory=list)
    text: str = ""
    method: str = "exact"  # exact | partial | fuzzy


class Matcher:
    def __init__(self, catalog: Catalog, aliases: AliasStore) -> None:
        self.catalog = catalog
        self.aliases = aliases
        self._built_version = -1
        self._rebuild()

    def _rebuild(self) -> None:
        index: dict[tuple[str, ...], tuple[str, str, tuple[str, ...]]] = {}
        # positions first, then cards: a card alias never shadows a position phrase.
        for p in self.catalog.positions.values():
            for syn in (p.name.replace("_", " "),) + p.synonyms:
                index[tuple(normalize_phrase(syn).split())] = ("position", p.name, ())
        for phrase, cands in self.catalog.ambiguous_positions.items():
            index.setdefault(tuple(normalize_phrase(phrase).split()), ("ambiguous_position", "", cands))
        self._card_phrases: list[tuple[str, str]] = []
        for e in self.aliases.entries():
            key = tuple(e.phrase.split())
            if key in index and index[key][0] != "card":
                continue
            index[key] = ("card", e.card, ())
            self._card_phrases.append((e.phrase, e.card))
        self._index = index
        self._max_len = max(len(k) for k in index)
        # word -> cards it appears in (for partial matching)
        partial: dict[str, set[str]] = {}
        for phrase, card in self._card_phrases:
            words = phrase.split()
            if len(words) < 2:
                continue
            for w in words:
                if len(w) >= 3 and w not in STOPWORDS and w not in DEPLOY_VERBS:
                    partial.setdefault(w, set()).add(card)
        for w in GENERIC_CARD_WORDS:
            partial.pop(w, None)
        self._partial = partial
        self._known_words = set(STOPWORDS) | set(DEPLOY_VERBS) | set(CONTROL_WORDS)
        for k, (kind, _, _) in index.items():
            if kind != "card":
                self._known_words.update(k)
        self._built_version = self.aliases.version

    def refresh(self) -> None:
        if self.aliases.version != self._built_version:
            self._rebuild()

    @property
    def known_words(self) -> set[str]:
        return self._known_words

    def find(self, tokens: list[str], taken: Optional[list[bool]] = None) -> list[Mention]:
        self.refresh()
        n = len(tokens)
        taken = list(taken) if taken else [False] * n
        mentions: list[Mention] = []

        # 1. exact, longest first, left to right
        for length in range(min(self._max_len, n), 0, -1):
            for i in range(0, n - length + 1):
                if any(taken[i : i + length]):
                    continue
                hit = self._index.get(tuple(tokens[i : i + length]))
                if not hit:
                    continue
                kind, value, cands = hit
                mentions.append(
                    Mention(kind, i, i + length, value or None, 1.0, list(cands), " ".join(tokens[i : i + length]))
                )
                for j in range(i, i + length):
                    taken[j] = True

        # 2. fuzzy multi-word windows ("goblin barel" before "goblin" goes partial)
        def fuzzy_pass(lengths: tuple[int, ...]) -> None:
            for length in lengths:
                for i in range(0, n - length + 1):
                    window = tokens[i : i + length]
                    if any(taken[i : i + length]):
                        continue
                    if window[0] in self._known_words or window[-1] in self._known_words:
                        continue
                    text = " ".join(window)
                    if len(text.replace(" ", "")) < 4:
                        continue
                    best = self._fuzzy(text)
                    if not best:
                        continue
                    (s1, c1), second = best
                    if s1 < FUZZY_ACCEPT:
                        continue
                    if second and second[1] != c1 and s1 - second[0] < FUZZY_TIE_MARGIN:
                        m = Mention("card", i, i + length, None, s1, sorted({c1, second[1]}), text, "fuzzy")
                    else:
                        m = Mention("card", i, i + length, c1, s1, [], text, "fuzzy")
                    mentions.append(m)
                    for j in range(i, i + length):
                        taken[j] = True

        fuzzy_pass((3, 2))

        # 3. partial single distinctive word ("goblin" -> 3 cards => ambiguous)
        for i, tok in enumerate(tokens):
            if taken[i] or tok not in self._partial or tok in self._known_words:
                continue
            cards = sorted(self._partial[tok])
            if len(cards) == 1:
                mentions.append(Mention("card", i, i + 1, cards[0], PARTIAL_SCORE, [], tok, "partial"))
            else:
                mentions.append(Mention("card", i, i + 1, None, PARTIAL_SCORE, cards, tok, "partial"))
            taken[i] = True

        # 4. fuzzy single words
        fuzzy_pass((1,))

        mentions.sort(key=lambda m: m.start)
        return mentions

    def _fuzzy(self, text: str) -> Optional[tuple[tuple[float, str], Optional[tuple[float, str]]]]:
        per_card: dict[str, float] = {}
        compact = text.replace(" ", "")
        for phrase, card in self._card_phrases:
            if len(phrase.replace(" ", "")) < 4:
                continue  # short aliases (fb, mk, rg) are exact-only
            s = max(fuzz.ratio(text, phrase), fuzz.ratio(compact, phrase.replace(" ", ""))) / 100.0
            if s > per_card.get(card, 0.0):
                per_card[card] = s
        if not per_card:
            return None
        ranked = sorted(((s, c) for c, s in per_card.items()), reverse=True)
        return ranked[0], (ranked[1] if len(ranked) > 1 else None)


def leftover_words(tokens: list[str], mentions: Iterable[Mention], known: set[str]) -> list[str]:
    covered = set()
    for m in mentions:
        covered.update(range(m.start, m.end))
    return [t for i, t in enumerate(tokens) if i not in covered and t not in known and t != ","]
