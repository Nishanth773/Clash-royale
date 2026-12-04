"""Command validation: the gate between parsing and any action planning.

Rule: a command is EXECUTABLE only when every field is known, valid and
above the confidence thresholds. Anything uncertain becomes
NEEDS_CLARIFICATION; anything invalid becomes REJECTED. Nothing else.
"""

from __future__ import annotations

from typing import Optional

from ..config.catalog import Catalog
from ..config.settings import ValidationSettings
from ..models import (
    Action,
    Command,
    Issue,
    IssueCode,
    ParseResult,
    ValidatedCommand,
    ValidationReport,
    Verdict,
)

PRIORITY = {Action.STOP: 110, Action.PAUSE: 100, Action.CANCEL: 100, Action.RESUME: 90, Action.CORRECT: 50, Action.DEPLOY: 0}

_REJECT = {IssueCode.UNKNOWN_CARD, IssueCode.INVALID_POSITION, IssueCode.INVALID_PLACEMENT}
_CLARIFY = {
    IssueCode.MISSING_CARD,
    IssueCode.MISSING_POSITION,
    IssueCode.AMBIGUOUS_CARD,
    IssueCode.AMBIGUOUS_POSITION,
    IssueCode.MULTIPLE_CARDS,
    IssueCode.LOW_ASR_CONFIDENCE,
    IssueCode.LOW_MATCH_CONFIDENCE,
}


