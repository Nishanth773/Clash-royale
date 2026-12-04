"""Accuracy sweep for Phase 2 vision on rendered simulator frames.

Renders the simulator off-screen (the same pixels a screen capture would get), runs the
vision code on the pixels, and compares with the simulator's ground truth. Writes a JSON
summary. Usage: python scripts/vision_accuracy.py [out.json]
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from royalevoice.config import load_catalog  # noqa: E402
from royalevoice.simulator import SimulatorConfig, SimulatorGame  # noqa: E402
from royalevoice.simulator.render import render_frame  # noqa: E402
from royalevoice.vision.card_detector import CardRecognizer  # noqa: E402
from royalevoice.vision.elixir_detector import ElixirDetector  # noqa: E402
from royalevoice.vision.screen_detector import ScreenDetector  # noqa: E402

SIZES = [(540, 960), (1080, 1920), (1280, 720), (400, 700), (720, 1280), (300, 540)]


def bgr(game, size):
    return render_frame(game, size)[:, :, ::-1].copy()


def main(out: str = "docs/perf/accuracy.json") -> dict:
    names = list(load_catalog().cards)
    det, rec, el = ScreenDetector(), CardRecognizer(), ElixirDetector()
    seen = set()
    cards = {"total": 0, "correct": 0, "unknown": 0, "wrong": 0, "min_margin_correct": 1.0, "errors": []}
    for k in range(0, len(names), 4):
        deck = list(dict.fromkeys(names[k:k + 4] + names))[:8]
        for elixir in (10.0, 0.0):  # affordable, then every card dimmed
            g = SimulatorGame(SimulatorConfig(deck=deck, seed=k))
            # test harness only: put this group's 4 cards in the hand so every card gets tested
            specs = {c.name: c for c in g.deck.hand + g.deck.queue}
            g.deck.hand = [specs[n] for n in deck[:4]]
            g.deck.queue = [specs[n] for n in deck[4:]]
            g.elixir.value = elixir
            for size in SIZES:
                img = bgr(g, size)
                L = det.detect(img)
                truth = [c.name for c in g.deck.hand]
                seen.update(truth)
                if len(L.card_slots) != 4:
                    cards["total"] += 4
                    cards["errors"].append({"size": size, "issue": "slots not found"})
                    continue
                h = rec.recognize_hand(img, L.card_slots, L.next_slot)
                for m, t in zip(h.slots, truth):
                    cards["total"] += 1
                    if m.card == t:
                        cards["correct"] += 1
                        cards["min_margin_correct"] = round(min(cards["min_margin_correct"], float(m.margin)), 3)
                    elif m.card is None:
                        cards["unknown"] += 1
                        cards["errors"].append({"size": size, "truth": t, "got": None})
                    else:
                        cards["wrong"] += 1
                        cards["errors"].append({"size": size, "truth": t, "got": m.card})
    cards["distinct_cards_in_hands"] = len(seen)
    cards["catalog_size"] = len(names)

    elix = {"total": 0, "within_0_15": 0, "digit_correct": 0, "max_abs_error": 0.0}
    g = SimulatorGame(SimulatorConfig())
    for size in SIZES:
        for v in np.linspace(0, 10, 41):
            g.elixir.value = float(v)
            img = bgr(g, size)
            L = det.detect(img)
            r = el.detect(img, L.elixir_bar, L.elixir_number)
            elix["total"] += 1
            err = abs((r.value if r.value is not None else -99) - v)
            elix["max_abs_error"] = max(elix["max_abs_error"], round(float(err), 3))
            elix["within_0_15"] += int(err <= 0.15)
            elix["digit_correct"] += int(r.digit_value == int(v + 1e-9))
    res = {"sizes": SIZES, "cards": cards, "elixir": elix}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    Path(out).write_text(json.dumps(res, indent=2))
    return res


if __name__ == "__main__":
    r = main(*sys.argv[1:])
    c, e = r["cards"], r["elixir"]
    print(f"cards: {c['correct']}/{c['total']} correct, {c['unknown']} unknown, {c['wrong']} wrong, "
          f"min margin {c['min_margin_correct']:.3f}, {c['distinct_cards_in_hands']}/{c['catalog_size']} distinct cards")
    print(f"elixir: {e['within_0_15']}/{e['total']} within 0.15, digit {e['digit_correct']}/{e['total']}, "
          f"max error {e['max_abs_error']}")
