"""Runtime settings with safe defaults. Loaded from an optional JSON file."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Optional


def default_user_dir() -> Path:
    """Per-user folder for aliases and settings (APPDATA on Windows)."""
    env = os.environ.get("ROYALEVOICE_HOME")
    if env:
        return Path(env)
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(base) / "RoyaleVoice"
    return Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "royalevoice"


@dataclass
class AudioSettings:
    device: Optional[str] = None  # name substring or index; None = system default
    sample_rate: int = 16000  # rate the recognizer expects
    frame_ms: int = 30
    # VAD
    vad_start_frames: int = 3  # consecutive speech frames to start (90 ms)
    vad_hangover_ms: int = 350  # silence that ends an utterance; main latency knob
    vad_preroll_ms: int = 240
    vad_min_speech_ms: int = 200
    vad_max_utterance_s: float = 8.0
    vad_threshold_ratio: float = 3.0  # speech if rms > noise_floor * ratio
    vad_min_rms: float = 0.006  # absolute floor so silence never triggers
    vad_calibration_ms: int = 300  # background level is learned during the first 300 ms
    # preprocessing
    highpass_hz: float = 80.0
    target_rms: float = 0.08


@dataclass
class RecognizerSettings:
    backend: str = "auto"  # auto | faster-whisper | vosk
    whisper_model: str = "base.en"  # tiny.en | base.en | small.en, or a local path
    whisper_fallback_model: str = "tiny.en"
    whisper_compute_type: str = "int8"
    whisper_device: str = "cpu"  # cpu | cuda
    whisper_beam_size: int = 1
    whisper_threads: int = 0  # 0 = library default
    word_timestamps: bool = False
    vosk_model_path: Optional[str] = None
    vosk_use_grammar: bool = True
    # Auto-select: pick the bigger model only if it transcribes a 2 s clip within this.
    auto_latency_budget_ms: float = 600.0


@dataclass
class ValidationSettings:
    min_asr_confidence: float = 0.55
    min_card_score: float = 0.86
    min_position_score: float = 0.86
    # Pause and cancel only ever stop things, so they act on less certain speech.
    min_stop_confidence: float = 0.40


@dataclass
class CloudFallbackSettings:
    """Optional text-only Gemini fallback. OFF by default; never real-time critical."""

    enabled: bool = False
    model: str = "gemini-2.5-flash"
    api_key_env: str = "GEMINI_API_KEY"
    timeout_s: float = 4.0


@dataclass
class Settings:
    audio: AudioSettings = field(default_factory=AudioSettings)
    recognizer: RecognizerSettings = field(default_factory=RecognizerSettings)
    validation: ValidationSettings = field(default_factory=ValidationSettings)
    cloud_fallback: CloudFallbackSettings = field(default_factory=CloudFallbackSettings)
    user_dir: str = field(default_factory=lambda: str(default_user_dir()))

    @property
    def user_aliases_path(self) -> Path:
        return Path(self.user_dir) / "aliases.json"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Settings":
        s = cls()
        for section in ("audio", "recognizer", "validation", "cloud_fallback"):
            obj = getattr(s, section)
            known = {f.name for f in fields(obj)}
            for k, v in (data.get(section) or {}).items():
                if k not in known:
                    raise ValueError(f"unknown setting {section}.{k}")
                setattr(obj, k, v)
        if "user_dir" in data:
            s.user_dir = data["user_dir"]
        return s

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "Settings":
        path = Path(path) if path else default_user_dir() / "settings.json"
        if not path.exists():
            return cls()
        with open(path, encoding="utf-8") as f:
            return cls.from_dict(json.load(f))

    def save(self, path: Optional[Path] = None) -> Path:
        path = Path(path) if path else Path(self.user_dir) / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)
        return path
