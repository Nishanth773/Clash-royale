"""Microphone discovery and selection (via sounddevice / PortAudio)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Union


class MicrophoneError(RuntimeError):
    pass


@dataclass
class InputDevice:
    index: int
    name: str
    channels: int
    default_samplerate: float
    hostapi: str
    is_default: bool


def _sd():
    try:
        import sounddevice as sd  # noqa: WPS433
    except (ImportError, OSError) as e:  # OSError: PortAudio library missing
        raise MicrophoneError(
            f"sounddevice/PortAudio is not available ({e}). Install with: pip install sounddevice"
        ) from e
    return sd


def list_input_devices() -> list[InputDevice]:
    sd = _sd()
    try:
        devices = sd.query_devices()
        hostapis = sd.query_hostapis()
        default_in = sd.default.device[0] if sd.default.device else -1
    except Exception as e:  # PortAudioError
        raise MicrophoneError(f"cannot query audio devices: {e}") from e
    out = []
    for i, d in enumerate(devices):
        if d.get("max_input_channels", 0) > 0:
            out.append(
                InputDevice(
                    index=i,
                    name=d["name"],
                    channels=d["max_input_channels"],
                    default_samplerate=float(d["default_samplerate"]),
                    hostapi=hostapis[d["hostapi"]]["name"],
                    is_default=(i == default_in),
                )
            )
    return out


def select_input_device(spec: Optional[Union[int, str]] = None) -> InputDevice:
    """Pick by index, by case-insensitive name substring, or the system default.

    On Windows the same mic shows up once per host API (MME, DirectSound,
    WASAPI...). For a name match we prefer WASAPI, then the rest, because
    WASAPI has the lowest input latency.
    """
    devices = list_input_devices()
    if not devices:
        raise MicrophoneError("no input (microphone) devices found")
    if spec is None or spec == "":
        for d in devices:
            if d.is_default:
                return d
        return devices[0]
    if isinstance(spec, int) or (isinstance(spec, str) and spec.isdigit()):
        idx = int(spec)
        for d in devices:
            if d.index == idx:
                return d
        raise MicrophoneError(f"no input device with index {idx}")
    matches = [d for d in devices if str(spec).lower() in d.name.lower()]
    if not matches:
        names = ", ".join(f"[{d.index}] {d.name}" for d in devices)
        raise MicrophoneError(f"no input device matching '{spec}'. Available: {names}")
    rank = {"Windows WASAPI": 0, "Windows WDM-KS": 2, "Windows DirectSound": 1, "MME": 3}
    matches.sort(key=lambda d: rank.get(d.hostapi, 1))
    return matches[0]
