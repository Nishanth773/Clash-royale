"""Real speech-model tests. They download nothing: they run only when a
model is already available locally, and are skipped otherwise.

    set ROYALEVOICE_WHISPER_MODEL=base.en      (downloaded once by `royalevoice bench`)
    set ROYALEVOICE_VOSK_MODEL=C:\\models\\vosk-model-small-en-us-0.15
"""

from __future__ import annotations

import json
import os

import pytest

from royalevoice.app import build_pipeline, vosk_phrases
from royalevoice.config.settings import RecognizerSettings, Settings
from royalevoice.voice.audio import read_wav, resample
from royalevoice.voice.preprocess import prepare_utterance
from royalevoice.voice.recognizer import FasterWhisperRecognizer, RecognizerUnavailable, VoskRecognizer


def _clips(tts_dir):
    m = json.loads((tts_dir / "manifest.json").read_text())
    for c in m["clips"]:
        a, sr = read_wav(tts_dir / c["file"])
        yield c, prepare_utterance(resample(a, sr, 16000), 16000, denoise=False)


def _check(rec, tts_dir):
    pipe = build_pipeline(Settings())
    correct = 0
    total = 0
    for c, audio in _clips(tts_dir):
        tr = rec.transcribe(audio)
        assert 0.0 <= tr.confidence <= 1.0
        assert tr.latency_ms > 0
        got = [vc.command.to_dict() for vc in pipe.interpret(tr.text, tr.confidence).executable]
        correct += got == c["expected"]
        total += 1
    # synthetic voice: require most, not all
    assert correct / total >= 0.7, f"{correct}/{total}"


@pytest.mark.slow
def test_faster_whisper_on_samples(tts_dir):
    model = os.environ.get("ROYALEVOICE_WHISPER_MODEL")
    if not model:
        pytest.skip("set ROYALEVOICE_WHISPER_MODEL to run")
    try:
        pipe = build_pipeline(Settings())
        rec = FasterWhisperRecognizer(model, RecognizerSettings(), pipe.catalog.vocabulary())
    except RecognizerUnavailable as e:
        pytest.skip(str(e))
    _check(rec, tts_dir)


@pytest.mark.slow
def test_vosk_on_samples(tts_dir):
    path = os.environ.get("ROYALEVOICE_VOSK_MODEL")
    if not path:
        pytest.skip("set ROYALEVOICE_VOSK_MODEL to run")
    pipe = build_pipeline(Settings())
    rec = VoskRecognizer(path, vosk_phrases(pipe))
    _check(rec, tts_dir)


def test_missing_vosk_model_gives_clear_error():
    with pytest.raises(RecognizerUnavailable, match="model folder not found"):
        VoskRecognizer("/definitely/not/here")
