"""Window lookup and mouse input, per platform. Used ONLY by the simulator adapter.

Every backend offers the same small set of primitives, and the adapter combines
them into safety checks (exact title, point inside the window, window under the
cursor, foreground window) before any button press:

    list_windows(title)   windows whose title is EXACTLY ``title`` (no patterns)
    move(x, y)            put the cursor at desktop pixel (x, y)
    cursor()              where the cursor really is (catches DPI scaling mismatches)
    window_under_cursor() top-level window under the cursor
    foreground()          focused/foreground top-level window (None = unknown)
    activate(handle)      ask the OS to bring the window forward
    press(button)         press and release "left" or "right" at the current cursor

Backends: ``Win32Backend`` (ctypes, no extra dependency), ``XdotoolBackend``
(Linux/X11, needs the ``xdotool`` program) and ``FakeBackend`` (tests).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from ..vision.geometry import Rect


class InputUnavailable(RuntimeError):
    """No safe input backend on this platform."""


@dataclass(frozen=True)
class WindowInfo:
    handle: Any
    title: str
    rect: Rect  # client area, desktop pixels

    def contains(self, x: float, y: float) -> bool:
        r = self.rect
        return r.x <= x < r.x + r.w and r.y <= y < r.y + r.h

    def to_dict(self) -> dict:
        return {"handle": str(self.handle), "title": self.title, "rect": self.rect.to_dict()}


class InputBackend:
    name = "abstract"

    def list_windows(self, title: str) -> list[WindowInfo]:
        raise NotImplementedError

    def move(self, x: int, y: int) -> None:
        raise NotImplementedError

    def cursor(self) -> tuple[int, int]:
        raise NotImplementedError

    def window_under_cursor(self) -> Any:
        raise NotImplementedError

    def foreground(self) -> Any:
        raise NotImplementedError

    def activate(self, handle: Any) -> bool:
        raise NotImplementedError

    def press(self, button: str = "left") -> None:
        raise NotImplementedError


# ----------------------------------------------------------------------- Windows
class Win32Backend(InputBackend):
    """Win32 via ctypes. The process is made per-monitor DPI aware first, so window
    rectangles, MSS screenshots and the cursor all use physical pixels."""

    name = "win32"
    GA_ROOT = 2
    LEFTDOWN, LEFTUP, RIGHTDOWN, RIGHTUP = 0x0002, 0x0004, 0x0008, 0x0010

    def __init__(self, user32: Any = None, shcore: Any = None) -> None:
        import ctypes
        from ctypes import wintypes

        self._ct, self._wt = ctypes, wintypes
        self._native = user32 is None
        if user32 is None:
            if not sys.platform.startswith("win"):
                raise InputUnavailable("Win32Backend needs Windows")
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            shcore = shcore or getattr(ctypes.windll, "shcore", None)
            self._declare(user32)
        self.u = user32
        try:  # physical pixels on high-DPI screens (same call the screen capture makes)
            if shcore is not None:
                shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                self.u.SetProcessDPIAware()
            except Exception:
                pass

    def _declare(self, u) -> None:
        """Window handles are pointer-sized on 64-bit Windows: declare the signatures so ctypes
        neither truncates a handle to 32 bits nor guesses how to pass POINT."""
        ct, wt = self._ct, self._wt
        HWND = wt.HWND
        sigs = {
            "GetWindowTextLengthW": ([HWND], ct.c_int), "GetWindowTextW": ([HWND, wt.LPWSTR, ct.c_int], ct.c_int),
            "GetClientRect": ([HWND, ct.POINTER(wt.RECT)], wt.BOOL),
            "ClientToScreen": ([HWND, ct.POINTER(wt.POINT)], wt.BOOL),
            "IsWindowVisible": ([HWND], wt.BOOL), "IsIconic": ([HWND], wt.BOOL),
            "SetCursorPos": ([ct.c_int, ct.c_int], wt.BOOL), "GetCursorPos": ([ct.POINTER(wt.POINT)], wt.BOOL),
            "WindowFromPoint": ([wt.POINT], HWND), "GetAncestor": ([HWND, wt.UINT], HWND),
            "GetForegroundWindow": ([], HWND), "SetForegroundWindow": ([HWND], wt.BOOL),
            "BringWindowToTop": ([HWND], wt.BOOL),
            "GetWindowThreadProcessId": ([HWND, ct.POINTER(wt.DWORD)], wt.DWORD),
            "AttachThreadInput": ([wt.DWORD, wt.DWORD, wt.BOOL], wt.BOOL),
            "keybd_event": ([wt.BYTE, wt.BYTE, wt.DWORD, ct.c_void_p], None),
        }
        for name, (args, res) in sigs.items():
            fn = getattr(u, name)
            fn.argtypes, fn.restype = args, res

    def _title(self, hwnd) -> str:
        n = self.u.GetWindowTextLengthW(hwnd)
        buf = self._ct.create_unicode_buffer(n + 1)
        self.u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def _client_rect(self, hwnd) -> Optional[Rect]:
        rc = self._wt.RECT()
        if not self.u.GetClientRect(hwnd, self._ct.byref(rc)):
            return None
        # both corners in screen pixels (GetClientRect is not DPI-scaled for unaware windows)
        pt = self._wt.POINT(rc.left, rc.top)
        br = self._wt.POINT(rc.right, rc.bottom)
        self.u.ClientToScreen(hwnd, self._ct.byref(pt))
        self.u.ClientToScreen(hwnd, self._ct.byref(br))
        w, h = br.x - pt.x, br.y - pt.y
        return Rect(pt.x, pt.y, w, h) if w > 0 and h > 0 else None

    def list_windows(self, title: str) -> list[WindowInfo]:
        found = []

        def cb(hwnd, _lparam):
            try:  # an exception escaping a ctypes callback would silently stop the enumeration
                if self.u.IsWindowVisible(hwnd) and not self.u.IsIconic(hwnd) and self._title(hwnd) == title:
                    r = self._client_rect(hwnd)
                    if r is not None:
                        found.append(WindowInfo(hwnd, title, r))
            except Exception:
                pass
            return True

        if self._native:  # real user32 needs a C callback; the test double takes the function
            cb = self._ct.WINFUNCTYPE(self._ct.c_bool, self._wt.HWND, self._wt.LPARAM)(cb)
        self.u.EnumWindows(cb, 0)
        return found

    def move(self, x: int, y: int) -> None:
        if not self.u.SetCursorPos(int(x), int(y)):
            raise OSError("SetCursorPos failed")

    def cursor(self) -> tuple[int, int]:
        pt = self._wt.POINT()
        self.u.GetCursorPos(self._ct.byref(pt))
        return pt.x, pt.y

    def window_under_cursor(self):
        x, y = self.cursor()
        h = self.u.WindowFromPoint(self._wt.POINT(x, y))
        return self.u.GetAncestor(h, self.GA_ROOT) if h else None

    def foreground(self):
        return self.u.GetForegroundWindow()

    def _is_fg(self, handle, wait_s: float = 0.3) -> bool:
        # activation is asynchronous: give Windows a moment before deciding it failed
        end = time.monotonic() + wait_s
        while True:
            if str(self.u.GetForegroundWindow()) == str(handle):
                return True
            if time.monotonic() >= end:
                return False
            time.sleep(0.02)

    def activate(self, handle) -> bool:
        """Bring the simulator window forward. Windows often refuses SetForegroundWindow from a
        background thread (foreground lock), so on refusal: share input with the current
        foreground thread for the call, then as a last resort tap Alt (the documented way to
        lift the lock), and try again. Only the simulator window is ever activated here."""
        self.u.SetForegroundWindow(handle)
        if self._is_fg(handle):
            return True
        u, k32 = self.u, getattr(self._ct, "windll", None)
        try:
            fg = u.GetForegroundWindow()
            fg_thread = u.GetWindowThreadProcessId(fg, None) if fg else 0
            me = k32.kernel32.GetCurrentThreadId() if k32 else 0
            attached = bool(fg_thread and me and fg_thread != me and u.AttachThreadInput(me, fg_thread, True))
            try:
                u.BringWindowToTop(handle)
                u.SetForegroundWindow(handle)
            finally:
                if attached:
                    u.AttachThreadInput(me, fg_thread, False)
            if self._is_fg(handle):
                return True
            # The Alt tap goes to whichever window is in front, so only do it while that is this
            # app itself: never send a key to any other program (above all the original game).
            pid = self._wt.DWORD(0)
            fg = u.GetForegroundWindow()
            if fg:
                u.GetWindowThreadProcessId(fg, self._ct.byref(pid))
            if not fg or pid.value != os.getpid():
                return False
            VK_MENU, KEYUP = 0x12, 0x0002
            u.keybd_event(VK_MENU, 0, 0, 0)
            u.keybd_event(VK_MENU, 0, KEYUP, 0)
            u.SetForegroundWindow(handle)
        except Exception:
            pass
        return self._is_fg(handle)

    def press(self, button: str = "left") -> None:
        down, up = (self.LEFTDOWN, self.LEFTUP) if button == "left" else (self.RIGHTDOWN, self.RIGHTUP)
        self.u.mouse_event(down, 0, 0, 0, 0)
        self.u.mouse_event(up, 0, 0, 0, 0)


# ----------------------------------------------------------------------- X11
class XdotoolBackend(InputBackend):
    """Linux/X11 through the ``xdotool`` program (XTEST events)."""

    name = "xdotool"

    def __init__(self, run: Optional[Callable[[list[str]], str]] = None) -> None:
        if run is None and not shutil.which("xdotool"):
            raise InputUnavailable("xdotool not found (sudo apt install xdotool)")
        self._run = run or self._default_run

    @staticmethod
    def _default_run(args: list[str]) -> str:
        out = subprocess.run(["xdotool", *args], capture_output=True, text=True, timeout=3)
        return out.stdout

    def _shell(self, args: list[str]) -> dict:
        return dict(line.split("=", 1) for line in self._run(args).splitlines() if "=" in line)

    def list_windows(self, title: str) -> list[WindowInfo]:
        # "search --name" misses SDL windows on some X servers; enumerate by class and
        # compare each window's title EXACTLY instead.
        seen: set[str] = set()
        out: list[WindowInfo] = []
        for args in (["search", "--classname", "."], ["search", "--class", "."], ["search", "--name", "."]):
            for w in self._run(args).split():
                if w in seen:
                    continue
                seen.add(w)
                if self._run(["getwindowname", w]).rstrip("\n") != title:
                    continue
                g = self._shell(["getwindowgeometry", "--shell", w])
                try:
                    r = Rect(int(g["X"]), int(g["Y"]), int(g["WIDTH"]), int(g["HEIGHT"]))
                except (KeyError, ValueError):
                    continue
                if r.w > 0 and r.h > 0:
                    out.append(WindowInfo(w, title, r))
        return out

    def move(self, x: int, y: int) -> None:
        # "mousemove --sync" waits for the pointer to move, so it hangs (until the 3 s timeout)
        # when the pointer is already there, e.g. the right-click that clears a selection after
        # STOP lands on the slot just clicked. The caller re-reads the cursor either way.
        if self.cursor() == (int(x), int(y)):
            return
        self._run(["mousemove", "--sync", str(int(x)), str(int(y))])

    def cursor(self) -> tuple[int, int]:
        g = self._shell(["getmouselocation", "--shell"])
        return int(g.get("X", -1)), int(g.get("Y", -1))

    def window_under_cursor(self):
        return self._shell(["getmouselocation", "--shell"]).get("WINDOW")

    def foreground(self):
        return self._run(["getwindowfocus"]).strip() or None

    def activate(self, handle) -> bool:
        self._run(["windowfocus", "--sync", str(handle)])
        return self.foreground() == str(handle)

    def press(self, button: str = "left") -> None:
        self._run(["click", "1" if button == "left" else "3"])


# ----------------------------------------------------------------------- tests
class FakeBackend(InputBackend):
    """In-memory desktop for tests: a list of windows, a cursor and a focus.
    ``on_press(window, x, y, button)`` receives presses that land on a window."""

    name = "fake"

    def __init__(self, windows: Optional[list[WindowInfo]] = None, focus: Any = None,
                 on_press: Optional[Callable[[WindowInfo, int, int, str], None]] = None,
                 activation_works: bool = True, cursor_offset: tuple[int, int] = (0, 0)) -> None:
        self.windows = list(windows or [])  # top of the z-order first
        self.focus = focus if focus is not None else (self.windows[0].handle if self.windows else None)
        self.on_press = on_press
        self.activation_works = activation_works
        self.cursor_offset = cursor_offset  # simulates a DPI scaling mismatch
        self._pos = (0, 0)
        self.presses: list[tuple[Any, int, int, str]] = []
        self.moves: list[tuple[int, int]] = []

    def list_windows(self, title: str) -> list[WindowInfo]:
        return [w for w in self.windows if w.title == title]

    def move(self, x: int, y: int) -> None:
        self.moves.append((int(x), int(y)))
        self._pos = (int(x) + self.cursor_offset[0], int(y) + self.cursor_offset[1])

    def cursor(self) -> tuple[int, int]:
        return self._pos

    def _at(self, x, y) -> Optional[WindowInfo]:
        return next((w for w in self.windows if w.contains(x, y)), None)

    def window_under_cursor(self):
        w = self._at(*self._pos)
        return w.handle if w else None

    def foreground(self):
        return self.focus

    def activate(self, handle) -> bool:
        if self.activation_works:
            self.focus = handle
        return self.focus == handle

    def press(self, button: str = "left") -> None:
        w = self._at(*self._pos)
        self.presses.append((w.handle if w else None, *self._pos, button))
        if w is not None and self.on_press:
            self.on_press(w, *self._pos, button)


def default_backend() -> InputBackend:
    if sys.platform.startswith("win"):
        return Win32Backend()
    if sys.platform.startswith("linux"):
        return XdotoolBackend()
    raise InputUnavailable(f"no input backend for {sys.platform}; execution is refused")
