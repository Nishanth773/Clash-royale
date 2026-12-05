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


def _user32():  # pragma: no cover - Windows only
    """user32 with argument/return types declared: without them ctypes truncates 64-bit
    handles to C int and can't pass POINT by value reliably."""
    import ctypes
    from ctypes import wintypes

    u = ctypes.WinDLL("user32", use_last_error=True)
    H = wintypes.HWND
    u.WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, H, wintypes.LPARAM)
    for name, args, res in (
        ("EnumWindows", [u.WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL),
        ("EnumChildWindows", [H, u.WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL),
        ("IsWindowVisible", [H], wintypes.BOOL), ("IsIconic", [H], wintypes.BOOL),
        ("GetWindowTextLengthW", [H], ctypes.c_int),
        ("GetWindowTextW", [H, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        ("GetClassNameW", [H, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        ("GetWindowRect", [H, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
        ("GetClientRect", [H, ctypes.POINTER(wintypes.RECT)], wintypes.BOOL),
        ("ClientToScreen", [H, ctypes.POINTER(wintypes.POINT)], wintypes.BOOL),
        ("GetWindowThreadProcessId", [H, ctypes.POINTER(wintypes.DWORD)], wintypes.DWORD),
        ("GetForegroundWindow", [], H),
        ("WindowFromPoint", [wintypes.POINT], H),
        ("GetAncestor", [H, wintypes.UINT], H),
    ):
        f = getattr(u, name)
        f.argtypes, f.restype = args, res
    return u


def _set_dpi_aware() -> None:  # pragma: no cover - Windows only
    """Physical pixels, the same coordinates MSS captures in (Qt sets the same mode)."""
    import ctypes

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _cloaked(hwnd) -> bool:  # pragma: no cover - Windows only
    """DWM-cloaked windows (other virtual desktops, suspended UWP apps) report "visible" but
    are not on screen."""
    import ctypes
    from ctypes import wintypes

    try:
        v = wintypes.DWORD(0)
        ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 14, ctypes.byref(v), ctypes.sizeof(v))
        return bool(v.value)
    except Exception:
        return False


def _record_win32(u, hwnd, fg, psutil) -> Optional[WindowRecord]:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    visible, iconic = bool(u.IsWindowVisible(hwnd)), bool(u.IsIconic(hwnd))
    if not visible and not iconic:
        return None
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return None
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    cls = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, cls, 256)
    rc, crc = wintypes.RECT(), wintypes.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rc))
    u.GetClientRect(hwnd, ctypes.byref(crc))
    # both client corners in screen pixels (GetClientRect is not DPI-scaled for unaware windows)
    pt, br = wintypes.POINT(crc.left, crc.top), wintypes.POINT(crc.right, crc.bottom)
    u.ClientToScreen(hwnd, ctypes.byref(pt))
    u.ClientToScreen(hwnd, ctypes.byref(br))
    pid = wintypes.DWORD()
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        exe = psutil.Process(pid.value).name()
    except Exception:
        exe = None
    h = int(hwnd)
    rec = WindowRecord(str(h), buf.value, exe, pid.value, cls.value,
                       Rect(rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top),
                       Rect(pt.x, pt.y, br.x - pt.x, br.y - pt.y), iconic, visible, h == fg)
    rec.extra["cloaked"] = _cloaked(h)
    return rec


def _list_win32() -> list[WindowRecord]:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    import psutil

    _set_dpi_aware()
    u = _user32()
    fg = int(u.GetForegroundWindow() or 0)
    out: list[WindowRecord] = []
    errors: list[str] = []

    def cb(hwnd, _):
        # an exception escaping a ctypes callback makes it return 0, which silently STOPS the
        # enumeration: never let one odd window hide the rest
        try:
            rec = _record_win32(u, hwnd, fg, psutil)
            if rec is not None:
                out.append(rec)
        except Exception as e:
            errors.append(f"{type(e).__name__}: {e}")
        return True

    callback = u.WNDENUMPROC(cb)  # keep a reference for the duration of the call
    u.EnumWindows(callback, 0)
    if errors and not out:
        raise OSError(f"window enumeration failed: {errors[0]}")
    return out


def child_windows_win32(handle: str) -> list[dict]:  # pragma: no cover - Windows only
    """Child windows of a top-level window (an emulator usually renders the game in one)."""
    import ctypes
    from ctypes import wintypes

    u = _user32()
    out: list[dict] = []

    def cb(hwnd, _):
        try:
            cls = ctypes.create_unicode_buffer(256)
            u.GetClassNameW(hwnd, cls, 256)
            n = u.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(max(1, n + 1))
            if n > 0:
                u.GetWindowTextW(hwnd, buf, n + 1)
            rc = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(rc))
            out.append({"handle": str(int(hwnd)), "class": cls.value, "title": buf.value,
                        "visible": bool(u.IsWindowVisible(hwnd)),
                        "rect": [rc.left, rc.top, rc.right - rc.left, rc.bottom - rc.top]})
        except Exception:
            pass
        return True

    callback = u.WNDENUMPROC(cb)
    u.EnumChildWindows(wintypes.HWND(int(handle)), callback, 0)
    return out


def top_window_at_win32(x: int, y: int) -> Optional[str]:  # pragma: no cover - Windows only
    """Top-level window that is on top at desktop pixel (x, y)."""
    from ctypes import wintypes

    u = _user32()
    hwnd = u.WindowFromPoint(wintypes.POINT(int(x), int(y)))
    root = u.GetAncestor(hwnd, 2) if hwnd else None  # GA_ROOT
    return str(int(root)) if root else None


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
