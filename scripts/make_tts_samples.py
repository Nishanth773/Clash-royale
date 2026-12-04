"""Generate synthetic benchmark clips with espeak-ng (offline TTS).

Synthetic speech is NOT a substitute for your own voice: use it to check
the pipeline and measure speed. For accuracy numbers, record real clips
with scripts/record_samples.py.

    python scripts/make_tts_samples.py samples/tts
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

CLIPS = [
    ("Drop Valkyrie in the middle, then Fireball the right bridge",
     [{"action": "deploy", "card": "Valkyrie", "position": "center"},
      {"action": "deploy", "card": "Fireball", "position": "right_bridge"}]),
    ("Hog Rider left bridge", [{"action": "deploy", "card": "Hog Rider", "position": "left_bridge"}]),
    ("Skeleton Army in the middle", [{"action": "deploy", "card": "Skeleton Army", "position": "center"}]),
    ("Musketeer behind the king tower", [{"action": "deploy", "card": "Musketeer", "position": "back_center"}]),
    ("Mini Pekka right bridge", [{"action": "deploy", "card": "Mini P.E.K.K.A", "position": "right_bridge"}]),
    ("Log the left bridge", [{"action": "deploy", "card": "The Log", "position": "left_bridge"}]),
    ("Knight in the middle", [{"action": "deploy", "card": "Knight", "position": "center"}]),
    ("Wizard left tower", [{"action": "deploy", "card": "Wizard", "position": "left_tower"}]),
    ("Arrows on their right tower", [{"action": "deploy", "card": "Arrows", "position": "enemy_right_tower"}]),
    ("Goblin Barrel on the enemy left tower", [{"action": "deploy", "card": "Goblin Barrel", "position": "enemy_left_tower"}]),
    ("Pause", [{"action": "pause"}]),
    ("Resume", [{"action": "resume"}]),
    ("Cancel everything", [{"action": "cancel", "scope": "all"}]),
]


def main(out_dir: str) -> int:
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if not exe:
        print("espeak-ng not found (Windows: install from github.com/espeak-ng/espeak-ng/releases)", file=sys.stderr)
        return 2
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"note": "synthetic espeak-ng speech, not a human voice", "clips": []}
    for i, (text, expected) in enumerate(CLIPS):
        name = f"tts_{i:02d}.wav"
        subprocess.run([exe, "-v", "en-us", "-s", "165", "-w", str(out / name), text], check=True)
        manifest["clips"].append({"file": name, "text": text, "expected": expected})
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    print(f"wrote {len(CLIPS)} clips to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "samples/tts"))
