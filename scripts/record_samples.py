"""Record your own benchmark clips from the microphone.

    python scripts/record_samples.py samples/my_voice [--device NAME]

Reads each prompt, press Enter, say it, and the VAD cuts the clip
automatically. Writes WAVs + manifest.json for `python -m royalevoice bench`.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from royalevoice.config import Settings  # noqa: E402
from royalevoice.voice.audio import write_wav  # noqa: E402
from royalevoice.voice.preprocess import HighPassFilter  # noqa: E402
from royalevoice.voice.sources import MicrophoneSource  # noqa: E402
from royalevoice.voice.vad import EnergyVAD  # noqa: E402

from make_tts_samples import CLIPS  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--device")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    s = Settings().audio
    s.vad_hangover_ms = 600
    mic = MicrophoneSource(args.device, s.sample_rate, s.frame_ms)
    print(f"microphone: {mic.device.name}")
    manifest = {"note": "recorded human voice", "clips": []}
    mic.start()
    try:
        for i, (text, expected) in enumerate(CLIPS):
            input(f"\n[{i + 1}/{len(CLIPS)}] press Enter, then say:  \"{text}\"")
            while mic.read(timeout=0.0) is not None:  # drop audio from while waiting
                pass
            vad, hpf = EnergyVAD(s), HighPassFilter(s.highpass_hz, s.sample_rate)
            t_end = time.time() + 8
            utt = None
            while time.time() < t_end and utt is None:
                chunk = mic.read(timeout=0.1)
                if chunk is not None:
                    got = vad.process(hpf.process(chunk))
                    utt = got[0] if got else None
            if utt is None:
                print("  no speech detected, skipped")
                continue
            name = f"rec_{i:02d}.wav"
            write_wav(out / name, utt.audio, s.sample_rate)
            manifest["clips"].append({"file": name, "text": text, "expected": expected})
            print(f"  saved {name} ({utt.duration:.2f} s)")
    finally:
        mic.stop()
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
