"""Phase 5: the ORIGINAL Clash Royale as a game target. READ-ONLY.

This module finds the game's window, reports its state (running, minimised, covered,
foreground) and captures its pixels. It has no input path at all: Supercell's Terms of
Service (section 1.1) forbid automation software and bots, so the original game is a
recommendation-only target. The executor (royalevoice/execution) stays locked to the
training simulator's window title and cannot be pointed at this window.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import numpy as np

from ..vision.geometry import Rect
from ..vision.screen_capture import CaptureError, Frame
from .windows_enum import WindowRecord, list_windows, top_window_at_win32  # noqa: F401

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "original_game.json"
EXECUTION_BLOCKED_REASON = ("Input to the original Clash Royale is not supported: Supercell's Terms of Service "
                            "forbid automation software and bots. Commands are checked and shown as "
                            "recommendations; play them yourself.")


def load_config(path: Path = CONFIG_PATH) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


@dataclass
class Selection:
    status: str  # ok | not_running | ambiguous | minimised | too_small
    message: str
    window: Optional[WindowRecord] = None
    host: Optional[dict] = None
    candidates: list[WindowRecord] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def to_dict(self) -> dict:
        return {"status": self.status, "message": self.message,
                "window": self.window.to_dict() if self.window else None,
                "host": self.host and {k: self.host[k] for k in ("name", "label", "verified")},
                "candidates": [c.to_dict() for c in self.candidates]}


class OriginalGameFinder:
    """Picks the original game's window from the desktop's window list."""

    def __init__(self, config: Optional[dict] = None,
                 lister: Callable[[], list[WindowRecord]] = list_windows, own_pid: Optional[int] = None) -> None:
        self.cfg = config or load_config()
        self.lister = lister
        self.own_pid = own_pid

    def _host_for(self, w: WindowRecord) -> Optional[dict]:
        exe = (w.exe or "").lower()
        for h in self.cfg["hosts"]:
            if exe and exe in [e.lower() for e in h["exe"]]:
                return h
        return next((h for h in self.cfg["hosts"] if h["name"] == "any"), None)

    def _suffix_ok(self, w: WindowRecord, t: str, titles: list[str]) -> bool:
        """'Clash Royale - <instance>' is accepted ONLY from a known host process that adds such a
        suffix (Google Play Games titles its window 'Clash Royale - <profile name>'). A browser tab
        such as 'Clash Royale AI Controller - Google Chrome' never matches."""
        host = self._host_for(w)
        if not host or host["name"] == "any" or not host.get("title_suffix_allowed"):
            return False
        return any(t.startswith(x + " - ") and len(t) > len(x) + 3 for x in titles)

    def candidates(self, windows: Optional[list[WindowRecord]] = None) -> list[WindowRecord]:
        wins = self.lister() if windows is None else windows
        titles = [t.lower() for t in self.cfg["game_titles"]]
        never = [t.lower() for t in self.cfg["never_match_titles"]]
        out = []
        for w in wins:
            t = w.title.strip().lower()
            if any(t == n or t.startswith(n) for n in never):
                continue  # never the training simulator or RoyaleVoice's own window
            if self.own_pid is not None and w.pid == self.own_pid:
                continue
            if w.extra.get("cloaked"):
                continue  # on another virtual desktop / not actually on screen
            if t in titles:  # exact title (case-insensitive) only: "Clash Royale Wiki - Browser" doesn't match
                out.append(w)
            elif self._suffix_ok(w, t, titles):
                out.append(w)
        return out

    def select(self, windows: Optional[list[WindowRecord]] = None) -> Selection:
        cands = self.candidates(windows)
        if not cands:
            return Selection("not_running", "No window titled 'Clash Royale' is open. Start the game and wait "
                                            "for the home screen.")
        if len(cands) > 1:
            return Selection("ambiguous", f"{len(cands)} windows are titled 'Clash Royale'; close the extra ones.",
                             candidates=cands)
        w = cands[0]
        host = self._host_for(w)
        if w.minimised:
            return Selection("minimised", "The Clash Royale window is minimised; restore it.", w, host, cands)
        mw, mh = self.cfg["capture"]["min_client_size"]
        r = w.client or w.rect
        if r is None or r.w < mw or r.h < mh:
            return Selection("too_small", f"The Clash Royale window is too small to read ({r and (r.w, r.h)}); "
                                          f"make it at least {mw}x{mh}.", w, host, cands)
        return Selection("ok", f"Connected to '{w.title}' ({host['label'] if host else 'unknown host'}).",
                         w, host, cands)


def covered_points(rect: Rect, handle: str, top_window_at: Callable[[int, int], Optional[str]]) -> list[tuple]:
    """Sample points of ``rect`` where another window is on top (empty list = fully visible)."""
    pts = [(rect.x + rect.w * fx, rect.y + rect.h * fy) for fx, fy in
           ((0.5, 0.5), (0.2, 0.2), (0.8, 0.2), (0.2, 0.8), (0.8, 0.8), (0.5, 0.92))]
    return [(int(x), int(y)) for x, y in pts if str(top_window_at(int(x), int(y))) != str(handle)]


class FrozenDetector:
    """Flags frames whose pixels haven't changed for ``after_s`` seconds (hung host or paused stream)."""

    def __init__(self, after_s: float = 3.0) -> None:
        self.after_s = after_s
        self._hash: Optional[str] = None
        self._since = 0.0

    def check(self, img: np.ndarray, t: float) -> bool:
        small = img[::8, ::8]
        h = hashlib.blake2b(small.tobytes(), digest_size=12).hexdigest()
        if h != self._hash:
            self._hash, self._since = h, t
            return False
        return t - self._since >= self.after_s


