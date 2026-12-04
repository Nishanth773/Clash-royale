"""Glue: Phase 1 text/voice -> Phase 1 report -> GameState check -> recommendations.

Used by ``python -m royalevoice assist``. Prints/logs recommendations;
never sends any input to any window.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

from ..app import CommandPipeline
from ..game.game_state import GameStateStore
from .command_validator import GameStateValidator
from .phase1_adapter import commands_from_phase1


class AssistSession:
    def __init__(self, pipeline: CommandPipeline, store: GameStateStore,
                 validator: Optional[GameStateValidator] = None, log_path: Optional[Path] = None) -> None:
        self.pipeline = pipeline
        self.store = store
        self.validator = validator or GameStateValidator(pipeline.catalog)
        self.log_path = Path(log_path) if log_path else None

    def handle_report(self, report, timings: Optional[dict] = None) -> dict:
        t0 = time.perf_counter()
        state = self.store.snapshot()
        cmds = commands_from_phase1(report)
        recs = self.validator.evaluate_all(cmds, state)
        out = {
            "text": report.parse.text if hasattr(report, "parse") else report.get("text", ""),
            "phase1": report.to_dict() if hasattr(report, "to_dict") else report,
            "recommendations": [r.to_dict() for r in recs],
            "state": {"frame": state.frame_index, "connection": state.connection, "screen": state.screen_status,
                      "hand": state.hand_names, "next": state.next_card.card if state.next_card else None,
                      "elixir": None if state.elixir is None else round(state.elixir, 2)},
            "timings_ms": {**(timings or {}), "gamestate_validation": round((time.perf_counter() - t0) * 1000, 3)},
        }
        if self.log_path:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"t": time.time(), **out}) + "\n")
        return out

    def handle_text(self, text: str, asr_confidence: float = 1.0) -> dict:
        t0 = time.perf_counter()
        report = self.pipeline.interpret(text, asr_confidence)
        return self.handle_report(report, {"phase1_interpret": round((time.perf_counter() - t0) * 1000, 3)})

    def handle_voice(self, result) -> dict:
        """Listener for royalevoice.voice.engine.VoiceEngine results."""
        lat = result.latency
        return self.handle_report(result.report, {"asr": round(lat.asr_ms, 1),
                                                  "speech_end_to_command": round(lat.speech_end_to_command_ms, 1)})


def format_recommendations(out: dict) -> str:
    lines = [f"\"{out['text']}\"  [frame {out['state']['frame']}, {out['state']['connection']}, "
             f"elixir {out['state']['elixir']}, hand {out['state']['hand']}]"]
    for r in out["recommendations"]:
        tgt = r["target"]
        where = f" at ({tgt['screen_x']}, {tgt['screen_y']})" if tgt else ""
        what = " ".join(x for x in [r["action"], r["card"] or "", r["position"] or r.get("scope") or ""] if x)
        slot = f" slot {r['slot']}" if r["slot"] is not None else ""
        lines.append(f"  {r['status'].upper():<27} {what}{slot}{where} - {'; '.join(r['reasons'])}")
    return "\n".join(lines)
