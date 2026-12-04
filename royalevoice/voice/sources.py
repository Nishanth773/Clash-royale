"""Audio sources: live microphone and WAV file (for tests and benchmarks).

Both deliver mono float32 chunks at the recogniser's sample rate through
the same small interface, so the engine never knows which one it has.
"""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path
from typing import Optional, Protocol, Union

import numpy as np

from .audio import read_wav, resample
from .devices import InputDevice, MicrophoneError, _sd, select_input_device


class AudioSource(Protocol):
    sample_rate: int

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def read(self, timeout: float = 0.1) -> Optional[np.ndarray]: ...
    @property
    def finished(self) -> bool: ...


class MicrophoneSource:
    """Continuous capture on a PortAudio callback thread.

    The callback only copies data into a bounded queue; all processing
    happens elsewhere, so capture never stalls. If the consumer falls
    behind, the oldest audio is dropped and counted in ``overflows``.
    """

    def __init__(
        self,
        device: Optional[Union[int, str]] = None,
        sample_rate: int = 16000,
        block_ms: int = 30,
        max_queue_s: float = 10.0,
    ) -> None:
        self.sample_rate = sample_rate
        self.block_ms = block_ms
        self.device: InputDevice = select_input_device(device)
        self._sd = _sd()
        self._capture_rate = self._pick_rate()
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=max(4, int(max_queue_s * 1000 / block_ms)))
        self._stream = None
        self.overflows = 0
        self.status_errors = 0
        self._stopped = threading.Event()

    def _pick_rate(self) -> int:
        try:
            self._sd.check_input_settings(device=self.device.index, channels=1, samplerate=self.sample_rate, dtype="float32")
            return self.sample_rate
        except Exception:
            return int(self.device.default_samplerate)  # resample later

    def _callback(self, indata, frames, time_info, status) -> None:  # PortAudio thread
        if status:
            self.status_errors += 1
        chunk = np.array(indata[:, 0], dtype=np.float32, copy=True)
        try:
            self._q.put_nowait(chunk)
        except queue.Full:
            self.overflows += 1
            try:
                self._q.get_nowait()
                self._q.put_nowait(chunk)
            except (queue.Empty, queue.Full):
                pass

    def start(self) -> None:
        try:
            self._stream = self._sd.InputStream(
                device=self.device.index,
                channels=1,
                samplerate=self._capture_rate,
                dtype="float32",
                blocksize=int(self._capture_rate * self.block_ms / 1000),
                latency="low",
                callback=self._callback,
            )
            self._stream.start()
        except Exception as e:
            raise MicrophoneError(f"cannot open microphone '{self.device.name}': {e}") from e
        self._stopped.clear()

    def stop(self) -> None:
        self._stopped.set()
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None

    def read(self, timeout: float = 0.1) -> Optional[np.ndarray]:
        try:
            chunk = self._q.get(timeout=timeout)
        except queue.Empty:
            return None
        if self._capture_rate != self.sample_rate:
            chunk = resample(chunk, self._capture_rate, self.sample_rate)
        return chunk

    @property
    def finished(self) -> bool:
        return self._stopped.is_set()


class FileSource:
    """Replays a WAV file as if it were a microphone.

    realtime=True paces chunks at wall-clock speed (honest latency numbers);
    realtime=False feeds as fast as possible (unit tests).
    """

    def __init__(
        self,
        path: Union[str, Path, None] = None,
        sample_rate: int = 16000,
        block_ms: int = 30,
        realtime: bool = True,
        audio: Optional[np.ndarray] = None,
        trailing_silence_s: float = 1.0,
    ) -> None:
        self.sample_rate = sample_rate
        if audio is None:
            if path is None:
                raise ValueError("FileSource needs a path or an audio array")
            data, sr = read_wav(path)
            audio = resample(data, sr, sample_rate)
        self._audio = np.concatenate([audio.astype(np.float32), np.zeros(int(trailing_silence_s * sample_rate), np.float32)])
        self._block = int(sample_rate * block_ms / 1000)
        self._pos = 0
        self._realtime = realtime
        self._t0: Optional[float] = None

    def start(self) -> None:
        self._t0 = time.perf_counter()
        self._pos = 0

    def stop(self) -> None:
        self._pos = self._audio.size

    def read(self, timeout: float = 0.1) -> Optional[np.ndarray]:
        if self._pos >= self._audio.size:
            return None
        if self._realtime and self._t0 is not None:
            due = self._t0 + (self._pos + self._block) / self.sample_rate
            wait = due - time.perf_counter()
            if wait > 0:
                time.sleep(min(wait, timeout))
                if time.perf_counter() < due:
                    return None
        chunk = self._audio[self._pos : self._pos + self._block]
        self._pos += self._block
        return chunk

    @property
    def finished(self) -> bool:
        return self._pos >= self._audio.size


__all__ = ["AudioSource", "MicrophoneSource", "FileSource", "MicrophoneError"]
