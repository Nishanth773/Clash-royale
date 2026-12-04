"""Measure every stage EXCEPT the speech model, on real (synthetic-voice) audio.

Useful where no speech model is installed; on your PC prefer
`python -m royalevoice bench samples/tts --realtime`, which includes the model.

    python scripts/measure_pipeline_latency.py samples/tts
"""

from __future__ import annotations

import json
import platform
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from royalevoice.app import build_pipeline  # noqa: E402
from royalevoice.config import Settings  # noqa: E402
from royalevoice.models import Transcript  # noqa: E402
from royalevoice.voice.audio import read_wav, resample  # noqa: E402
from royalevoice.voice.engine import VoiceEngine  # noqa: E402
from royalevoice.voice.preprocess import HighPassFilter, prepare_utterance  # noqa: E402
from royalevoice.voice.sources import FileSource  # noqa: E402
from royalevoice.voice.vad import EnergyVAD  # noqa: E402


class ReplayRecognizer:
    """Returns the reference text instantly: isolates non-ASR latency."""

    name = "replay (no ASR)"

    def __init__(self, texts):
        self.texts = list(texts)

    def transcribe(self, audio, sample_rate=16000, start_offset=0.0):
        d = audio.size / sample_rate
        return Transcript(self.texts.pop(0) if self.texts else "", 0.95, start_offset, start_offset + d, [], self.name, 0.0, d)


def main(folder: str) -> int:
    folder = Path(folder)
    clips = json.loads((folder / "manifest.json").read_text())["clips"]
    settings = Settings()
    pipe = build_pipeline(settings)
    audios = [resample(*read_wav(folder / c["file"]), 16000) for c in clips]

    # 1. per-frame capture-side cost (HPF + VAD)
    vad, hpf = EnergyVAD(settings.audio), HighPassFilter(80, 16000)
    allaudio = np.concatenate(audios)
    frames = [allaudio[i : i + 480] for i in range(0, allaudio.size - 480, 480)]
    t0 = time.perf_counter()
    for f in frames:
        vad.process(hpf.process(f))
    frame_us = (time.perf_counter() - t0) / len(frames) * 1e6

    # 2. preprocessing per utterance
    pre = []
    for a in audios:
        t0 = time.perf_counter()
        prepare_utterance(a, 16000, noise_rms=0.003)
        pre.append((time.perf_counter() - t0) * 1000)

    # 3. parse + validate on reference transcripts
    pv = []
    correct = 0
    for c in clips:
        t0 = time.perf_counter()
        rep = pipe.interpret(c["text"], 0.95)
        pv.append((time.perf_counter() - t0) * 1000)
        correct += [vc.command.to_dict() for vc in rep.executable] == c["expected"]

    # 4. full threaded engine in real time (audio paced at 1x speed)
    gap = np.zeros(16000, np.float32)
    stream = np.concatenate([x for a in audios for x in (gap, a)] + [gap])
    eng = VoiceEngine(FileSource(audio=stream, realtime=True), ReplayRecognizer([c["text"] for c in clips]),
                      pipe.parser, pipe.validator, settings)
    eng.start()
    eng.wait_until_idle(stream.size / 16000 + 30)
    eng.stop()
    s = eng.latency.summary()

    out = {
        "machine": f"{platform.system()} {platform.machine()}, Python {platform.python_version()}",
        "clips": len(clips),
        "utterances_detected_by_vad": s.get("count"),
        "capture_hpf_vad_per_30ms_frame_us": round(frame_us, 1),
        "preprocess_per_utterance_ms": {"p50": round(float(np.median(pre)), 2), "max": round(max(pre), 2)},
        "parse_validate_ms": {"p50": round(float(np.median(pv)), 3), "max": round(max(pv), 3)},
        "intent_accuracy_on_reference_text": f"{correct}/{len(clips)}",
        "engine_handoff_total_ms_without_asr": s.get("total_ms"),
        "endpoint_wait_ms": settings.audio.vad_hangover_ms,
        "note": "ASR time is NOT included. Add the recogniser's time from `royalevoice bench` on the target PC.",
    }
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "samples/tts"))
