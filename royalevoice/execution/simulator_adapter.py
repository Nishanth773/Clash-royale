"""Sends mouse input to the RoyaleVoice Training Simulator, and nothing else.

The simulator's own mouse controls are used (``simulator/main.py: handle_click``):
left-click a card slot to select that card, then left-click an arena point to play it
there; right-click clears the selection.

Before EVERY button press the adapter checks, and refuses if any check fails:
  1. exactly one window has the exact title "RoyaleVoice Training Simulator";
  2. the point is inside that window's client area;
  3. the cursor really is at the point (catches DPI scaling mismatches);
  4. the top-level window under the cursor is the simulator (nothing covers it);
  5. the simulator is the foreground window (it is asked to come forward once).
It never looks for, or sends input to, any other window or game.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from . import SIMULATOR_WINDOW_TITLE
from .windows import InputBackend, WindowInfo


class WindowSafetyError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class ExecutionResult:
    status: str  # executed | refused | aborted | input_error
    code: str = ""  # machine-readable reason when not executed
    message: str = ""
    window: Optional[dict] = None
    clicks: list[dict] = field(default_factory=list)
    t_select: Optional[float] = None
    t_place: Optional[float] = None

    @property
    def executed(self) -> bool:
        return self.status == "executed"

    def to_dict(self) -> dict:
        return {"status": self.status, "code": self.code, "message": self.message, "window": self.window,
                "clicks": self.clicks, "t_select": self.t_select, "t_place": self.t_place}


AbortCheck = Callable[[], Optional[str]]  # returns a reason to abort, or None


class SimulatorAdapter:
    def __init__(self, backend: InputBackend, title: str = SIMULATOR_WINDOW_TITLE,
                 input_delay_s: float = 0.08, cursor_tolerance_px: int = 1) -> None:
        if title != SIMULATOR_WINDOW_TITLE:
            raise ValueError("the adapter only drives the RoyaleVoice Training Simulator")
        self.backend = backend
        self.title = title
        self.input_delay_s = input_delay_s
        self.tol = cursor_tolerance_px

    # ------------------------------------------------------------ identification
    def identify(self) -> WindowInfo:
        wins = [w for w in self.backend.list_windows(self.title) if w.title == self.title]
        if not wins:
            raise WindowSafetyError("window_not_found", f"no window titled exactly {self.title!r}")
        if len(wins) > 1:
            raise WindowSafetyError("multiple_windows", f"{len(wins)} windows titled {self.title!r}; "
                                    "close the extra simulator windows")
        return wins[0]

    def _same_window(self, a: WindowInfo, b: WindowInfo) -> bool:
        return str(a.handle) == str(b.handle) and a.rect == b.rect

    def _check_point(self, win: WindowInfo, x: float, y: float, what: str) -> None:
        if not win.contains(x, y):
            raise WindowSafetyError("point_outside_window",
                                    f"{what} point ({x:.0f}, {y:.0f}) is outside the simulator window {win.rect.to_dict()}")

    # ------------------------------------------------------------ one click
    def _click(self, win: WindowInfo, x: float, y: float, button: str, what: str) -> dict:
        x, y = int(round(x)), int(round(y))
        now = self.identify()  # re-check right before the press
        if not self._same_window(now, win):
            raise WindowSafetyError("window_changed", "the simulator window moved, resized or was replaced")
        self._check_point(win, x, y, what)
        self.backend.move(x, y)
        cx, cy = self.backend.cursor()
        if abs(cx - x) > self.tol or abs(cy - y) > self.tol:
            raise WindowSafetyError("cursor_mismatch", f"cursor is at ({cx}, {cy}), not ({x}, {y}); "
                                    "check Windows display scaling (DPI)")
        # Bring the simulator forward first: when the command was typed or clicked in the app,
        # the app is the active window and may lie over the simulator (seen on the user's PC).
        fg = self.backend.foreground()
        if str(fg) != str(win.handle):
            if not self.backend.activate(win.handle) or str(self.backend.foreground()) != str(win.handle):
                raise WindowSafetyError("window_not_foreground", "the simulator is not the active window")
        under = self.backend.window_under_cursor()
        for _ in range(10):  # the z-order can lag a moment behind the activation
            if str(under) == str(win.handle):
                break
            time.sleep(0.03)
            under = self.backend.window_under_cursor()
        if str(under) != str(win.handle):
            raise WindowSafetyError("window_covered", f"another window ({under}) is under the cursor")
        # "t" is taken just before the press is sent: the simulator can handle the click (and a frame
        # can be captured) before press() returns, so a later timestamp could miss the visual change.
        t = time.time()
        self.backend.press(button)
        return {"what": what, "x": x, "y": y, "button": button, "t": t, "t_done": time.time()}

    # ------------------------------------------------------------ public
    def play(self, slot_xy: tuple[float, float], target_xy: tuple[float, float],
             abort: Optional[AbortCheck] = None) -> ExecutionResult:
        """Select the card at ``slot_xy`` then place it at ``target_xy`` (desktop pixels)."""
        abort = abort or (lambda: None)
        res = ExecutionResult("refused")
        try:
            win = self.identify()
            res.window = win.to_dict()
            self._check_point(win, *slot_xy, "card slot")
            self._check_point(win, *target_xy, "target")
            reason = abort()
            if reason:
                res.status, res.code, res.message = "aborted", reason, f"aborted before input: {reason}"
                return res
            res.clicks.append(self._click(win, *slot_xy, "left", "select_card"))
            res.t_select = res.clicks[-1]["t"]
            if self.input_delay_s:
                time.sleep(self.input_delay_s)
            reason = abort()
            if reason:
                self._deselect(win, slot_xy, res)
                res.status, res.code, res.message = "aborted", reason, f"aborted after selecting the card: {reason}"
                return res
            res.clicks.append(self._click(win, *target_xy, "left", "place_card"))
            res.t_place = res.clicks[-1]["t"]
            res.status, res.message = "executed", "card selected and placed"
            return res
        except WindowSafetyError as e:
            if res.clicks:  # a card may be selected: clear it if it's still safe to do so
                try:
                    self._deselect(self.identify(), slot_xy, res)
                except Exception:
                    pass
            res.status, res.code, res.message = "refused", e.code, str(e)
            return res
        except Exception as e:  # input layer failed
            res.status, res.code, res.message = "input_error", "input_error", f"{type(e).__name__}: {e}"
            return res

    def _deselect(self, win: WindowInfo, xy: tuple[float, float], res: ExecutionResult) -> None:
        try:
            res.clicks.append(self._click(win, *xy, "right", "clear_selection"))
        except WindowSafetyError:
            pass

    def check(self) -> dict:
        """Identify the window without sending any input (``window-check`` command)."""
        try:
            w = self.identify()
            return {"ok": True, "window": w.to_dict(), "backend": self.backend.name}
        except WindowSafetyError as e:
            return {"ok": False, "code": e.code, "message": str(e), "backend": self.backend.name}
