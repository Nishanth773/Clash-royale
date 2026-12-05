"""Screen capture of the simulator window (MSS), plus replay of saved screenshots.

- Finds the simulator window by title (Windows: Win32 API; Linux: xdotool
  if installed). If the window can't be located, it captures the whole
  monitor and the screen detector finds the game inside the image.
- Runs on its own thread at a configurable frame rate, keeps a ring buffer
  of timestamped frames, notices resolution / window-size changes and
  counts capture errors instead of crashing.
"""

from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol, Union

import numpy as np

from .geometry import Rect

log = logging.getLogger(__name__)

WINDOW_TITLE = "RoyaleVoice Training Simulator"


class CaptureError(RuntimeError):
    pass


@dataclass
class Frame:
    image: np.ndarray  # BGR, uint8, (H, W, 3)
    timestamp: float  # time.time() when grabbed
    index: int
    source: str  # "window" | "monitor" | "file:<name>"
    origin: tuple[int, int] = (0, 0)  # screen position of image pixel (0, 0)
    grab_ms: float = 0.0
    meta: dict = field(default_factory=dict)

    @property
    def size(self) -> tuple[int, int]:
        return self.image.shape[1], self.image.shape[0]


class FrameSource(Protocol):
    def grab(self) -> Frame: ...
    def close(self) -> None: ...


# --------------------------------------------------------------------- window
def find_window(title: str = WINDOW_TITLE) -> Optional[Rect]:
    """Screen rectangle of the window's CLIENT area, or None."""
    try:
        if sys.platform.startswith("win"):
            return _find_window_win32(title)
        if shutil.which("xdotool"):
            return _find_window_xdotool(title)
    except Exception as e:  # never let window lookup crash capture
        log.debug("window lookup failed: %s", e)
    return None


def _find_window_win32(title: str) -> Optional[Rect]:
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    try:  # physical pixels on high-DPI screens
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    hwnd = user32.FindWindowW(None, title)
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    # Both corners through ClientToScreen: for a window that is not DPI aware (pygame, by
    # default) GetClientRect returns its unscaled size, while ClientToScreen returns real
    # screen pixels. Using the raw size cut the bottom (hand and elixir) off at 125% scaling.
    pt = wintypes.POINT(rc.left, rc.top)
    br = wintypes.POINT(rc.right, rc.bottom)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    user32.ClientToScreen(hwnd, ctypes.byref(br))
    w, h = br.x - pt.x, br.y - pt.y
    return Rect(pt.x, pt.y, w, h) if w > 0 and h > 0 else None


def _find_window_xdotool(title: str) -> Optional[Rect]:
    run = lambda *a: subprocess.run(["xdotool", *a], capture_output=True, text=True, timeout=2).stdout  # noqa: E731
    ids = run("search", "--name", title).split()
    if not ids:  # "--name" misses SDL windows on some X servers: list by class, compare titles exactly
        ids = [w for w in run("search", "--classname", ".").split() if run("getwindowname", w).rstrip("\n") == title]
    if not ids:
        return None
    geo = subprocess.run(["xdotool", "getwindowgeometry", "--shell", ids[-1]], capture_output=True, text=True, timeout=2)
    vals = dict(line.split("=", 1) for line in geo.stdout.splitlines() if "=" in line)
    return Rect(int(vals["X"]), int(vals["Y"]), int(vals["WIDTH"]), int(vals["HEIGHT"]))


# --------------------------------------------------------------------- sources
class MSSSource:
    """Grabs the simulator window (or a fixed region, or a monitor)."""

    def __init__(self, title: Optional[str] = WINDOW_TITLE, region: Optional[Rect] = None,
                 monitor: int = 1, relocate_every_s: float = 1.0) -> None:
        try:
            import mss
        except ImportError as e:
            raise CaptureError("mss not installed: pip install mss") from e
        self._mss = getattr(mss, "MSS", None)() if hasattr(mss, "MSS") else mss.mss()
        self.title = title
        self.region = region
        self.monitor = monitor
        self.relocate_every_s = relocate_every_s
        self._win: Optional[Rect] = None
        self._last_lookup = 0.0
        self._index = 0

    def _target(self) -> tuple[dict, str]:
        if self.region is not None:
            r = self.region
            return {"left": r.x, "top": r.y, "width": r.w, "height": r.h}, "region"
        now = time.monotonic()
        if self.title and (self._win is None or now - self._last_lookup > self.relocate_every_s):
            self._win = find_window(self.title)
            self._last_lookup = now
        if self._win is not None:
            r = self._win
            return {"left": r.x, "top": r.y, "width": r.w, "height": r.h}, "window"
        mons = self._mss.monitors
        if self.monitor >= len(mons):
            raise CaptureError(f"monitor {self.monitor} not found ({len(mons) - 1} available)")
        return dict(mons[self.monitor]), "monitor"

    def grab(self) -> Frame:
        target, kind = self._target()
        t0 = time.perf_counter()
        try:
            shot = self._mss.grab(target)
        except Exception as e:
            self._win = None  # window may have moved or closed: look it up again
            raise CaptureError(f"screen grab failed: {e}") from e
        img = np.asarray(shot)[:, :, :3]  # BGRA -> BGR (view)
        img = np.ascontiguousarray(img)
        ms = (time.perf_counter() - t0) * 1000
        self._index += 1
        return Frame(img, time.time(), self._index, kind, (target["left"], target["top"]), ms)

    def close(self) -> None:
        try:
            self._mss.close()
        except Exception:
            pass


