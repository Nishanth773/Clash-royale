"""Audio pipeline tests: VAD, preprocessing, sources and the threaded engine.

Speech recognition is replaced by a scripted fake here so these tests run
anywhere; tests/test_recognizer_integration.py exercises the real models.
"""

from __future__ import annotations

import json
import threading
import time

import numpy as np
import pytest

from royalevoice.config.settings import AudioSettings, Settings
from royalevoice.models import Transcript
from royalevoice.voice.audio import read_wav, resample, write_wav
from royalevoice.voice.engine import VoiceEngine
from royalevoice.voice.latency import LatencyTracker
from royalevoice.voice.preprocess import HighPassFilter, normalize_gain, prepare_utterance, remove_dc, spectral_gate
from royalevoice.voice.sources import FileSource
from royalevoice.voice.vad import EnergyVAD

SR = 16000
rng = np.random.default_rng(0)


def tone(seconds, amp=0.2, f=220.0):
    t = np.arange(int(seconds * SR)) / SR
    # voiced-ish signal: harmonics + amplitude modulation
    sig = sum(np.sin(2 * np.pi * f * k * t) / k for k in range(1, 6))
    return (amp * sig / 2.3 * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def noise(seconds, amp=0.003):
    return (amp * rng.standard_normal(int(seconds * SR))).astype(np.float32)


def run_vad(audio, settings=None):
    vad = EnergyVAD(settings or AudioSettings())
    out = []
    for i in range(0, audio.size, 480):
        out += vad.process(audio[i : i + 480])
    tail = vad.flush()
    return out + ([tail] if tail else [])


# ---------------------------------------------------------------- VAD
def test_vad_finds_two_phrases_with_timestamps():
    audio = np.concatenate([noise(1.0), tone(0.8) + noise(0.8), noise(1.0), tone(1.2) + noise(1.2), noise(1.0)])
    utts = run_vad(audio)
    assert len(utts) == 2
    assert utts[0].start_time == pytest.approx(1.0, abs=0.3)
    assert utts[0].duration == pytest.approx(0.8, abs=0.4)
    assert utts[1].start_time == pytest.approx(2.8, abs=0.3)


def test_vad_ignores_silence_and_steady_noise():
    assert run_vad(noise(3.0, amp=0.01)) == []
    assert run_vad(np.zeros(SR * 2, dtype=np.float32)) == []


def test_vad_adapts_to_louder_background():
    loud_bg = noise(2.0, amp=0.02)
    speech = tone(0.8, amp=0.3) + noise(0.8, amp=0.02)
    utts = run_vad(np.concatenate([loud_bg, speech, noise(1.0, amp=0.02)]))
    assert len(utts) == 1


def test_vad_drops_clicks_shorter_than_min_speech():
    click = tone(0.1, amp=0.5)
    assert run_vad(np.concatenate([noise(1.0), click, noise(1.0)])) == []


def test_vad_splits_overlong_utterance():
    s = AudioSettings(vad_max_utterance_s=2.0)
    utts = run_vad(np.concatenate([noise(0.5), tone(5.0), noise(1.0)]), s)
    assert len(utts) >= 2


def test_vad_preroll_keeps_first_syllable():
    utts = run_vad(np.concatenate([noise(1.0), tone(0.6), noise(1.0)]))
    assert utts[0].start_time < 1.0  # starts before the speech onset


# ------------------------------------------------------------ preprocessing
def test_highpass_removes_dc_and_rumble():
    hpf = HighPassFilter(80, SR)
    t = np.arange(SR) / SR
    rumble = (0.5 + 0.3 * np.sin(2 * np.pi * 20 * t)).astype(np.float32)
    out = np.concatenate([hpf.process(rumble[i : i + 480]) for i in range(0, SR, 480)])
    assert abs(out[SR // 2 :].mean()) < 0.01
    assert np.abs(out[SR // 2 :]).max() < 0.25


def test_gain_normalisation_and_clip_guard():
    quiet = tone(1.0, amp=0.03)
    y = normalize_gain(quiet, 0.08)
    assert np.sqrt(np.mean(y**2)) == pytest.approx(0.08, rel=0.1)
    loud = tone(1.0, amp=0.99) * 3
    assert np.abs(normalize_gain(loud, 0.5)).max() <= 0.99 + 1e-6


def test_spectral_gate_reduces_noise_keeps_speech():
    clean = tone(1.0, amp=0.2)
    noisy = clean + noise(1.0, amp=0.02)
    out = spectral_gate(noisy, 0.02, SR)
    err_before = np.mean((noisy - clean) ** 2)
    err_after = np.mean((out - clean) ** 2)
    assert err_after < err_before


def test_prepare_utterance_handles_empty_and_dc():
    assert prepare_utterance(np.zeros(0, np.float32), SR).size == 0
    assert abs(remove_dc(np.full(100, 0.3, np.float32)).mean()) < 1e-6


# ------------------------------------------------------------ audio io
def test_wav_roundtrip_and_resample(tmp_path):
    a = tone(0.5)
    write_wav(tmp_path / "x.wav", a, SR)
    b, sr = read_wav(tmp_path / "x.wav")
    assert sr == SR and np.allclose(a, b, atol=1e-3)
    assert resample(b, SR, 48000).size == 24000


# ------------------------------------------------------------ engine
class ScriptedRecognizer:
    """Stands in for Whisper: returns scripted transcripts, one per utterance."""

    name = "scripted-fake"

    def __init__(self, texts, confidence=0.9, delay_s=0.0):
        self.texts = list(texts)
        self.confidence = confidence
        self.delay_s = delay_s
        self.calls = []

    def transcribe(self, audio, sample_rate=16000, start_offset=0.0):
        self.calls.append(audio.size / sample_rate)
        time.sleep(self.delay_s)
        text = self.texts.pop(0) if self.texts else ""
        d = audio.size / sample_rate
        return Transcript(text, self.confidence, start_offset, start_offset + d, [], self.name, self.delay_s * 1000, d)


def _engine(audio, texts, parser, validator, realtime=False, delay_s=0.0):
    results = []
    rec = ScriptedRecognizer(texts, delay_s=delay_s)
    eng = VoiceEngine(FileSource(audio=audio, realtime=realtime), rec, parser, validator, Settings(),
                      on_result=results.append)
    return eng, rec, results


def test_engine_end_to_end_with_background_threads(parser, validator):
    audio = np.concatenate([noise(0.5), tone(0.8), noise(1.0), tone(0.6), noise(1.0), tone(0.5), noise(0.5)])
    eng, rec, results = _engine(audio, [
        "Drop Valkyrie in the middle, then Fireball the right bridge",
        "pause",
        "resume",
    ], parser, validator)
    eng.start()
    assert eng.wait_until_idle(10)
    eng.stop()
    assert eng.errors == []
    assert len(results) == 3
    first = results[0]
    assert [vc.command.to_dict() for vc in first.report.executable] == [
        {"action": "deploy", "card": "Valkyrie", "position": "center"},
        {"action": "deploy", "card": "Fireball", "position": "right_bridge"},
    ]
    assert results[1].paused is True
    assert results[2].paused is False
    assert {"asr_ms", "total_ms"} <= set(eng.latency.summary())


def test_engine_on_synthetic_speech_files(parser, validator, tts_dir):
    """Real speech audio (espeak-ng) through capture+VAD; one utterance per clip."""
    manifest = json.loads((tts_dir / "manifest.json").read_text())
    clips = manifest["clips"][:4]
    parts = []
    for c in clips:
        a, sr = read_wav(tts_dir / c["file"])
        parts += [noise(0.8), resample(a, sr, SR)]
    audio = np.concatenate(parts + [noise(1.0)])
    eng, rec, results = _engine(audio, [c["text"] for c in clips], parser, validator)
    eng.start()
    assert eng.wait_until_idle(20)
    eng.stop()
    assert len(results) == len(clips), [r.transcript.text for r in results]
    for r, c in zip(results, clips):
        assert [vc.command.to_dict() for vc in r.report.executable] == c["expected"]


def test_engine_listener_errors_do_not_kill_engine(parser, validator):
    audio = np.concatenate([noise(0.5), tone(0.6), noise(1.0), tone(0.6), noise(0.8)])
    eng, rec, results = _engine(audio, ["pause", "resume"], parser, validator)

    def bad(_):
        raise RuntimeError("listener bug")

    eng.add_listener(bad)
    eng.start()
    assert eng.wait_until_idle(10)
    eng.stop()
    assert len(results) == 2
    assert len(eng.errors) == 2


def test_engine_recognizer_failure_is_reported(parser, validator):
    class Broken:
        name = "broken"

        def transcribe(self, *a, **k):
            raise RuntimeError("model crashed")

    errors = []
    audio = np.concatenate([noise(0.5), tone(0.6), noise(1.0)])
    eng = VoiceEngine(FileSource(audio=audio, realtime=False), Broken(), parser, validator, Settings(),
                      on_error=errors.append)
    eng.start()
    assert eng.wait_until_idle(10)
    eng.stop()
    assert len(errors) == 1 and "model crashed" in str(errors[0])


def test_engine_caller_thread_stays_responsive(parser, validator):
    """A slow recogniser must not block the thread that started the engine."""
    audio = np.concatenate([noise(0.3), tone(0.5), noise(0.8)])
    eng, rec, results = _engine(audio, ["knight middle"], parser, validator, delay_s=0.5)
    t0 = time.perf_counter()
    eng.start()
    assert time.perf_counter() - t0 < 0.1
    assert eng.wait_until_idle(10)
    eng.stop()
    assert results[0].latency.asr_ms >= 500


def test_realtime_latency_is_measured(parser, validator):
    audio = np.concatenate([noise(0.3), tone(0.5), noise(0.8)])
    eng, rec, results = _engine(audio, ["knight middle"], parser, validator, realtime=True)
    eng.start()
    assert eng.wait_until_idle(10)
    eng.stop()
    lat = results[0].latency
    assert lat.total_ms < 200  # fake ASR: this is VAD hand-off + parse + validate only
    assert lat.speech_end_to_command_ms == pytest.approx(lat.total_ms + 350)


def test_latency_tracker_export(tmp_path):
    from royalevoice.voice.latency import LatencyRecord

    t = LatencyTracker()
    for i in range(5):
        t.add(LatencyRecord(1.0, 350, 1, 1, 100 + i, 0.1, 0.05, 110 + i, "x", "knight"))
    s = t.summary()
    assert s["count"] == 5 and s["asr_ms"]["p50"] == 102
    assert t.export(tmp_path / "l.csv").read_text().startswith("utterance_s")
    assert json.loads(t.export(tmp_path / "l.json").read_text())["summary"]["count"] == 5


def test_engine_stop_pauses(parser, validator):
    audio = np.concatenate([noise(0.5), tone(0.6), noise(1.0)])
    eng, rec, results = _engine(audio, ["stop"], parser, validator)
    eng.start()
    assert eng.wait_until_idle(10)
    eng.stop()
    assert results[0].paused is True
    assert results[0].dispatch[0].command.action.value == "stop"
