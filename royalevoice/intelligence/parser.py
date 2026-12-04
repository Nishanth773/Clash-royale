"""Offline rule-based intent parser.

Converts a transcript into structured commands:

    "Drop Valkyrie in the middle, then Fireball the right bridge."
    -> [deploy Valkyrie center, deploy Fireball right_bridge]

No network, no ML model: deterministic, sub-millisecond, and every
uncertainty is reported as an Issue so the validator can refuse it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Optional

from ..config.catalog import Catalog
from ..models import Action, Command, Issue, IssueCode, ParseResult
from .aliases import AliasStore
from .matcher import Matcher, Mention, leftover_words
from .normalizer import normalize, normalize_phrase
from .vocabulary import (
    CANCEL_PHRASES,
    CANCEL_SCOPE_ALL,
    CANCEL_SCOPE_LAST,
    CORRECTION_PREFIXES,
    CORRECTION_SUFFIXES,
    DEPLOY_VERBS,
    INLINE_CORRECTION_MARKERS,
    PAUSE_PHRASES,
    STOP_PHRASES,
    RESUME_PHRASES,
    SEPARATORS,
)

_CANCEL_WITH_CARD = frozenset({"cancel", "stop", "abort", "dont", "forget", "remove", "delete", "scrap", "skip"})


def _phrases(items) -> list[tuple[str, ...]]:
    out = sorted({tuple(normalize_phrase(p).split()) for p in items}, key=len, reverse=True)
    return [p for p in out if p]


_PAUSE = _phrases(PAUSE_PHRASES)
_STOP = _phrases(STOP_PHRASES)
_RESUME = _phrases(RESUME_PHRASES)
_CANCEL = _phrases(CANCEL_PHRASES)
_CORR_PREFIX = _phrases(CORRECTION_PREFIXES)
_INLINE_CORR = _phrases(INLINE_CORRECTION_MARKERS)
_INLINE_CANCEL = _phrases(("cancel", "scratch that", "nevermind", "forget it", "forget that", "undo", "abort", "cancel that", "cancel it"))
_SEPS = sorted(((tuple(s.split()), kind) for s, kind in SEPARATORS), key=lambda x: len(x[0]), reverse=True)


@dataclass
class Clause:
    tokens: list[str]
    connector: str = "start"  # how it joins the previous clause: start|comma|then|and|correction
    correction: bool = False
    marker: str = ""


@dataclass
class _Draft:
    command: Command
    connector: str
    explicit_card: bool = False
    explicit_position: bool = False
    ambiguous_position: list[str] = field(default_factory=list)


def _contains(tokens: list[str], phrase: tuple[str, ...]) -> int:
    n = len(phrase)
    for i in range(len(tokens) - n + 1):
        if tuple(tokens[i : i + n]) == phrase:
            return i
    return -1


def _starts_with(tokens: list[str], phrases) -> Optional[tuple[str, ...]]:
    for p in phrases:
        if tuple(tokens[: len(p)]) == p:
            return p
    return None


class IntentParser:
    def __init__(self, catalog: Catalog, aliases: AliasStore) -> None:
        self.catalog = catalog
        self.aliases = aliases
        self.matcher = Matcher(catalog, aliases)

    # ------------------------------------------------------------------ API
    def parse(self, text: str, asr_confidence: float = 1.0) -> ParseResult:
        t0 = time.perf_counter()
        norm = normalize(text)
        result = ParseResult(text=text, normalized=norm)
        drafts: list[_Draft] = []
        for clause in self._split(norm.split()):
            self._parse_clause(clause, drafts, result, asr_confidence)
        self._inherit_positions(drafts)
        result.commands = [d.command for d in drafts]
        for d in drafts:
            if d.command.action is Action.DEPLOY:
                self._attach_deploy_issues(d)
        if not result.commands and not any(i.code is IssueCode.NO_COMMAND for i in result.issues):
            result.issues.append(Issue(IssueCode.NO_COMMAND, f"no command understood in '{text.strip()}'"))
        result.parse_ms = (time.perf_counter() - t0) * 1000
        return result

    # ------------------------------------------------------------ splitting
    def _split(self, tokens: list[str]) -> list[Clause]:
        clauses: list[Clause] = []
        cur: list[str] = []
        connector = "start"
        correction = False
        marker = ""

        def flush(next_connector: str, next_correction: bool = False, next_marker: str = "") -> None:
            nonlocal cur, connector, correction, marker
            if cur:
                clauses.append(Clause(cur, connector, correction, marker))
                cur, connector, correction, marker = [], next_connector, next_correction, next_marker
            elif next_correction:
                # "no, wait, right bridge": markers accumulate until content arrives
                correction, connector = True, "correction"
                marker = f"{marker} {next_marker}".strip()
            elif not correction:
                connector = next_connector

        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok == ",":
                flush("comma")
                i += 1
                continue
            rest = tokens[i:]
            sep = next(((p, k) for p, k in _SEPS if tuple(rest[: len(p)]) == p), None)
            if sep:
                flush(sep[1])
                i += len(sep[0])
                continue
            # "hog left bridge cancel that": a cancel phrase starts its own clause
            if cur and _starts_with(rest, _INLINE_CANCEL):
                flush("comma")
                continue
            # A correction marker at a clause start, or inline ("left bridge no right bridge").
            corr = _starts_with(rest, _CORR_PREFIX if not cur else _INLINE_CORR)
            if corr and self._is_correction_marker(tokens, i, corr):
                flush("correction", True, " ".join(corr))
                i += len(corr)
                continue
            cur.append(tok)
            i += 1
        if cur:
            flush("end")
        elif correction and marker == "wait":
            clauses.append(Clause([], connector, True, marker))  # bare "wait" = pause
        for c in clauses:
            if c.tokens and c.tokens[-1] in CORRECTION_SUFFIXES:
                c.tokens = c.tokens[:-1]
                c.correction = True
                c.marker = c.marker or "instead"
        return clauses

    @staticmethod
    def _is_correction_marker(tokens: list[str], i: int, phrase: tuple[str, ...]) -> bool:
        # "make it" / "make that" only correct when followed by something.
        nxt = tokens[i + len(phrase) :]
        if phrase in (("make", "it"), ("make", "that"), ("rather",)) and not nxt:
            return False
        # "wait a second" is a pause, not a correction.
        if phrase == ("wait",) and nxt[:1] in (["a"], ["one"]):
            return False
        return True

    # --------------------------------------------------------- per clause
    def _parse_clause(self, clause: Clause, drafts: list[_Draft], result: ParseResult, asr: float) -> None:
        tokens = [t for t in clause.tokens if t]
        mentions = self.matcher.find(tokens) if tokens else []
        cards = [m for m in mentions if m.kind == "card"]
        positions = [m for m in mentions if m.kind in ("position", "ambiguous_position")]
        source = " ".join(tokens)

        if not tokens:
            if clause.correction and clause.marker == "wait":
                drafts.append(_Draft(Command(Action.PAUSE, source_text="wait", asr_confidence=asr), clause.connector))
            return

        control = self._control(tokens, cards, positions, asr, source)
        if control is not None:
            drafts.append(_Draft(control, clause.connector))
            return

        if clause.correction:
            self._apply_correction(clause, cards, positions, drafts, result, asr, source)
            return

        has_verb = any(t in DEPLOY_VERBS for t in tokens)
        if not cards:
            if not positions and not has_verb:
                return  # filler ("okay", "um")
            unknown = leftover_words(tokens, mentions, self.matcher.known_words)
            prev = drafts[-1] if drafts else None
            if (
                positions and not unknown and prev is not None
                and prev.command.action is Action.DEPLOY and prev.command.position is None
                and not prev.explicit_position
            ):
                # "Hog, left bridge" / "wizard, actually musketeer, in the middle"
                self._set_position(prev.command, positions, prev)
                prev.command.source_text += f" , {source}"
                return
            cmd = Command(Action.DEPLOY, source_text=source, asr_confidence=asr)
            draft = _Draft(cmd, clause.connector)
            self._set_position(cmd, positions, draft)
            if unknown:
                cmd.card_score = 0.0
                cmd.issues.append(
                    Issue(IssueCode.UNKNOWN_CARD, f"'{' '.join(unknown)}' is not a known card", [" ".join(unknown)])
                )
            else:
                cmd.issues.append(Issue(IssueCode.MISSING_CARD, "no card named"))
            drafts.append(draft)
            return

        # One command per card mention; positions go to the nearest preceding card
        # (positions spoken before the first card belong to it: "left bridge hog").
        groups: list[tuple[Mention, list[Mention]]] = [(c, []) for c in cards]
        for p in positions:
            owner = 0
            for gi, (c, _) in enumerate(groups):
                if c.start < p.start:
                    owner = gi
            groups[owner][1].append(p)
        for gi, (card_m, pos_ms) in enumerate(groups):
            cmd = Command(Action.DEPLOY, source_text=source, asr_confidence=asr)
            draft = _Draft(cmd, clause.connector if gi == 0 else "and_implicit")
            self._set_card(cmd, card_m, draft)
            self._set_position(cmd, pos_ms, draft)
            if len(groups) > 1 and not pos_ms:
                cmd.issues.append(
                    Issue(IssueCode.MULTIPLE_CARDS, "several cards in one phrase without a position for each")
                )
            drafts.append(draft)

    # --------------------------------------------------------- helpers
    def _set_card(self, cmd: Command, m: Mention, draft: _Draft) -> None:
        draft.explicit_card = True
        cmd.card_score = m.score
        if m.value is None:
            cmd.card = None
            cmd.issues.append(
                Issue(IssueCode.AMBIGUOUS_CARD, f"'{m.text}' could be {', '.join(m.candidates)}", list(m.candidates))
            )
        else:
            cmd.card = m.value

    def _set_position(self, cmd: Command, pos: list[Mention], draft: _Draft) -> None:
        if not pos:
            return
        draft.explicit_position = True
        names = {p.value for p in pos if p.kind == "position"}
        amb = [p for p in pos if p.kind == "ambiguous_position"]
        if len(names) == 1 and not amb:
            cmd.position = names.pop()
        elif len(names) > 1:
            cmd.position = None
            cmd.issues.append(
                Issue(IssueCode.AMBIGUOUS_POSITION, "more than one position named", sorted(names))
            )
        elif amb:
            cands = sorted({c for p in amb for c in p.candidates})
            draft.ambiguous_position = cands
            cmd.position = None
            cmd.issues.append(
                Issue(IssueCode.AMBIGUOUS_POSITION, f"'{amb[0].text}' could be {', '.join(cands)}", cands)
            )

    def _control(self, tokens, cards, positions, asr, source) -> Optional[Command]:
        for phrase in _CANCEL:
            idx = _contains(tokens, phrase)
            if idx < 0:
                continue
            cmd = Command(Action.CANCEL, source_text=source, asr_confidence=asr)
            words = set(tokens)
            if cards:
                c = cards[0]
                if c.value is None:
                    cmd.issues.append(
                        Issue(IssueCode.AMBIGUOUS_CARD, f"'{c.text}' could be {', '.join(c.candidates)}", list(c.candidates))
                    )
                cmd.card = c.value
                cmd.card_score = c.score
                cmd.scope = c.value or "ambiguous"
            elif words & CANCEL_SCOPE_ALL:
                cmd.scope = "all"
            elif words & CANCEL_SCOPE_LAST or phrase in (("undo",), ("dont",)):
                cmd.scope = "last"
            else:
                cmd.scope = "all"
            return cmd
        # "stop the hog" / "don't play the log" -> cancel that card
        if cards and tokens[0] in _CANCEL_WITH_CARD:
            c = cards[0]
            return Command(Action.CANCEL, card=c.value, scope=c.value or "ambiguous", card_score=c.score,
                           source_text=source, asr_confidence=asr)
        if cards or positions:
            return None
        for phrase in _RESUME:  # check resume before pause: "unpause" contains no pause token but be explicit
            if _contains(tokens, phrase) >= 0:
                return Command(Action.RESUME, source_text=source, asr_confidence=asr)
        for phrase in _STOP:
            if _contains(tokens, phrase) >= 0:
                return Command(Action.STOP, scope="all", source_text=source, asr_confidence=asr)
        for phrase in _PAUSE:
            if _contains(tokens, phrase) >= 0:
                return Command(Action.PAUSE, source_text=source, asr_confidence=asr)
        return None

    def _apply_correction(self, clause, cards, positions, drafts, result, asr, source) -> None:
        target = next((d for d in reversed(drafts) if d.command.action is Action.DEPLOY), None)
        if not cards and not positions:
            unknown = leftover_words(clause.tokens, [], self.matcher.known_words)
            if unknown:
                cmd = Command(Action.CORRECT, source_text=source, asr_confidence=asr, card_score=0.0)
                cmd.issues.append(Issue(IssueCode.UNKNOWN_CARD, f"'{' '.join(unknown)}' is not a known card", [" ".join(unknown)]))
                drafts.append(_Draft(cmd, "correction"))
            return  # bare "no" / "sorry": nothing to do
        card_m = cards[0] if cards else None
        if target is None:
            # Cross-utterance correction: amend the last queued command later.
            cmd = Command(Action.CORRECT, source_text=source, asr_confidence=asr, corrected=True)
            d = _Draft(cmd, "correction")
            if card_m:
                self._set_card(cmd, card_m, d)
            self._set_position(cmd, positions, d)
            drafts.append(d)
            return
        cmd = target.command
        cmd.corrected = True
        cmd.source_text = f"{cmd.source_text} | {clause.marker} {source}".strip()
        cmd.asr_confidence = min(cmd.asr_confidence, asr)
        if card_m:
            cmd.issues = [i for i in cmd.issues if i.code not in (
                IssueCode.AMBIGUOUS_CARD, IssueCode.UNKNOWN_CARD, IssueCode.MISSING_CARD, IssueCode.MULTIPLE_CARDS)]
            self._set_card(cmd, card_m, target)
        if positions:
            cmd.issues = [i for i in cmd.issues if i.code is not IssueCode.AMBIGUOUS_POSITION]
            cmd.position = None
            cmd.position_score = 1.0
            target.ambiguous_position = []
            self._set_position(cmd, positions, target)

    @staticmethod
    def _inherit_positions(drafts: list[_Draft]) -> None:
        """'Knight and Musketeer in the middle' -> both go to the middle."""
        for i in range(len(drafts) - 2, -1, -1):
            d, nxt = drafts[i], drafts[i + 1]
            if (
                d.command.action is Action.DEPLOY
                and nxt.command.action is Action.DEPLOY
                and d.command.position is None
                and not d.explicit_position
                and nxt.connector == "and"
                and (nxt.command.position is not None or nxt.ambiguous_position)
            ):
                if nxt.command.position is not None:
                    d.command.position = nxt.command.position
                    d.command.inherited_position = True
                else:
                    d.ambiguous_position = list(nxt.ambiguous_position)
                    d.command.issues.append(Issue(IssueCode.AMBIGUOUS_POSITION, "shared position is ambiguous", d.ambiguous_position))
                d.explicit_position = True
                d.command.issues = [x for x in d.command.issues if x.code is not IssueCode.MULTIPLE_CARDS]

    @staticmethod
    def _attach_deploy_issues(d: _Draft) -> None:
        cmd = d.command
        codes = {i.code for i in cmd.issues}
        if cmd.position is None and IssueCode.AMBIGUOUS_POSITION not in codes and not d.ambiguous_position:
            cmd.issues.append(Issue(IssueCode.MISSING_POSITION, "no position given"))
