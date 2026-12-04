"""Text normalisation shared by the alias store and the parser.

Turns raw recogniser output ("Drop the Mini P.E.K.K.A. on the right-bridge!")
into lowercase, punctuation-light text ("drop the mini pekka on the right bridge ,")
where clause boundaries survive as standalone " , " tokens.
"""

from __future__ import annotations

import re

_PEKKA = re.compile(r"p\s*\.?\s*e\s*\.?\s*k\s*\.?\s*k\s*\.?\s*a\b\.?", re.IGNORECASE)
_POSSESSIVE = re.compile(r"(\w)'s\b")
_APOSTROPHE = re.compile(r"(\w)'(\w)")
_BOUNDARY = re.compile(r"[,.;:!?]+")
_JUNK = re.compile(r"[^a-z0-9 ,]+")
_SPACES = re.compile(r"\s+")

# Phrase-level rewrites applied after lowercasing. Order matters.
_REWRITES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\bright (now|away)\b"), r"\1"),  # "right now" is not a position
    (re.compile(r"\b(all right|alright)\b"), " "),
    (re.compile(r"\b(write|rite|wright)(?= (bridge|tower|side|lane|corner|back))"), "right"),
    (re.compile(r"\b(lift|lef)(?= (bridge|tower|side|lane|corner|back))"), "left"),
    (re.compile(r"\bcenter\b|\bcentre\b"), "center"),
    (re.compile(r"\bin the middle\b"), "middle"),
    (re.compile(r"\bun ?pause\b"), "unpause"),
    (re.compile(r"\bnever mind\b"), "nevermind"),
    (re.compile(r"\bx bow\b|\bx-bow\b"), "x bow"),
]


def normalize(text: str) -> str:
    """Lowercase, unify card spellings, keep clause boundaries as ' , '."""
    t = text.strip()
    t = _PEKKA.sub(" pekka ", t)
    t = t.lower()
    t = t.replace("-", " ").replace("’", "'")
    t = _POSSESSIVE.sub(r"\1", t)
    t = _APOSTROPHE.sub(r"\1\2", t)  # don't -> dont
    t = _BOUNDARY.sub(" , ", t)
    t = _JUNK.sub(" ", t)
    t = _SPACES.sub(" ", t).strip()
    for pat, repl in _REWRITES:
        t = pat.sub(repl, t)
    t = _SPACES.sub(" ", t).strip()
    # trim leading/trailing commas
    t = re.sub(r"^(, )+|( ,)+$", "", t).strip()
    return t


def normalize_phrase(text: str) -> str:
    """Normalise an alias/synonym (no clause boundaries)."""
    return normalize(text).replace(",", " ").strip().replace("  ", " ")
