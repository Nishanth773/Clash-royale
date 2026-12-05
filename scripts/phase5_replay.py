"""Phase 5: check the app's reading of the ORIGINAL game on recorded pictures (no game needed).

Runs exactly what the app runs on each picture (battle detection, elixir, cards with YOUR card
templates, arena positions) and, if you give a command, checks it like the app would. Read-only:
it opens image/video files and writes a report; it sends nothing to the game.

    python scripts\\phase5_replay.py                                  # phase5_probe\\frame_*.png
    python scripts\\phase5_replay.py recording.mp4 --viewport 31,15,545,973 --command "knight left bridge"

Output: a table in the console and phase5_replay\\ (marked-up pictures + replay.json).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from royalevoice.targets import observe_state  # noqa: E402
from royalevoice.targets.original_vision import OriginalVision, original_templates_dir  # noqa: E402
from royalevoice.vision.geometry import Rect  # noqa: E402
from royalevoice.vision.screen_capture import Frame  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase5_card_templates import load_frames  # noqa: E402


class FixedViewport(OriginalVision):
    def __init__(self, vp: Rect, **kw) -> None:
        super().__init__(**kw)
        self.vp = vp

    def read(self, img, viewport=None):
        return super().read(img, viewport or self.vp)


def draw(img, st) -> "cv2.Mat":
    out = img.copy()
    for s in st.hand + ([st.next_card] if st.next_card else []):
        r = s.rect
        if not r:
            continue
        col = (0, 200, 0) if s.card else (0, 0, 255)
        cv2.rectangle(out, (r["x"], r["y"]), (r["x"] + r["w"], r["y"] + r["h"]), col, 2)
        label = (s.card or "?")[:10]
        cv2.putText(out, label, (r["x"] + 2, r["y"] - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3)
        cv2.putText(out, label, (r["x"] + 2, r["y"] - 4), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)
    for name, p in st.positions.items():
        ox, oy = st.capture_origin
        cv2.circle(out, (p["screen_x"] - ox, p["screen_y"] - oy), 3, (0, 255, 255), -1)
    txt = f"{st.screen_status}  elixir {st.elixir_whole if st.elixir is not None else '-'}"
    cv2.putText(out, txt, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3)
    cv2.putText(out, txt, (8, 22), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", nargs="?", default="phase5_probe", help="folder of screenshots or a video file")
    ap.add_argument("--viewport", default=None, help="x,y,w,h of the game picture (only for screen recordings)")
    ap.add_argument("--templates", default=None, help="card template folder (default: your user folder)")
    ap.add_argument("--command", default=None, help='e.g. "knight left bridge": checked on every battle picture')
    ap.add_argument("--out", default="phase5_replay")
    a = ap.parse_args(argv)

    src = Path(a.source)
    if not src.exists():
        print(f"not found: {src}")
        return 1
    tdir = Path(a.templates) if a.templates else original_templates_dir()
    kw = {"templates_dir": tdir}
    vision = FixedViewport(Rect(*[int(v) for v in a.viewport.split(",")]), **kw) if a.viewport else OriginalVision(**kw)
    known = len(vision.matcher)
    print(f"card templates: {known} in {tdir}" + ("" if known else "  (cards will be Unknown: run phase5_card_templates.py)"))

    cmds, validator = [], None
    if a.command:
        from royalevoice.app import build_pipeline
        from royalevoice.integration.command_validator import GameStateValidator
        from royalevoice.integration.phase1_adapter import commands_from_phase1

        cmds = commands_from_phase1(build_pipeline().interpret(a.command))
        validator = GameStateValidator()
        print(f"command: {a.command!r} -> {[(c.action, c.card, c.position) for c in cmds]}")

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("replay_*.png"):
        old.unlink()
    rows, n, battle = [], 0, 0
    print(f"{'picture':<34} {'screen':<9} {'elixir':>6}  {'hand':<52} next")
    for name, img in load_frames(src):
        n += 1
        t = time.time()
        st = observe_state(Frame(img, t, n, "window", (0, 0), 0.0, {}), now=t, vision=vision)
        row = {"picture": name, "screen": st.screen_status, "elixir": st.elixir, "elixir_whole": st.elixir_whole,
               "hand": st.hand_names, "next": st.next_card.card if st.next_card else None,
               "vision_ms": round(st.latency_ms.get("vision_total", 0), 1)}
        if st.in_gameplay:
            battle += 1
            if validator:
                recs = validator.evaluate_all(cmds, st, now=t)
                row["command"] = [{"card": r.card, "status": r.status.value, "reasons": r.reasons} for r in recs]
            cv2.imwrite(str(out / f"replay_{n:03d}.png"), draw(img, st))
        rows.append(row)
        hand = ", ".join(c or "?" for c in st.hand_names) if st.hand else "-"
        el = "-" if st.elixir is None else str(st.elixir_whole)
        extra = "  " + "; ".join(f"{c['card']}: {c['status']}" for c in row.get("command", [])) if row.get("command") else ""
        print(f"{name[-34:]:<34} {st.screen_status:<9} {el:>6}  {hand[:52]:<52} {row['next'] or '-'}{extra}")
    (out / "replay.json").write_text(json.dumps({"templates": known, "pictures": n, "battle": battle, "rows": rows},
                                                indent=1, default=str), encoding="utf-8")
    print(f"{n} pictures, {battle} in battle. Marked-up battle pictures and replay.json in {out.resolve()}")
    print("(read-only: nothing was sent to any window)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
