"""Audio preprocessing and noise handling.

Deliberately simple and fast (well under 1 ms per 30 ms frame):
- DC offset removal
- first-order high-pass filter (removes rumble, fan and desk noise)
- utterance gain normalisation with a clipping guard
- spectral-floor noise reduction using the VAD's noise estimate
"""

from __future__ import annotations

import numpy as np


class HighPassFilter:
    """Streaming first-order high-pass filter (keeps state across frames)."""

    def __init__(self, cutoff_hz: float, sample_rate: int) -> None:
        rc = 1.0 / (2 * np.pi * max(cutoff_hz, 1e-3))
        dt = 1.0 / sample_rate
        self.alpha = rc / (rc + dt)
        self._prev_x = 0.0
        self._prev_y = 0.0

    def process(self, x: np.ndarray) -> np.ndarray:
        y = np.empty_like(x, dtype=np.float32)
        a, px, py = self.alpha, self._prev_x, self._prev_y
        # vectorised form of y[n] = a*(y[n-1] + x[n] - x[n-1]) via lfilter-free loop over a small frame
        for i in range(x.size):
            py = a * (py + x[i] - px)
            px = x[i]
            y[i] = py
        self._prev_x, self._prev_y = float(px), float(py)
        return y

    def reset(self) -> None:
        self._prev_x = self._prev_y = 0.0


def remove_dc(x: np.ndarray) -> np.ndarray:
    return (x - np.mean(x)).astype(np.float32) if x.size else x


def normalize_gain(x: np.ndarray, target_rms: float = 0.08, max_gain: float = 20.0) -> np.ndarray:
    """Scale speech to a consistent loudness; never amplify more than max_gain."""
    if x.size == 0:
        return x
    rms = float(np.sqrt(np.mean(np.square(x, dtype=np.float64))))
    if rms < 1e-6:
        return x
    gain = min(target_rms / rms, max_gain)
    y = x * gain
    peak = float(np.max(np.abs(y)))
    if peak > 0.99:
        y = y * (0.99 / peak)
    return y.astype(np.float32)


def spectral_gate(x: np.ndarray, noise_rms: float, sample_rate: int, strength: float = 1.5) -> np.ndarray:
    """Light spectral subtraction against a flat noise floor estimate.

    Uses the noise RMS the VAD tracked during silence. Conservative on
    purpose: over-aggressive denoising hurts recognition more than noise.
    """
    if x.size < 512 or noise_rms <= 0:
        return x
    n_fft = 512
    hop = 256
    win = np.hanning(n_fft).astype(np.float32)
    # pad half a window on both sides so every real sample is covered by two
    # frames (otherwise the overlap-add normalisation blows up at the edges)
    half = n_fft // 2
    body = x.size + 2 * half
    pad = (-(body - n_fft)) % hop
    xp = np.concatenate([np.zeros(half, np.float32), x, np.zeros(half + pad, np.float32)])
    frames = np.lib.stride_tricks.sliding_window_view(xp, n_fft)[::hop] * win
    spec = np.fft.rfft(frames, axis=1)
    mag = np.abs(spec)
    # noise magnitude per bin for white noise of given RMS with hann window
    noise_mag = noise_rms * np.sqrt(np.sum(win**2)) * strength
    gain = np.clip((mag - noise_mag) / np.maximum(mag, 1e-9), 0.15, 1.0)
    out_frames = np.fft.irfft(spec * gain, n=n_fft, axis=1) * win
    out = np.zeros(xp.size, dtype=np.float64)
    norm = np.zeros(xp.size, dtype=np.float64)
    for i, f in enumerate(out_frames):
        s = i * hop
        out[s : s + n_fft] += f
        norm[s : s + n_fft] += win**2
    out = out / np.maximum(norm, 1e-6)
    return out[half : half + x.size].astype(np.float32)


def prepare_utterance(
    audio: np.ndarray, sample_rate: int, noise_rms: float = 0.0, target_rms: float = 0.08, denoise: bool = True
) -> np.ndarray:
    """Full chain applied to a finished utterance before recognition."""
    y = remove_dc(audio)
    if denoise and noise_rms > 0:
        y = spectral_gate(y, noise_rms, sample_rate)
    return normalize_gain(y, target_rms)
