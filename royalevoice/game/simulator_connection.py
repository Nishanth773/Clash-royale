"""Decides whether we are 'connected' to the simulator, from capture + vision results."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional


@dataclass
class ConnectionPolicy:
    stale_after_s: float = 1.5  # no fresh frame for this long -> stale
    disconnect_after_errors: int = 5  # consecutive capture errors -> disconnected
    window_required: bool = False  # True: a full-monitor fallback grab doesn't count


def connection_status(source: str, screen_status: str, capture_errors_in_row: int,
                      frame_time: Optional[float], policy: ConnectionPolicy, now: Optional[float] = None) -> str:
    now = now or time.time()
    if capture_errors_in_row >= policy.disconnect_after_errors or frame_time is None:
        return "disconnected"
    if now - frame_time > policy.stale_after_s:
        return "stale"
    if screen_status == "no_game":
        return "no_window" if source == "monitor" else "no_gameplay"
    if policy.window_required and source == "monitor":
        return "no_window"
    return "connected"
