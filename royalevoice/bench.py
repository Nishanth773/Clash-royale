"""Recognition accuracy + latency benchmark on a folder of WAV files.

The folder needs a manifest.json:
    {"clips": [{"file": "valk_middle.wav", "text": "Drop Valkyrie in the middle",
                "expected": [{"action": "deploy", "card": "Valkyrie", "position": "center"}]}]}
Record your own voice with scripts/record_samples.py for honest numbers.
"""

from __future__ import annotations

import json
import platform
import time
from pathlib import Path

import numpy as np

from .app import build_pipeline, vosk_phrases
from .config import Settings
from .voice.audio import read_wav, resample
from .voice.preprocess import prepare_utterance
from .voice.recognizer import create_recognizer


def _words(t: str) -> list[str]:
    from .intelligence.normalizer import normalize_phrase

    return normalize_phrase(t).split()


def word_error_rate(ref: str, hyp: str) -> float:
    r, h = _words(ref), _words(hyp)
    d = np.zeros((len(r) + 1, len(h) + 1), dtype=int)
    d[:, 0] = np.arange(len(r) + 1)
    d[0, :] = np.arange(len(h) + 1)
    for i in range(1, len(r) + 1):
        for j in range(1, len(h) + 1):
            d[i, j] = min(d[i - 1, j] + 1, d[i, j - 1] + 1, d[i - 1, j - 1] + (r[i - 1] != h[j - 1]))
    return float(d[len(r), len(h)] / max(1, len(r)))


def run_benchmark(folder: Path, settings: Settings, runs: int = 3, realtime: bool = False) -> dict:
    manifest = json.loads((folder / "manifest.json").read_text())
    clips = manifest["clips"]
    pipe = build_pipeline(settings)
    first, sr = read_wav(folder / clips[0]["file"])
    rec, sel = create_recognizer(
        settings.recognizer, pipe.catalog.vocabulary(), vosk_phrases(pipe),
        benchmark_audio=resample(first, sr, 16000),
    )
    rows = []
    for clip in clips:
        data, sr = read_wav(folder / clip["file"])
        audio = prepare_utterance(resample(data, sr, 16000), 16000, target_rms=settings.audio.target_rms, denoise=False)
        rec.transcribe(audio)  # warm-up for this length
        times, tr = [], None
        for _ in range(max(1, runs)):
            t0 = time.perf_counter()
            tr = rec.transcribe(audio)
            times.append((time.perf_counter() - t0) * 1000)
        t0 = time.perf_counter()
        report = pipe.interpret(tr.text, tr.confidence)
        interp_ms = (time.perf_counter() - t0) * 1000
        got = [vc.command.to_dict() for vc in report.executable]
        exp = clip.get("expected")
        rows.append({
            "file": clip["file"],
            "reference": clip.get("text", ""),
            "transcript": tr.text,
            "confidence": round(tr.confidence, 3),
            "wer": round(word_error_rate(clip.get("text", ""), tr.text), 3) if clip.get("text") else None,
            "audio_s": round(audio.size / 16000, 2),
            "asr_ms_median": round(float(np.median(times)), 1),
            "parse_validate_ms": round(interp_ms, 3),
            "commands": got,
            "intent_correct": (got == exp) if exp is not None else None,
        })
    asr = np.array([r["asr_ms_median"] for r in rows])
    aud = np.array([r["audio_s"] for r in rows])
    correct = [r["intent_correct"] for r in rows if r["intent_correct"] is not None]
    wers = [r["wer"] for r in rows if r["wer"] is not None]
    summary = {
        "backend": rec.name,
        "selection": sel,
        "machine": f"{platform.system()} {platform.machine()} ({platform.processor() or 'cpu'})",
        "files": len(rows),
        "asr_ms": {"mean": round(float(asr.mean()), 1), "p50": round(float(np.percentile(asr, 50)), 1),
                   "p95": round(float(np.percentile(asr, 95)), 1), "max": round(float(asr.max()), 1)},
        "real_time_factor_mean": round(float((asr / 1000 / aud).mean()), 3),
        "mean_wer": round(float(np.mean(wers)), 3) if wers else None,
        "intent_accuracy": round(sum(correct) / len(correct), 3) if correct else None,
        "endpoint_wait_ms": settings.audio.vad_hangover_ms,
        "estimated_speech_end_to_command_ms_p50": round(float(np.percentile(asr, 50)) + settings.audio.vad_hangover_ms, 1),
    }
    out = {"summary": summary, "clips": rows}
    if realtime:
        out["realtime_engine"] = _realtime(folder, clips, settings, pipe, rec)
        summary["realtime_speech_end_to_command_ms"] = out["realtime_engine"].get("speech_end_to_command_ms")
    return out


def _realtime(folder, clips, settings, pipe, rec) -> dict:
    from .voice.engine import VoiceEngine
    from .voice.sources import FileSource

    parts = [resample(*read_wav(folder / c["file"]), 16000) for c in clips]
    gap = np.zeros(int(1.0 * 16000), dtype=np.float32)
    audio = np.concatenate([x for p in parts for x in (gap, p)] + [gap])
    eng = VoiceEngine(FileSource(audio=audio, realtime=True), rec, pipe.parser, pipe.validator, settings)
    eng.start()
    eng.wait_until_idle(timeout=audio.size / 16000 + 60)
    eng.stop()
    return eng.latency.summary()
