"""Phase 5 Stage B: teach RoyaleVoice the cards of YOUR original Clash Royale (read-only).

Run on your PC, from the repository folder, after recording battle screenshots with
``scripts\\phase5_probe.py --save 60 --every 2``:

    python scripts\\phase5_card_templates.py                 # uses phase5_probe\\frame_*.png
    python scripts\\phase5_card_templates.py my_folder        # another folder of screenshots
    python scripts\\phase5_card_templates.py --list           # show the cards it already knows

It finds the battle screenshots, cuts out the four hand cards, groups identical cards and asks
you to type each card's name once (e.g. "Knight", "Mini PEKKA"). The pictures are saved ONLY on
your PC, in %APPDATA%\\RoyaleVoice\\original_templates (they are Supercell's artwork and are
never uploaded or committed). This script reads image files only: it sends nothing to the game.
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from royalevoice.targets.original_vision import (  # noqa: E402
    SLOT_PAD, CardMatcher, OriginalVision, _blue, _crop, is_dimmed, original_templates_dir, pad_rect, slot_rects)
from royalevoice.vision.card_templates import TEMPLATE_SIZE, TemplateLibrary  # noqa: E402
from royalevoice.vision.geometry import Rect  # noqa: E402


def load_frames(source: Path):
    if source.is_dir():
        for p in sorted(source.glob("*.png")) + sorted(source.glob("*.jpg")):
            img = cv2.imread(str(p), cv2.IMREAD_COLOR)
            if img is not None:
                yield p.name, img
        return
    cap = cv2.VideoCapture(str(source))  # a screen recording also works (one frame per second)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    i = 0
    while True:
        ok, img = cap.read()
        if not ok:
            break
        if i % max(1, int(round(fps))) == 0:
            yield f"{source.name}@{i / fps:.0f}s", img
        i += 1
    cap.release()


def _grey(img: np.ndarray) -> np.ndarray:
    return cv2.equalizeHist(cv2.cvtColor(cv2.resize(img, TEMPLATE_SIZE, interpolation=cv2.INTER_AREA),
                                         cv2.COLOR_BGR2GRAY))


def collect(frames, viewport: Rect | None = None) -> tuple[list[np.ndarray], list[np.ndarray], dict]:
    """Clear, colour (affordable) hand cards from the battle frames."""
    vision = OriginalVision(matcher=CardMatcher(None))
    crops, padded, stats = [], [], {"frames": 0, "battle_frames": 0, "cards": 0}
    for _, img in frames:
        stats["frames"] += 1
        r = vision.read(img, viewport)
        if not r.gameplay:
            continue
        stats["battle_frames"] += 1
        for rect in slot_rects(r.viewport):
            c = _crop(img, rect)
            if c.size == 0 or _blue(c).mean() > 0.6 or is_dimmed(c):
                continue  # empty slot or greyed-out card: not a good picture to learn from
            crops.append(c.copy())
            padded.append(_crop(img, pad_rect(rect, SLOT_PAD)).copy())
    stats["cards"] = len(crops)
    return crops, padded, stats


def _sim(a_padded: np.ndarray, b: np.ndarray) -> float:
    """Similarity of two card pictures, letting one slide a little inside the other (cards
    move up when selected; the mouse pointer covers a corner)."""
    tw, th = TEMPLATE_SIZE
    size = (int(round(tw * (1 + 2 * SLOT_PAD))), int(round(th * (1 + 2 * SLOT_PAD))))
    big = cv2.equalizeHist(cv2.cvtColor(cv2.resize(a_padded, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY))
    return float(cv2.matchTemplate(big, _grey(b), cv2.TM_CCOEFF_NORMED).max())


def group(crops: list[np.ndarray], padded: list[np.ndarray], same: float = 0.6) -> list[list[int]]:
    groups: list[list[int]] = []
    for i in range(len(crops)):
        best, where = 0.0, None
        for grp in groups:
            s = _sim(padded[i], crops[grp[0]])
            if s > best:
                best, where = s, grp
        if where is not None and best >= same:
            where.append(i)
        else:
            groups.append([i])
    groups.sort(key=len, reverse=True)
    return groups


def representative(crops, grp: list[int]) -> int:
    """The member most similar to the rest (avoids frames with a cursor or an animation)."""
    if len(grp) <= 2:
        return grp[0]
    greys = {i: _grey(crops[i]) for i in grp}
    def score(i):
        return sum(float(cv2.matchTemplate(greys[i], greys[j], cv2.TM_CCOEFF_NORMED)[0, 0]) for j in grp if j != i)
    return max(grp, key=score)


def card_names() -> list[str]:
    from royalevoice.config import load_catalog

    return list(load_catalog().cards)


def resolve(name: str, names: list[str]) -> str | None:
    key = lambda s: "".join(ch for ch in s.lower() if ch.isalnum())  # noqa: E731
    by_key = {key(n): n for n in names}
    if key(name) in by_key:
        return by_key[key(name)]
    close = difflib.get_close_matches(key(name), list(by_key), n=1, cutoff=0.75)
    return by_key[close[0]] if close else None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", nargs="?", default="phase5_probe", help="folder of screenshots or a video file")
    ap.add_argument("--out", default=None, help="template folder (default: your RoyaleVoice user folder)")
    ap.add_argument("--labels", default=None, help='JSON file {"1": "Knight", ...} instead of typing names')
    ap.add_argument("--viewport", default=None, help="x,y,w,h of the game picture (only for screen recordings)")
    ap.add_argument("--list", action="store_true", help="show the cards already learned and stop")
    ap.add_argument("--no-window", action="store_true", help="don't open picture windows while asking")
    a = ap.parse_args(argv)

    out = Path(a.out) if a.out else original_templates_dir()
    lib = TemplateLibrary(out)
    if a.list:
        print(f"{len(lib)} cards learned in {out}: {', '.join(sorted(lib.images)) or '(none)'}")
        return 0
    source = Path(a.source)
    if not source.exists():
        print(f"not found: {source}. Record battle screenshots first: "
              "python scripts\\phase5_probe.py --delay 5 --save 60 --every 2")
        return 1
    vp = Rect(*[int(v) for v in a.viewport.split(",")]) if a.viewport else None
    crops, padded, stats = collect(load_frames(source), vp)
    print(f"{stats['frames']} pictures, {stats['battle_frames']} in battle, {stats['cards']} clear hand cards")
    if not crops:
        print("No battle with readable cards found. Record during a battle (cards and elixir bar visible).")
        return 1
    groups = group(crops, padded)
    review = out / "_review"
    review.mkdir(parents=True, exist_ok=True)
    for old in review.glob("card_*.png"):
        old.unlink()
    reps = []
    for n, grp in enumerate(groups, 1):
        r = representative(crops, grp)
        reps.append(r)
        cv2.imwrite(str(review / f"card_{n:02d}.png"), crops[r])
    sheet = np.hstack([cv2.resize(crops[r], TEMPLATE_SIZE) for r in reps])
    cv2.imwrite(str(review / "all_cards.png"), sheet)
    print(f"{len(groups)} different cards found. Pictures: {review}")

    names = card_names()
    labels = json.loads(Path(a.labels).read_text(encoding="utf-8")) if a.labels else None
    learned, done = 0, set()
    for n, (grp, r) in enumerate(zip(groups, reps), 1):
        if labels is not None:
            typed = labels.get(str(n), "")
        else:
            if not a.no_window:
                try:
                    cv2.imshow("RoyaleVoice: which card is this?", cv2.resize(crops[r], (TEMPLATE_SIZE[0] * 3, TEMPLATE_SIZE[1] * 3)))
                    cv2.waitKey(300)
                except cv2.error:
                    pass
            typed = input(f"card {n}/{len(groups)} (seen {len(grp)}x, picture {review / f'card_{n:02d}.png'}) "
                          "name, or Enter to skip: ").strip()
        if not typed:
            continue
        card = resolve(typed, names)
        if card is not None and card in done:
            print(f"  {card} already learned from a clearer picture in this run; kept that one")
            continue
        if card is None:
            print(f"  '{typed}' is not a card the app knows; skipped (names: {', '.join(names[:8])}, ...)")
            continue
        lib.add(card, crops[r])
        done.add(card)
        learned += 1
        print(f"  learned {card}")
    try:
        cv2.destroyAllWindows()
    except cv2.error:
        pass
    print(f"done: {learned} new, {len(lib)} cards known in {out}. Restart the app to use them.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