class OriginalGameSource:
    """FrameSource for the original game's window. Unlike the simulator source it never falls
    back to the whole monitor (that would capture RoyaleVoice's own dashboard)."""

    def __init__(self, finder: Optional[OriginalGameFinder] = None, grabber=None,
                 top_window_at: Optional[Callable[[int, int], Optional[str]]] = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.finder = finder or OriginalGameFinder()
        cap = self.finder.cfg["capture"]
        self.relocate_every_s = cap["relocate_every_s"]
        self.frozen = FrozenDetector(cap["frozen_after_s"])
        if grabber is None:
            import mss

            sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
            grabber = lambda r: np.ascontiguousarray(  # noqa: E731
                np.asarray(sct.grab({"left": r.x, "top": r.y, "width": r.w, "height": r.h}))[:, :, :3])
            self._close = sct.close
        else:
            self._close = lambda: None
        self.grabber = grabber
        if top_window_at is None and sys.platform.startswith("win"):  # pragma: no cover
            top_window_at = top_window_at_win32
        self.top_window_at = top_window_at
        self.clock = clock
        self.selection: Optional[Selection] = None
        self._last_lookup = -1e9
        self._index = 0

    def _locate(self) -> Selection:
        now = time.monotonic()
        if self.selection is None or not self.selection.ok or now - self._last_lookup > self.relocate_every_s:
            self.selection = self.finder.select()
            self._last_lookup = now
        return self.selection

    def grab(self) -> Frame:
        sel = self._locate()
        if not sel.ok:
            raise CaptureError(f"original game: {sel.status}: {sel.message}")
        w = sel.window
        r = w.client or w.rect
        meta = {"target": "original", "host": sel.host and sel.host["name"], "window": w.to_dict(),
                "foreground": w.foreground}
        if self.top_window_at is not None:
            meta["covered_points"] = covered_points(r, w.handle, self.top_window_at)
        t0 = time.perf_counter()
        try:
            img = self.grabber(r)
        except Exception as e:
            self.selection = None
            raise CaptureError(f"original game: screen grab failed: {e}") from e
        ms = (time.perf_counter() - t0) * 1000
        t = self.clock()
        meta["frozen"] = self.frozen.check(img, t)
        meta["black"] = bool(img.mean() < 8)
        self._index += 1
        return Frame(img, t, self._index, "window", (r.x, r.y), ms, meta)

    def close(self) -> None:
        try:
            self._close()
        except Exception:
            pass
