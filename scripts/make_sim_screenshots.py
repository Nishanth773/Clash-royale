"""Write prerecorded simulator screenshots (+ ground-truth JSON) for offline vision tests.

    python scripts/make_sim_screenshots.py tests/data/sim_screens

The ground truth is for checking vision results only; the vision code never reads it.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cv2  # noqa: E402

from royalevoice.simulator import SimulatorConfig, SimulatorGame  # noqa: E402
from royalevoice.simulator.render import render_frame  # noqa: E402

SCENES = [
    # name, size, deck seed, elixir, plays, running, selected
    ("portrait_540x960_e5", (540, 960), 7, 5.0, [], True, None),
    ("portrait_1080x1920_e7_3", (1080, 1920), 3, 7.3, [], True, None),
    ("landscape_1280x720_e2_6", (1280, 720), 11, 2.6, [], True, None),
    ("small_400x700_e10", (400, 700), 5, 10.0, [], True, None),
    ("after_two_plays_540x960", (540, 960), 7, 9.0, [0, 2], True, 1),
    ("stopped_540x960", (540, 960), 7, 4.0, [], False, None),
]


def main(out_dir: str) -> int:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, size, seed, elixir, plays, running, selected in SCENES:
        g = SimulatorGame(SimulatorConfig(seed=seed))
        g.elixir.value = 10.0
        for slot in plays:
            g.play(slot)
        g.elixir.value = elixir
        g.running, g.selected = running, selected
        img = render_frame(g, size)
        cv2.imwrite(str(out / f"{name}.png"), img[:, :, ::-1])
        gt = g.ground_truth()
        gt.pop("time")
        gt["size"] = list(size)
        (out / f"{name}.json").write_text(json.dumps(gt, indent=2))
    print(f"wrote {len(SCENES)} screenshots to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "tests/data/sim_screens"))