class CommandValidator:
    def __init__(self, catalog: Catalog, settings: Optional[ValidationSettings] = None) -> None:
        self.catalog = catalog
        self.settings = settings or ValidationSettings()

    # -------------------------------------------------------------- public
    def validate(self, parse: ParseResult) -> ValidationReport:
        report = ValidationReport(parse=parse)
        for cmd in parse.commands:
            report.commands.append(self._validate_one(cmd))
        self._apply_in_utterance_cancels(report)
        return report

    def check_placement(self, card: Optional[str], position: Optional[str]) -> list[Issue]:
        """Static validity of a card/position pair. Reused when a correction
        is applied to an already queued command."""
        issues: list[Issue] = []
        info = self.catalog.card(card) if card else None
        if card and info is None:
            issues.append(Issue(IssueCode.UNKNOWN_CARD, f"'{card}' is not in the card catalogue", [card]))
        pos = self.catalog.position(position) if position else None
        if position and pos is None:
            issues.append(Issue(IssueCode.INVALID_POSITION, f"'{position}' is not a known position", [position]))
        if info and pos and pos.side == "enemy" and not info.deploy_anywhere:
            issues.append(
                Issue(
                    IssueCode.INVALID_PLACEMENT,
                    f"{info.name} is a {info.kind} and can't be placed on the enemy side ({position})",
                )
            )
        return issues

    @staticmethod
    def ordered(report: ValidationReport) -> list[ValidatedCommand]:
        """Dispatch order: high-priority controls first, otherwise spoken order."""
        idx = {id(c): i for i, c in enumerate(report.commands)}
        return sorted(report.commands, key=lambda c: (-c.priority, idx[id(c)]))

    # ------------------------------------------------------------- internals
    def _validate_one(self, cmd: Command) -> ValidatedCommand:
        s = self.settings
        reasons = list(cmd.issues)
        prio = PRIORITY[cmd.action]

        if cmd.action in (Action.STOP, Action.PAUSE, Action.CANCEL):
            if cmd.asr_confidence < s.min_stop_confidence:
                reasons.append(self._low_asr(cmd))
            if cmd.action is Action.CANCEL and cmd.scope == "ambiguous":
                pass  # AMBIGUOUS_CARD already in issues
            return self._verdict(cmd, reasons, prio)

        if cmd.action is Action.RESUME:
            if cmd.asr_confidence < s.min_asr_confidence:
                reasons.append(self._low_asr(cmd))
            return self._verdict(cmd, reasons, prio)

        # DEPLOY / CORRECT
        if cmd.action is Action.DEPLOY:
            if cmd.card is None and not _has(reasons, IssueCode.UNKNOWN_CARD, IssueCode.AMBIGUOUS_CARD, IssueCode.MISSING_CARD):
                reasons.append(Issue(IssueCode.MISSING_CARD, "no card named"))
            if cmd.position is None and not _has(reasons, IssueCode.AMBIGUOUS_POSITION, IssueCode.MISSING_POSITION):
                reasons.append(Issue(IssueCode.MISSING_POSITION, "no position given"))
        if cmd.action is Action.CORRECT and cmd.card is None and cmd.position is None and not reasons:
            reasons.append(Issue(IssueCode.MISSING_CARD, "correction names neither card nor position"))
        reasons.extend(self.check_placement(cmd.card, cmd.position))
        if cmd.asr_confidence < s.min_asr_confidence:
            reasons.append(self._low_asr(cmd))
        if cmd.card is not None and cmd.card_score < s.min_card_score:
            reasons.append(
                Issue(
                    IssueCode.LOW_MATCH_CONFIDENCE,
                    f"heard card as {cmd.card} with only {cmd.card_score:.0%} certainty",
                    [cmd.card],
                )
            )
        if cmd.position is not None and cmd.position_score < s.min_position_score:
            reasons.append(Issue(IssueCode.LOW_MATCH_CONFIDENCE, f"position certainty {cmd.position_score:.0%}"))
        return self._verdict(cmd, reasons, prio)

    @staticmethod
    def _low_asr(cmd: Command) -> Issue:
        return Issue(IssueCode.LOW_ASR_CONFIDENCE, f"speech recognised with only {cmd.asr_confidence:.0%} confidence")

    @staticmethod
    def _verdict(cmd: Command, reasons: list[Issue], prio: int) -> ValidatedCommand:
        # de-duplicate by code+message
        seen, uniq = set(), []
        for r in reasons:
            k = (r.code, r.message)
            if k not in seen:
                seen.add(k)
                uniq.append(r)
        codes = {r.code for r in uniq}
        if codes & _REJECT:
            v = Verdict.REJECTED
        elif codes & _CLARIFY:
            v = Verdict.NEEDS_CLARIFICATION
        else:
            v = Verdict.EXECUTABLE
        return ValidatedCommand(cmd, v, uniq, prio)

    @staticmethod
    def _apply_in_utterance_cancels(report: ValidationReport) -> None:
        """'Hog left bridge, cancel that' never reaches the queue."""
        cmds = report.commands
        for i, vc in enumerate(cmds):
            c = vc.command
            if c.action not in (Action.CANCEL, Action.STOP) or not vc.executable:
                continue
            earlier = [p for p in cmds[:i] if p.command.action is Action.DEPLOY and p.verdict is not Verdict.REJECTED
                       and not _has(p.reasons, IssueCode.CANCELLED_IN_UTTERANCE)]
            if c.scope == "last":
                if earlier:
                    _cancel(earlier[-1], c)
                    # consumed by this utterance: don't also cancel what's already queued
                    vc.verdict = Verdict.REJECTED
                    vc.reasons.append(Issue(IssueCode.CANCELLED_IN_UTTERANCE, "applied to the command just spoken"))
            elif c.scope == "all":  # cancel all / stop
                for p in earlier:
                    _cancel(p, c)
            elif c.card:
                for p in earlier:
                    if p.command.card == c.card:
                        _cancel(p, c)


def _cancel(target: ValidatedCommand, by: Command) -> None:
    target.verdict = Verdict.REJECTED
    target.reasons.append(Issue(IssueCode.CANCELLED_IN_UTTERANCE, f"cancelled by '{by.source_text}'"))


def _has(issues: list[Issue], *codes: IssueCode) -> bool:
    return any(i.code in codes for i in issues)
