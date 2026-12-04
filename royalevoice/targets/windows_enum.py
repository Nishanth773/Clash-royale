"""Read-only list of top-level desktop windows (title, class, process, rectangles, state).

Never sends input. Windows: EnumWindows + psutil. Linux/X11 (developer machines): xdotool.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Optional

from ..vision.geometry import Rect


@dataclass
class WindowRecord:
    handle: str
    title: str
    exe: Optional[str] = None  # process executable name, e.g. "crosvm.exe"
    pid: Optional[int] = None
    cls: Optional[str] = None
    rect: Optional[Rect] = None  # whole window, desktop pixels
    client: Optional[Rect] = None  # client area (what is captured), desktop pixels
    minimised: bool = False
    visible: bool = True
    foreground: bool = False
    extra: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"handle": self.handle, "title": self.title, "exe": self.exe, "pid": self.pid, "class": self.cls,
                "rect": self.rect.to_dict() if self.rect else None,
                "client": self.client.to_dict() if self.client else None,
                "minimised": self.minimised, "visible": self.visible, "foreground": self.foreground}


def list_windows() -> list[WindowRecord]:
    if sys.platform.startswith("win"):
        return _list_win32()
    if sys.platform.startswith("linux"):
        return _list_xdotool()
    return []


def _list_win32() -> list[WindowRecord]:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    fg = int(user32.GetForegroundWindow() or 0)
    out: list[WindowRecord] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        visible, iconic = bool(user32.IsWindowVisible(hwnd)), bool(user32.IsIconic(hwnd))
        if not visible and not iconic:
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return True
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        rc, crc, pt = wintypes.RECT(), wintypes.RECT(), wintypes.POINT(0, 0)
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        user32.GetClientRect(hwnd, ctypes.byref(crc))
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            exe = psutil.Process(pid.value).name()
        except Exception:
            exe = None
        out.append(WindowRecord(
            str(int(hwnd)), buf.value, exe, pid.value, cls.value,
            Rect(rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top),
            Rect(pt.x, pt.y, crc.right - crc.left, crc.bottom - crc.top), iconic, visible, int(hwnd) == fg))
        return True

    user32.EnumWindows(proto(cb), 0)
    return out


def _list_xdotool() -> list[WindowRecord]:
    if not shutil.which("xdotool"):
        return []

    def run(*a):
        try:
            return subprocess.run(["xdotool", *a], capture_output=True, text=True, timeout=3).stdout
        except Exception:
            return ""

    fg = run("getwindowfocus").strip()
    out = []
    for w in set(run("search", "--classname", ".").split()) | set(run("search", "--name", ".").split()):
        title = run("getwindowname", w).rstrip("\n")
        g = dict(x.split("=", 1) for x in run("getwindowgeometry", "--shell", w).splitlines() if "=" in x)
        try:
            r = Rect(int(g["X"]), int(g["Y"]), int(g["WIDTH"]), int(g["HEIGHT"]))
        except (KeyError, ValueError):
            continue
        if not title or r.w < 50 or r.h < 50:
            continue
        out.append(WindowRecord(w, title, None, None, None, r, r, False, True, w == fg))
    return out
