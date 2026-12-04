"""Structured data models shared between modules.

Every module talks to the others through these dataclasses, never through
raw dicts or strings, so later phases (vision, queue, HUD) can plug in.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Optional


class Action(str, Enum):
    DEPLOY = "deploy"
    PAUSE = "pause"
    STOP = "stop"  # emergency stop: pause AND clear everything queued
    RESUME = "resume"
    CANCEL = "cancel"
    CORRECT = "correct"  # amends the previous command (e.g. "no, right bridge")


CONTROL_ACTIONS = frozenset({Action.PAUSE, Action.STOP, Action.RESUME, Action.CANCEL})

SCHEMA_VERSION = "1.0"  # bump when the JSON command format changes (docs/command_schema.json)


class IssueCode(str, Enum):
    UNKNOWN_CARD = "unknown_card"
    MISSING_CARD = "missing_card"
    MISSING_POSITION = "missing_position"
    AMBIGUOUS_CARD = "ambiguous_card"
    AMBIGUOUS_POSITION = "ambiguous_position"
    INVALID_POSITION = "invalid_position"
    INVALID_PLACEMENT = "invalid_placement"
    LOW_ASR_CONFIDENCE = "low_asr_confidence"
    LOW_MATCH_CONFIDENCE = "low_match_confidence"
    MULTIPLE_CARDS = "multiple_cards"
    NO_COMMAND = "no_command"
    CANCELLED_IN_UTTERANCE = "cancelled_in_utterance"
    NOTHING_TO_CORRECT = "nothing_to_correct"


@dataclass
class Issue:
    code: IssueCode
    message: str
    candidates: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"code": self.code.value, "message": self.message}
        if self.candidates:
            d["candidates"] = list(self.candidates)
        return d


@dataclass
class WordTiming:
    word: str
    start: float
    end: float
    probability: float


@dataclass
class Utterance:
    """A chunk of speech cut out of the audio stream by the VAD."""

    audio: Any  # np.ndarray float32 mono @ sample_rate
    sample_rate: int
    start_time: float  # seconds since stream start
    end_time: float
    detected_at: float  # time.perf_counter() when end of speech was detected

    @property
    def duration(self) -> float:
        return self.end_time - self.start_time


@dataclass
class Transcript:
    text: str
    confidence: float  # 0..1
    start_time: float = 0.0  # seconds since stream start
    end_time: float = 0.0
    words: list[WordTiming] = field(default_factory=list)
    backend: str = ""
    latency_ms: float = 0.0  # recognizer wall time for this utterance
    audio_duration_s: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Command:
    action: Action
    card: Optional[str] = None
    position: Optional[str] = None
    scope: Optional[str] = None  # for cancel: "all" | "last" | card name
    source_text: str = ""
    card_score: float = 1.0  # 0..1 match certainty of the card mention
    position_score: float = 1.0
    asr_confidence: float = 1.0
    corrected: bool = False
    inherited_position: bool = False
    issues: list[Issue] = field(default_factory=list)

    @property
    def confidence(self) -> float:
        return min(self.card_score, self.position_score, self.asr_confidence)

    @property
    def is_control(self) -> bool:
        return self.action in CONTROL_ACTIONS

    def to_dict(self, verbose: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {"action": self.action.value}
        if self.card is not None:
            d["card"] = self.card
        if self.position is not None:
            d["position"] = self.position
        if self.scope is not None:
            d["scope"] = self.scope
        if verbose:
            d["confidence"] = round(self.confidence, 3)
            d["source_text"] = self.source_text
            if self.corrected:
                d["corrected"] = True
            if self.inherited_position:
                d["inherited_position"] = True
            if self.issues:
                d["issues"] = [i.to_dict() for i in self.issues]
        return d


@dataclass
class ParseResult:
    text: str
    normalized: str
    commands: list[Command] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)  # utterance-level issues
    parse_ms: float = 0.0

    def to_dict(self, verbose: bool = False) -> dict[str, Any]:
        d: dict[str, Any] = {"commands": [c.to_dict(verbose) for c in self.commands]}
        if verbose:
            d["text"] = self.text
            d["normalized"] = self.normalized
            d["issues"] = [i.to_dict() for i in self.issues]
        return d


class Verdict(str, Enum):
    EXECUTABLE = "executable"  # safe to hand to action planning
    REJECTED = "rejected"  # invalid; never act on it
    NEEDS_CLARIFICATION = "needs_clarification"  # uncertain; ask the player


@dataclass
class ValidatedCommand:
    command: Command
    verdict: Verdict
    reasons: list[Issue] = field(default_factory=list)
    priority: int = 0  # higher runs first; control commands are high priority

    @property
    def executable(self) -> bool:
        return self.verdict is Verdict.EXECUTABLE

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.command.to_dict(),
            "verdict": self.verdict.value,
            "priority": self.priority,
            "confidence": round(self.command.confidence, 3),
            "reasons": [r.to_dict() for r in self.reasons],
        }


@dataclass
class ValidationReport:
    parse: ParseResult
    commands: list[ValidatedCommand] = field(default_factory=list)

    @property
    def executable(self) -> list[ValidatedCommand]:
        return [c for c in self.commands if c.executable]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "text": self.parse.text,
            "commands": [c.to_dict() for c in self.commands],
            "issues": [i.to_dict() for i in self.parse.issues],
        }
