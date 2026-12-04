"""Reads Phase 1 output (ValidationReport, schema 1.0) without changing it.

Accepts either the ValidationReport dataclass from royalevoice.intelligence
or its JSON form (``report.to_dict()``, docs/command_schema.json).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional, Union

from ..models import SCHEMA_VERSION, ValidationReport

SUPPORTED_SCHEMAS = {"1.0"}


class Phase1FormatError(ValueError):
    pass


@dataclass
class IncomingCommand:
    action: str  # deploy | pause | stop | resume | cancel | correct
    card: Optional[str]
    position: Optional[str]
    scope: Optional[str]
    verdict: str  # executable | needs_clarification | rejected
    priority: int
    confidence: float
    reasons: list[dict] = field(default_factory=list)
    text: str = ""
    order: int = 0  # spoken order within the phrase

    @property
    def executable(self) -> bool:
        return self.verdict == "executable"


def commands_from_phase1(report: Union[ValidationReport, dict[str, Any]]) -> list[IncomingCommand]:
    """Commands in Phase 1 dispatch order (priority desc, then spoken order)."""
    if isinstance(report, ValidationReport):
        data = report.to_dict()
    elif isinstance(report, dict):
        data = report
    else:
        raise Phase1FormatError(f"expected ValidationReport or dict, got {type(report).__name__}")
    ver = data.get("schema_version")
    if ver not in SUPPORTED_SCHEMAS:
        raise Phase1FormatError(f"unsupported Phase 1 schema_version {ver!r} (supported: {sorted(SUPPORTED_SCHEMAS)}, "
                                f"this build writes {SCHEMA_VERSION})")
    if not isinstance(data.get("commands"), list):
        raise Phase1FormatError("Phase 1 report has no 'commands' list")
    out = []
    for i, c in enumerate(data["commands"]):
        try:
            out.append(IncomingCommand(
                action=c["action"], card=c.get("card"), position=c.get("position"), scope=c.get("scope"),
                verdict=c["verdict"], priority=int(c.get("priority", 0)), confidence=float(c.get("confidence", 0.0)),
                reasons=list(c.get("reasons", [])), text=data.get("text", ""), order=i))
        except (KeyError, TypeError, ValueError) as e:
            raise Phase1FormatError(f"bad command #{i}: {e}") from e
    return sorted(out, key=lambda c: (-c.priority, c.order))
