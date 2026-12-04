"""Structured execution log: one JSON object per line (JSONL)."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Optional


class ExecutionLogger:
    def __init__(self, path: Optional[Path] = None, echo=None) -> None:
        self.path = Path(path) if path else None
        self.echo = echo  # optional callable(record) e.g. print to the console
        self._lock = threading.Lock()
        self.records: list[dict] = []  # kept in memory too (tests, summaries)

    def write(self, record: dict) -> dict:
        rec = {"timestamp": time.time(), "time": time.strftime("%Y-%m-%dT%H:%M:%S"), **record}
        with self._lock:
            self.records.append(rec)
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, default=str) + "\n")
        if self.echo:
            try:
                self.echo(rec)
            except Exception:
                pass
        return rec
