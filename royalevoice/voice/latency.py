"""Latency measurement. Records real timings per utterance and per stage."""

from __future__ import annotations

import csv
import json
import threading
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

import numpy as np


@dataclass
class LatencyRecord:
    utterance_s: float  # speech duration
    endpoint_ms: float  # configured silence wait before end-of-speech is declared
    queue_ms: float  # waiting for the recogniser thread
    preprocess_ms: float
    asr_ms: float
    parse_ms: float
    validate_ms: float
    total_ms: float  # end-of-speech detected -> validated commands ready
    backend: str = ""
    text: str = ""

    @property
    def speech_end_to_command_ms(self) -> float:
        """What the player feels: from the last syllable to a validated command."""
        return self.endpoint_ms + self.total_ms


class LatencyTracker:
    def __init__(self, maxlen: int = 1000) -> None:
        self._records: deque[LatencyRecord] = deque(maxlen=maxlen)
        self._lock = threading.Lock()

    def add(self, rec: LatencyRecord) -> None:
        with self._lock:
            self._records.append(rec)

    def records(self) -> list[LatencyRecord]:
        with self._lock:
            return list(self._records)

    def summary(self) -> dict:
        recs = self.records()
        if not recs:
            return {"count": 0}
        out: dict = {"count": len(recs)}
        fields = ["asr_ms", "parse_ms", "validate_ms", "preprocess_ms", "queue_ms", "total_ms"]
        for f in fields:
            vals = np.array([getattr(r, f) for r in recs])
            out[f] = _stats(vals)
        out["speech_end_to_command_ms"] = _stats(np.array([r.speech_end_to_command_ms for r in recs]))
        rtf = [r.asr_ms / 1000 / r.utterance_s for r in recs if r.utterance_s > 0]
        if rtf:
            out["asr_real_time_factor"] = _stats(np.array(rtf), digits=3)
        return out

    def export(self, path: str | Path) -> Path:
        path = Path(path)
        recs = self.records()
        if path.suffix.lower() == ".csv":
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=list(asdict(recs[0]).keys()) if recs else ["empty"])
                w.writeheader()
                for r in recs:
                    w.writerow(asdict(r))
        else:
            path.write_text(json.dumps({"summary": self.summary(), "records": [asdict(r) for r in recs]}, indent=2))
        return path


def _stats(vals: np.ndarray, digits: int = 1) -> dict:
    return {
        "mean": round(float(vals.mean()), digits),
        "p50": round(float(np.percentile(vals, 50)), digits),
        "p95": round(float(np.percentile(vals, 95)), digits),
        "max": round(float(vals.max()), digits),
    }
