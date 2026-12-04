"""Shared fakes for tests that drive the Phase 1 voice engine without a speech model."""
from __future__ import annotations

import time

import numpy as np

from royalevoice.models import Transcript

SR = 16000


def tone(seconds, amp=0.2, f=220.0):
    t = np.arange(int(seconds * SR)) / SR
    # voiced-ish signal: harmonics + amplitude modulation (same as tests/test_voice.py)
    sig = sum(np.sin(2 * np.pi * f * k * t) / k for k in range(1, 6))
    return (amp * sig / 2.3 * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))).astype(np.float32)


def noise(seconds, amp=0.003):
    return (np.random.default_rng(0).standard_normal(int(seconds * SR)) * amp).astype(np.float32)


class ScriptedRecognizer:
    """Stands in for Whisper: returns scripted transcripts, one per utterance."""

    name = "scripted-fake"

    def __init__(self, texts, confidence=0.9):
        self.texts = list(texts)
        self.confidence = confidence

    def transcribe(self, audio, sample_rate=16000, start_offset=0.0):
        text = self.texts.pop(0) if self.texts else ""
        d = audio.size / sample_rate
        return Transcript(text, self.confidence, start_offset, start_offset + d, [], self.name, 0.0, d)
