"""Development-only vision debugger (OpenCV window). Not the Phase 4 HUD.

    python -m royalevoice vision debug                 # live, simulator window
    python -m royalevoice vision debug --images DIR    # step through saved screenshots
    python -m royalevoice vision debug --snapshot out.png --frames 5   # headless: write one annotated image

Keys: q quit, space pause, s save annotated frame, n next image (replay mode).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Optional

import cv2
import numpy as np

from ..game.game_state import GameState

GREEN, RED, BLUE, YELLOW, WHITE, CYAN, MAGENTA = (0, 220, 0), (0, 0, 255), (255, 120, 0), (0, 220, 255), (255, 255, 255), (255, 255, 0), (255, 0, 255)


def _rect(img, d: Optional[dict], col, label: str = "", th: int = 2) -> None:
    if not d:
        return
    x, y, w, h = d["x"], d["y"], d["w"], d["h"]
    cv2.rectangle(img, (x, y), (x + w, y + h), col, th)
    if label:
        cv2.putText(img, label, (x, max(12, y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.42, col, 1, cv2.LINE_AA)


def annotate(image: np.ndarray, state: GameState, layout=None) -> np.ndarray:
    """Screenshot with every detection drawn on it + a text panel with the GameState."""
    img = image.copy()
    _rect(img, state.arena, GREEN, "arena")
    _rect(img, state.river, CYAN, "river", 1)
    for i, b in enumerate(state.bridges):
        _rect(img, b, YELLOW, f"bridge {'LR'[i] if i < 2 else i}")
    for name, t in state.towers.items():
        _rect(img, t, RED if name.startswith("enemy") else BLUE, name.replace("_", " "))
    for name, p in state.positions.items():
        cv2.drawMarker(img, (p["x"], p["y"]), MAGENTA, cv2.MARKER_CROSS, 12, 2)
        cv2.putText(img, name, (p["x"] + 6, p["y"] - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.35, MAGENTA, 1, cv2.LINE_AA)
    for s in state.hand + ([state.next_card] if state.next_card else []):
        ok = s.card is not None
        _rect(img, s.rect, GREEN if ok else RED, f"{s.card or '??'} {s.confidence:.2f}" + (" dim" if s.dimmed else ""))
    if layout is not None and layout.elixir_bar is not None:
        _rect(img, layout.elixir_bar.to_dict(), YELLOW, "elixir bar", 1)
    if layout is not None and layout.elixir_number is not None:
        _rect(img, layout.elixir_number.to_dict(), YELLOW, "", 1)

    panel_w = 360
    panel = np.full((img.shape[0], panel_w, 3), 24, np.uint8)
    lines = [
        f"connection: {state.connection}  ({state.capture_source})",
        f"screen: {state.screen_status}  conf {state.screen_confidence:.2f}",
        f"resolution: {state.screen_resolution}",
        f"frame #{state.frame_index}",
        "",
        "HAND (slot: card  confidence)",
        *[f"  {s.index}: {s.card or '??'}  {s.confidence:.2f}" + ("  dim" if s.dimmed else "") for s in state.hand],
        f"  next: {state.next_card.card if state.next_card else '-'}",
        f"  last played: {state.rotation.get('last_played')}",
        "",
        f"ELIXIR {'-' if state.elixir is None else f'{state.elixir:.2f}'}  conf {state.elixir_confidence:.2f}",
        f"  bar {state.elixir_detail.get('bar_value')}  number {state.elixir_detail.get('digit_value')}",
        "",
        f"positions: {state.position_source}  conf {state.mapping_confidence:.2f}",
        f"towers: {len(state.towers)}/6  bridges: {len(state.bridges)}/2",
        "",
        "LATENCY (ms)",
        *[f"  {k}: {v:.1f}" for k, v in state.latency_ms.items()],
        "",
        "ISSUES",
        *([f"  {i[:52]}" for i in state.issues[:8]] or ["  none"]),
    ]
    y = 20
    for ln in lines:
        cv2.putText(panel, ln, (10, y), cv2.FONT_HERSHEY_SIMPLEX, 0.45, WHITE, 1, cv2.LINE_AA)
        y += 18
    return np.hstack([img, panel])


def run_debug(source, snapshot: Optional[str] = None, frames: int = 0, fps: float = 10.0,
              dump_json: Optional[str] = None) -> int:
    from .pipeline import VisionPipeline
    from .screen_capture import ScreenCapture

    cap = ScreenCapture(source, fps=fps)
    pipe = VisionPipeline()
    shown = 0
    paused = False
    out_img = None
    try:
        while True:
            if not paused:
                try:
                    frame = cap.grab_once()
                except StopIteration:
                    break
                state = pipe.process(frame)
                out_img = annotate(frame.image, state, pipe.last_layout)
                shown += 1
                if dump_json:
                    Path(dump_json).write_text(json.dumps(state.to_dict(), indent=2))
            if snapshot:
                if frames and shown < frames:
                    time.sleep(1.0 / fps)
                    continue
                cv2.imwrite(snapshot, out_img)
                print(f"wrote {snapshot}")
                return 0
            cv2.imshow("RoyaleVoice vision debug (dev only)", out_img)
            key = cv2.waitKey(max(1, int(1000 / fps))) & 0xFF
            if key == ord("q"):
                break
            if key == ord(" "):
                paused = not paused
            if key == ord("s") and out_img is not None:
                name = f"debug_{time.strftime('%H%M%S')}.png"
                cv2.imwrite(name, out_img)
                print(f"saved {name}")
            if frames and shown >= frames:
                break
    finally:
        cap.source.close()
        if not snapshot:
            cv2.destroyAllWindows()
    if snapshot and out_img is not None:  # source ran out before --frames was reached
        cv2.imwrite(snapshot, out_img)
        print(f"wrote {snapshot}")
    return 0
