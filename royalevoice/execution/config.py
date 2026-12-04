"""Phase 3 execution settings: ``execution.json`` in the user settings folder.

Example (all keys optional)::

    {"enabled": false, "window_title": "RoyaleVoice Training Simulator",
     "max_state_age_s": 1.0, "min_card_confidence": 0.35, "confirm_timeout_s": 2.5,
     "input_delay_s": 0.08, "fresh_state_timeout_s": 1.5,
     "stop_on_voice_error": true, "log_path": "logs/execution.jsonl"}

Thresholds can be made stricter than Phase 2's ``Thresholds`` but never looser:
looser values are raised back to the Phase 2 defaults (and a warning is recorded).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Optional

from ..integration.command_validator import Thresholds
from . import SIMULATOR_WINDOW_TITLE

_BASE = Thresholds()


@dataclass
class ExecutionConfig:
    enabled: bool = False  # Mode B only when the user turns it on
    window_title: str = SIMULATOR_WINDOW_TITLE
    max_state_age_s: float = _BASE.max_state_age_s
    min_card_confidence: float = _BASE.min_card_confidence
    min_elixir_confidence: float = _BASE.min_elixir_confidence
    confirm_timeout_s: float = 2.5  # wait this long for vision to see the slot change
    input_delay_s: float = 0.08  # pause between "select card" and "place card" clicks
    fresh_state_timeout_s: float = 1.5  # wait this long for a frame newer than the last action
    stop_on_voice_error: bool = True  # emergency stop when the mic / voice engine fails
    stop_on_critical_failure: bool = True  # drop the rest of the phrase after a critical failure
    log_path: str = "logs/execution.jsonl"
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.enforce_limits()

    def enforce_limits(self) -> None:
        if self.window_title != SIMULATOR_WINDOW_TITLE:
            self.warnings.append(f"window_title {self.window_title!r} is not allowed; using the simulator's title")
            self.window_title = SIMULATOR_WINDOW_TITLE
        if self.max_state_age_s > _BASE.max_state_age_s or self.max_state_age_s <= 0:
            self.warnings.append(f"max_state_age_s {self.max_state_age_s} looser than {_BASE.max_state_age_s}; reset")
            self.max_state_age_s = _BASE.max_state_age_s
        for name in ("min_card_confidence", "min_elixir_confidence"):
            if getattr(self, name) < getattr(_BASE, name):
                self.warnings.append(f"{name} {getattr(self, name)} below the Phase 2 threshold; reset")
                setattr(self, name, getattr(_BASE, name))
        self.confirm_timeout_s = min(max(self.confirm_timeout_s, 0.2), 10.0)
        self.input_delay_s = min(max(self.input_delay_s, 0.0), 1.0)
        self.fresh_state_timeout_s = min(max(self.fresh_state_timeout_s, 0.1), 5.0)

    def thresholds(self) -> Thresholds:
        return Thresholds(min_card_confidence=self.min_card_confidence,
                          min_elixir_confidence=self.min_elixir_confidence,
                          min_mapping_confidence=_BASE.min_mapping_confidence,
                          max_state_age_s=self.max_state_age_s,
                          elixir_per_second=_BASE.elixir_per_second)

    def to_dict(self) -> dict:
        d = asdict(self)
        d.pop("warnings")
        return d

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "ExecutionConfig":
        if path is None:
            from ..config.settings import default_user_dir
            path = Path(default_user_dir()) / "execution.json"
        path = Path(path)
        if not path.exists():
            return cls()
        data = json.loads(path.read_text(encoding="utf-8"))
        known = {f.name for f in fields(cls)} - {"warnings"}
        cfg = cls(**{k: v for k, v in data.items() if k in known})
        cfg.warnings += [f"unknown key {k!r} ignored" for k in data if k not in known]
        return cfg

    def save(self, path: Path) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps(self.to_dict(), indent=2), encoding="utf-8")