class ImageFolderSource:
    """Replays prerecorded screenshots (PNG/JPG) for offline testing.

    A sidecar JSON with the same name (written by the simulator's S key) is
    attached as ``frame.meta['ground_truth']`` for evaluation only.
    """

    def __init__(self, path: Union[str, Path], loop: bool = False) -> None:
        import cv2

        self._cv2 = cv2
        p = Path(path)
        self.files = sorted([p]) if p.is_file() else sorted(
            f for f in p.iterdir() if f.suffix.lower() in (".png", ".jpg", ".jpeg", ".bmp"))
        if not self.files:
            raise CaptureError(f"no images found in {path}")
        self.loop = loop
        self._i = 0
        self._index = 0

    def grab(self) -> Frame:
        if self._i >= len(self.files):
            if not self.loop:
                raise StopIteration
            self._i = 0
        f = self.files[self._i]
        self._i += 1
        t0 = time.perf_counter()
        img = self._cv2.imread(str(f), self._cv2.IMREAD_COLOR)
        if img is None:
            raise CaptureError(f"cannot read image {f}")
        meta = {}
        side = f.with_suffix(".json")
        if side.exists():
            import json

            meta["ground_truth"] = json.loads(side.read_text())
        self._index += 1
        return Frame(img, time.time(), self._index, f"file:{f.name}", (0, 0), (time.perf_counter() - t0) * 1000, meta)

    def close(self) -> None:
        pass


class ArraySource:
    """Frames from numpy arrays (tests)."""

    def __init__(self, images: list[np.ndarray], loop: bool = False) -> None:
        self.images = images
        self.loop = loop
        self._i = 0
        self._index = 0

    def grab(self) -> Frame:
        if self._i >= len(self.images):
            if not self.loop:
                raise StopIteration
            self._i = 0
        img = self.images[self._i]
        self._i += 1
        self._index += 1
        return Frame(img, time.time(), self._index, "array")

    def close(self) -> None:
        pass


# --------------------------------------------------------------------- capture loop
class ScreenCapture:
    """Background capture thread with a timestamped ring buffer."""

    def __init__(self, source: FrameSource, fps: float = 10.0, buffer_size: int = 30) -> None:
        if fps <= 0:
            raise ValueError("fps must be > 0")
        self.source = source
        self.fps = fps
        self.buffer: deque[Frame] = deque(maxlen=buffer_size)
        self._lock = threading.Lock()
        self._new = threading.Condition(self._lock)
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.errors = 0
        self.last_error: Optional[str] = None
        self.frames = 0
        self.resolution: Optional[tuple[int, int]] = None
        self.resize_events: list[tuple[float, tuple[int, int], tuple[int, int]]] = []
        self.finished = False
        self._listeners: list[Callable[[Frame], None]] = []

    def add_listener(self, cb: Callable[[Frame], None]) -> None:
        self._listeners.append(cb)

    def set_fps(self, fps: float) -> None:
        if fps <= 0:
            raise ValueError("fps must be > 0")
        self.fps = fps

    def grab_once(self) -> Frame:
        frame = self.source.grab()
        self._record(frame)
        return frame

    def _record(self, frame: Frame) -> None:
        size = frame.size
        if self.resolution is not None and size != self.resolution:
            self.resize_events.append((frame.timestamp, self.resolution, size))
        self.resolution = size
        with self._new:
            self.buffer.append(frame)
            self.frames += 1
            self._new.notify_all()
        for cb in list(self._listeners):
            try:
                cb(frame)
            except Exception as e:
                log.exception("capture listener failed: %s", e)

    def start(self) -> None:
        if self._thread:
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="rv-capture-screen", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._thread = None
        self.source.close()

    def _loop(self) -> None:
        next_t = time.perf_counter()
        while not self._stop.is_set():
            try:
                frame = self.source.grab()
                self._record(frame)
            except StopIteration:
                self.finished = True
                with self._new:
                    self._new.notify_all()
                return
            except Exception as e:
                self.errors += 1
                self.last_error = str(e)
                if self.errors <= 3 or self.errors % 100 == 0:  # don't flood the console while waiting
                    log.warning("capture error #%d: %s", self.errors, e)
                time.sleep(min(1.0, 0.05 * self.errors))
            next_t += 1.0 / self.fps
            delay = next_t - time.perf_counter()
            if delay > 0:
                self._stop.wait(delay)
            else:
                next_t = time.perf_counter()  # running behind: don't try to catch up

    def latest(self) -> Optional[Frame]:
        with self._lock:
            return self.buffer[-1] if self.buffer else None

    def wait_for_frame(self, after_index: int = 0, timeout: float = 1.0) -> Optional[Frame]:
        deadline = time.monotonic() + timeout
        with self._new:
            while True:
                if self.buffer and self.buffer[-1].index > after_index:
                    return self.buffer[-1]
                if self.finished:
                    return None
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._new.wait(left)
