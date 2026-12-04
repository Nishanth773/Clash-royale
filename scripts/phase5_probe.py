"""Phase 5, Stage A: find out how Clash Royale runs on this PC. READ-ONLY.

It never sends keyboard or mouse input, never touches a game process, its memory, files
or network traffic. It only lists windows and processes, reads a few install folders and
registry keys, and takes screenshots of what is already on screen.

    python scripts/phase5_probe.py                       # report -> phase5_probe/probe.json
    python scripts/phase5_probe.py --save 40 --every 3   # also save 40 screenshots, one every 3 s
    python scripts/phase5_probe.py --window 0x1A2B3C     # pick a window by handle from the report

Send back phase5_probe/probe.json (and the screenshots if you are happy to share them).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sys
import time
from pathlib import Path

HOST_HINTS = {  # process exe (lower case) -> what it usually is
    "crosvm.exe": "Google Play Games for PC (game VM)",
    "service.exe": "Google Play Games for PC (service)",
    "googleplaygames.exe": "Google Play Games for PC",
    "hd-player.exe": "BlueStacks (Android emulator)",
    "ldplayer.exe": "LDPlayer (Android emulator)",
    "dnplayer.exe": "LDPlayer (Android emulator)",
    "mumuplayer.exe": "MuMu Player (Android emulator)",
    "nemuplayer.exe": "MuMu Player (Android emulator)",
    "nox.exe": "NoxPlayer (Android emulator)",
    "memu.exe": "MEmu (Android emulator)",
    "scrcpy.exe": "scrcpy (phone mirror)",
}
TITLE_HINTS = ("clash royale", "clashroyale", "google play games", "bluestacks", "ldplayer", "mumu", "nox", "memu")
INSTALL_PATHS = [
    r"C:\Program Files\Google\Play Games",
    r"C:\Program Files\BlueStacks_nxt",
    r"C:\Program Files\BlueStacks",
    r"C:\LDPlayer",
    r"C:\Program Files\Netease\MuMuPlayer-12.0",
    r"C:\Program Files (x86)\Nox",
    r"C:\Program Files\Microvirt",
]
OWN_TITLES = ("RoyaleVoice Training Simulator", "RoyaleVoice AI")


# ------------------------------------------------------------------ Windows
def windows_list_win32() -> list[dict]:
    import ctypes
    from ctypes import wintypes

    import psutil

    user32 = ctypes.windll.user32
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # physical pixels, as the capture uses
    except Exception:
        pass
    out: list[dict] = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def cb(hwnd, _):
        if not user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd):
            return True
        n = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(n + 1)
        user32.GetWindowTextW(hwnd, buf, n + 1)
        cls = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, cls, 256)
        rc = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rc))
        crc = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(crc))
        pt = wintypes.POINT(0, 0)
        user32.ClientToScreen(hwnd, ctypes.byref(pt))
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        try:
            exe = psutil.Process(pid.value).name()
        except Exception:
            exe = None
        w, h = rc.right - rc.left, rc.bottom - rc.top
        if w <= 0 or h <= 0 or not buf.value:
            return True
        out.append({"handle": hex(int(hwnd)), "title": buf.value, "class": cls.value, "pid": pid.value,
                    "exe": exe, "minimised": bool(user32.IsIconic(hwnd)),
                    "foreground": int(hwnd) == int(user32.GetForegroundWindow() or 0),
                    "window_rect": [rc.left, rc.top, w, h],
                    "client_rect": [pt.x, pt.y, crc.right - crc.left, crc.bottom - crc.top]})
        return True

    user32.EnumWindows(proto(cb), 0)
    return out


def installs_win32() -> dict:
    found = {p: os.path.isdir(p) for p in INSTALL_PATHS}
    reg = []
    try:
        import winreg

        for root, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                           (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                           (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")):
            try:
                k = winreg.OpenKey(root, path)
            except OSError:
                continue
            for i in range(winreg.QueryInfoKey(k)[0]):
                try:
                    sk = winreg.OpenKey(k, winreg.EnumKey(k, i))
                    name = winreg.QueryValueEx(sk, "DisplayName")[0]
                except OSError:
                    continue
                if any(h in name.lower() for h in ("clash royale", "play games", "bluestacks", "ldplayer", "mumu",
                                                   "nox", "memu", "supercell")):
                    reg.append(name)
    except ImportError:
        pass
    return {"paths": found, "installed_programs": sorted(set(reg))}


# ------------------------------------------------------------------ Linux (developer machine only)
def windows_list_xdotool() -> list[dict]:
    import shutil
    import subprocess

    if not shutil.which("xdotool"):
        return []
    run = lambda *a: subprocess.run(["xdotool", *a], capture_output=True, text=True, timeout=3).stdout  # noqa: E731
    out = []
    ids = set(run("search", "--classname", ".").split()) | set(run("search", "--name", ".").split())
    for w in ids:
        g = dict(line.split("=", 1) for line in run("getwindowgeometry", "--shell", w).splitlines() if "=" in line)
        if not run("getwindowname", w).strip() or int(g.get("WIDTH", 0)) < 50:
            continue
        out.append({"handle": w, "title": run("getwindowname", w).strip(), "class": None, "exe": None, "pid": None,
                    "minimised": False, "foreground": run("getwindowfocus").strip() == w,
                    "window_rect": [int(g.get("X", 0)), int(g.get("Y", 0)), int(g.get("WIDTH", 0)), int(g.get("HEIGHT", 0))],
                    "client_rect": None})
    return out


# ------------------------------------------------------------------ common
def classify(win: dict) -> list[str]:
    why = []
    if win.get("exe") and win["exe"].lower() in HOST_HINTS:
        why.append(HOST_HINTS[win["exe"].lower()])
    if any(h in win["title"].lower() for h in TITLE_HINTS):
        why.append(f"title mentions {win['title']!r}")
    return why


def grab(rect, path: Path) -> dict:
    import mss
    import numpy as np

    x, y, w, h = rect
    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
    t0 = time.perf_counter()
    img = sct.grab({"left": x, "top": y, "width": w, "height": h})
    ms = (time.perf_counter() - t0) * 1000
    arr = np.asarray(img)[:, :, :3]
    import mss.tools

    mss.tools.to_png(img.rgb, img.size, output=str(path))
    return {"file": path.name, "size": [w, h], "grab_ms": round(ms, 1), "mean_brightness": round(float(arr.mean()), 1),
            "looks_black": bool(arr.mean() < 8), "looks_uniform": bool(arr.std() < 4)}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="phase5_probe")
    ap.add_argument("--window", help="handle of the game window (from the report) to screenshot")
    ap.add_argument("--save", type=int, default=0, help="save N screenshots of the game window")
    ap.add_argument("--every", type=float, default=3.0, help="seconds between saved screenshots")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    win32 = sys.platform.startswith("win")
    wins = windows_list_win32() if win32 else windows_list_xdotool()
    candidates = []
    for w in wins:
        why = classify(w)
        if why and not any(w["title"].startswith(t) for t in OWN_TITLES):
            candidates.append({**w, "why": why})
    report = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "platform": platform.platform(), "python": sys.version.split()[0],
              "installs": installs_win32() if win32 else None, "candidates": candidates,
              "all_windows": [{k: w[k] for k in ("handle", "title", "class", "exe", "minimised", "window_rect")}
                              for w in wins], "screenshots": []}
    target = None
    if a.window:
        target = next((w for w in wins if w["handle"].lower() == a.window.lower()), None)
        if target is None:
            report["error"] = f"no window with handle {a.window}"
    elif len(candidates) >= 1:
        named = [c for c in candidates if "clash royale" in c["title"].lower()]
        target = (named or candidates)[0]
    report["chosen_window"] = target and {k: target[k] for k in ("handle", "title", "exe", "client_rect", "window_rect")}
    if target and not target["minimised"]:
        rect = target.get("client_rect") or target["window_rect"]
        n = max(1, a.save)
        for i in range(n):
            report["screenshots"].append(grab(rect, out / f"frame_{i:03d}.png"))
            if i + 1 < n:
                time.sleep(a.every)
    elif target:
        report["note"] = "the chosen window is minimised: restore it and run again"
    else:
        report["note"] = ("no Clash Royale / game-host window found. Start the game, get into the home screen, "
                          "and run this again; or pick a window with --window <handle> from all_windows")
    (out / "probe.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("platform", "candidates", "chosen_window", "screenshots")}, indent=2)[:4000])
    print(f"\nfull report: {out / 'probe.json'}  (no input was sent to any window)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
