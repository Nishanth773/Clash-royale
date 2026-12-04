"""Phase 5, Stage A: find out how Clash Royale runs on this PC. READ-ONLY.

It never sends keyboard or mouse input and never touches a game process, its memory, files
or network traffic. It lists windows and processes, reads a few install folders and the
installed-programs list, and copies the game window's pixels from the screen (like a
screenshot). It uses the SAME window finder and capture region as the app
(royalevoice/targets), so its result is what `royalevoice hud --target original` will do.

Run from the repository folder:
    python scripts\\phase5_probe.py                      # report + frame_000.png in phase5_probe\\
    python scripts\\phase5_probe.py --delay 5            # 5 s to click the game first (foreground test)
    python scripts\\phase5_probe.py --save 40 --every 3  # also save 40 screenshots, one every 3 s
    python scripts\\phase5_probe.py --window 123456      # screenshot a window by handle from the report

Send back phase5_probe\\probe.json and phase5_probe\\frame_000.png.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from royalevoice.targets.original import OriginalGameFinder, covered_points  # noqa: E402
from royalevoice.targets.windows_enum import WindowRecord, list_windows  # noqa: E402
from royalevoice.vision.geometry import Rect  # noqa: E402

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
                if any(h in str(name).lower() for h in ("clash royale", "play games", "bluestacks", "ldplayer", "mumu",
                                                        "nox", "memu", "supercell")):
                    reg.append(str(name))
    except ImportError:
        pass
    return {"paths": found, "installed_programs": sorted(set(reg))}


def hints(w: WindowRecord) -> list[str]:
    why = []
    if w.exe and w.exe.lower() in HOST_HINTS:
        why.append(HOST_HINTS[w.exe.lower()])
    if any(h in w.title.lower() for h in TITLE_HINTS):
        why.append(f"title mentions {w.title!r}")
    return why


def virtual_screen() -> Rect:
    import mss

    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
    try:
        m = sct.monitors[0]
        return Rect(m["left"], m["top"], m["width"], m["height"])
    finally:
        sct.close()


def check_frames(rect: Rect, out: Path, n_save: int, every: float) -> dict:
    """Grab the client area: frame_000.png (+ more with --save), and 3 quick frames to see if
    the picture changes (a static home screen can legitimately be identical)."""
    import mss
    import mss.tools
    import numpy as np

    sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
    region = {"left": rect.x, "top": rect.y, "width": rect.w, "height": rect.h}
    shots, hashes, grab_ms = [], [], []
    try:
        for i in range(3):
            t0 = time.perf_counter()
            img = sct.grab(region)
            grab_ms.append(round((time.perf_counter() - t0) * 1000, 1))
            arr = np.asarray(img)[:, :, :3]
            hashes.append(hashlib.blake2b(arr[::4, ::4].tobytes(), digest_size=12).hexdigest())
            if i == 0:
                mss.tools.to_png(img.rgb, img.size, output=str(out / "frame_000.png"))
                shots.append({"file": "frame_000.png", "size": list(img.size),
                              "mean_brightness": round(float(arr.mean()), 1), "std": round(float(arr.std()), 1),
                              "looks_black": bool(arr.mean() < 8), "looks_uniform": bool(arr.std() < 4)})
            time.sleep(0.5)
        for i in range(1, n_save):
            time.sleep(every)
            img = sct.grab(region)
            mss.tools.to_png(img.rgb, img.size, output=str(out / f"frame_{i:03d}.png"))
            shots.append({"file": f"frame_{i:03d}.png", "size": list(img.size)})
    finally:
        sct.close()
    return {"screenshots": shots, "grab_ms": grab_ms, "frames_identical_over_1s": len(set(hashes)) == 1}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="phase5_probe")
    ap.add_argument("--window", help="handle of a window (from all_windows in the report) to screenshot")
    ap.add_argument("--save", type=int, default=0, help="save N screenshots of the game window")
    ap.add_argument("--every", type=float, default=3.0, help="seconds between saved screenshots")
    ap.add_argument("--delay", type=float, default=0.0, help="wait N seconds first (click the game meanwhile)")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("frame_*.png"):  # never mix screenshots from an earlier run
        old.unlink()
    if a.delay:
        print(f"waiting {a.delay:.0f} s: click on the Clash Royale window now (this script sends no input)")
        time.sleep(a.delay)
    win32 = sys.platform.startswith("win")
    report: dict = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "platform": platform.platform(),
                    "python": sys.version.split()[0], "cwd": os.getcwd(), "errors": []}
    try:
        wins = list_windows()
    except Exception as e:
        wins = []
        report["errors"].append(f"window list failed: {type(e).__name__}: {e}")
    report["installs"] = installs_win32() if win32 else None
    report["window_count"] = len(wins)
    report["hint_matches"] = [{**w.to_dict(), "cloaked": w.extra.get("cloaked"), "why": hints(w)} for w in wins
                              if hints(w) and not any(w.title.startswith(t) for t in OWN_TITLES)]
    report["all_windows"] = [{k: v for k, v in w.to_dict().items() if k in ("handle", "title", "exe", "minimised",
                                                                            "foreground", "client")}
                             for w in wins]
    # the app's own decision (exact title "Clash Royale", never RoyaleVoice or the simulator)
    sel = OriginalGameFinder(lister=lambda: wins, own_pid=os.getpid()).select()
    report["app_selection"] = sel.to_dict()
    target, chosen_by = None, None
    if a.window:
        target = next((w for w in wins if w.handle == str(a.window)), None)
        chosen_by = "--window"
        if target is None:
            report["errors"].append(f"no window with handle {a.window}")
    elif sel.window is not None:
        target, chosen_by = sel.window, "app_finder"
    report["chosen_by"] = chosen_by
    report["chosen_window"] = target.to_dict() if target else None
    if target is not None:
        rect = target.client or target.rect
        if win32:
            try:
                from royalevoice.targets.windows_enum import child_windows_win32, top_window_at_win32

                report["child_windows"] = child_windows_win32(target.handle)[:30]
                report["covered_points"] = covered_points(rect, target.handle, top_window_at_win32)
            except Exception as e:
                report["errors"].append(f"window details failed: {type(e).__name__}: {e}")
        try:
            vs = virtual_screen()
            report["virtual_screen"] = vs.to_dict()
            report["partly_off_screen"] = (rect.x < vs.x or rect.y < vs.y or rect.right > vs.right
                                           or rect.bottom > vs.bottom)
        except Exception as e:
            report["errors"].append(f"monitor query failed: {e}")
        if target.minimised:
            report["note"] = "the game window is minimised: restore it and run again"
        elif rect.w < 50 or rect.h < 50:
            report["note"] = f"the game window's client area is only {rect.w}x{rect.h}"
        else:
            try:
                report["capture"] = check_frames(rect, out, max(1, a.save), a.every)
            except Exception as e:
                report["errors"].append(f"capture failed: {type(e).__name__}: {e}")
                report["capture_traceback"] = traceback.format_exc()
    else:
        report["note"] = ("the app found no usable Clash Royale window: " + sel.message + " If the game is open, "
                          "look in hint_matches / all_windows for its window and rerun with --window <handle>.")
    (out / "probe.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    summary = {k: report.get(k) for k in ("platform", "window_count", "chosen_by", "covered_points",
                                          "partly_off_screen", "capture", "note", "errors")}
    summary["app_selection"] = {k: sel.to_dict()[k] for k in ("status", "message", "host")}
    print(json.dumps(summary, indent=2, ensure_ascii=True)[:5000])
    print(f"\nfull report: {(out / 'probe.json').resolve()}  (no input was sent to any window)")
    return 0 if sel.ok and "capture" in report else 1


if __name__ == "__main__":
    raise SystemExit(main())
