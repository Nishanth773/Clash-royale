"""Computer vision on rendered simulator screenshots (unit tests, no screen needed).

Ground truth comes from the simulator only to CHECK results; the vision code
gets nothing but the pixels.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from royalevoice.vision.card_detector import CardRecognizer
from royalevoice.vision.card_tracker import CardTracker
from royalevoice.vision.elixir_detector import ElixirDetector
from royalevoice.vision.screen_capture import ArraySource, CaptureError, Frame, ImageFolderSource, ScreenCapture
from royalevoice.vision.screen_detector import ScreenDetector, ScreenStatus

SIM_SCREENS = Path(__file__).resolve().parent / "data" / "sim_screens"

SIZES = [(540, 960), (1080, 1920), (1280, 720), (400, 700), (1920, 1080)]


@pytest.fixture(scope="module")
def detector():
    return ScreenDetector()


@pytest.fixture(scope="module")
def recognizer():
    return CardRecognizer()


# ---------------------------------------------------------------- capture
def test_image_folder_replay_with_ground_truth():
    src = ImageFolderSource(SIM_SCREENS)
    frames = []
    while True:
        try:
            frames.append(src.grab())
        except StopIteration:
            break
    assert len(frames) == 6
    assert all(f.source.startswith("file:") and "ground_truth" in f.meta for f in frames)
    assert frames[0].index == 1 and frames[-1].index == 6


def test_image_folder_missing_raises(tmp_path):
    with pytest.raises(CaptureError):
        ImageFolderSource(tmp_path)


def test_capture_thread_buffer_fps_and_resize_events(make_game, render):
    g = make_game()
    imgs = [render(g, (540, 960))] * 5 + [render(g, (400, 700))] * 5
    cap = ScreenCapture(ArraySource(imgs), fps=50, buffer_size=4)
    t0 = time.perf_counter()
    cap.start()
    while not cap.finished and time.perf_counter() - t0 < 5:
        time.sleep(0.01)
    cap.stop()
    assert cap.frames == 10
    assert len(cap.buffer) == 4  # ring buffer keeps the newest
    assert [f.index for f in cap.buffer] == [7, 8, 9, 10]
    assert cap.resolution == (400, 700)
    assert len(cap.resize_events) == 1 and cap.resize_events[0][1:] == ((540, 960), (400, 700))
    ts = [f.timestamp for f in cap.buffer]
    assert ts == sorted(ts)
    assert time.perf_counter() - t0 >= 9 / 50 * 0.8  # paced at ~50 fps, not flat out


def test_capture_errors_are_counted_not_fatal():
    class Flaky:
        n = 0

        def grab(self):
            self.n += 1
            if self.n % 2:
                raise CaptureError("window moved")
            if self.n > 6:
                raise StopIteration
            return Frame(np.zeros((10, 10, 3), np.uint8), time.time(), self.n, "array")

        def close(self):
            pass

    cap = ScreenCapture(Flaky(), fps=100)
    cap.start()
    t0 = time.time()
    while not cap.finished and time.time() - t0 < 5:
        time.sleep(0.01)
    cap.stop()
    assert cap.errors >= 3 and cap.frames >= 2 and "window moved" in cap.last_error


def test_capture_rejects_bad_fps():
    with pytest.raises(ValueError):
        ScreenCapture(ArraySource([]), fps=0)


# ---------------------------------------------------------- screen / arena
@pytest.mark.parametrize("size", SIZES)
def test_layout_found_at_every_resolution(detector, make_game, render, size):
    img = render(make_game(), size)
    L = detector.detect(img)
    assert L.status is ScreenStatus.GAMEPLAY, L.issues
    assert L.frame_size == size
    a = L.arena.arena
    assert 0.70 <= a.w / a.h <= 0.80  # arena keeps its 3:4 shape
    assert len(L.card_slots) == 4 and L.next_slot is not None
    assert [r.x for r in L.card_slots] == sorted(r.x for r in L.card_slots)
    assert L.elixir_bar is not None and L.elixir_number is not None
    assert len(L.arena.bridges) == 2 and len(L.arena.towers) == 6 and L.arena.river is not None
    # river splits the arena in half
    assert abs((L.arena.river.center[1] - a.y) / a.h - 0.5) < 0.02
    # towers on the right sides
    t = L.arena.towers
    assert t["enemy_king"].y < t["enemy_left"].y < L.arena.river.y < t["player_left"].y < t["player_king"].y
    assert t["player_left"].x < t["player_king"].x < t["player_right"].x


def test_arena_scales_with_window(detector, make_game, render):
    a1 = detector.detect(render(make_game(), (540, 960))).arena.arena
    a2 = detector.detect(render(make_game(), (1080, 1920))).arena.arena
    assert a2.w == pytest.approx(2 * a1.w, rel=0.03) and a2.h == pytest.approx(2 * a1.h, rel=0.03)


def test_stopped_simulator_is_overlay(detector):
    L = detector.detect(cv2.imread(str(SIM_SCREENS / "stopped_540x960.png")))
    assert L.status is ScreenStatus.OVERLAY


@pytest.mark.parametrize("img", [np.zeros((600, 400, 3), np.uint8),
                                 np.random.default_rng(1).integers(0, 255, (600, 400, 3), dtype=np.uint8),
                                 np.full((600, 400, 3), 255, np.uint8)])
def test_non_game_images_are_rejected(detector, img):
    L = detector.detect(img)
    assert L.status is ScreenStatus.NO_GAME and L.card_slots == []


def test_hand_cut_off_is_partial(detector, make_game, render):
    img = render(make_game(), (540, 960))[:700]  # window dragged half off-screen
    L = detector.detect(img)
    assert L.status is ScreenStatus.PARTIAL and L.card_slots == []


def test_finds_game_inside_a_bigger_desktop_capture(detector, make_game, render):
    desk = np.full((1080, 1920, 3), (200, 180, 160), np.uint8)
    desk[50:1010, 700:1240] = render(make_game(), (540, 960))
    L = detector.detect(desk)
    assert L.status is ScreenStatus.GAMEPLAY
    assert 700 <= L.arena.arena.x <= 730


# ------------------------------------------------------------- cards
def test_every_card_recognised_at_several_sizes(catalog, recognizer, detector, make_game, render):
    names = list(catalog.cards)
    wrong, total = [], 0
    for k in range(0, len(names), 5):
        deck = list(dict.fromkeys(names[k : k + 5] + names))[:8]
        g = make_game(deck=deck, seed=k)
        for size in [(540, 960), (400, 700), (1280, 720)]:
            img = render(g, size)
            L = detector.detect(img)
            h = recognizer.recognize_hand(img, L.card_slots, L.next_slot)
            truth = [c.name for c in g.deck.hand] + [g.deck.next_card.name]
            for m, t in zip(h.slots + [h.next_card], truth):
                total += 1
                if m.card != t:
                    wrong.append((size, t, m.card, m.candidates))
    assert total >= 140
    assert wrong == []


def test_hand_matches_ground_truth_on_prerecorded_screens(recognizer, detector):
    for png in sorted(SIM_SCREENS.glob("*.png")):
        gt = json.loads(png.with_suffix(".json").read_text())
        img = cv2.imread(str(png))
        L = detector.detect(img)
        h = recognizer.recognize_hand(img, L.card_slots, L.next_slot)
        assert h.names == gt["hand"], png.name
        assert h.next_card.card == gt["next"], png.name
        assert all(m.confidence > 0.3 for m in h.slots), png.name


def test_unaffordable_cards_still_recognised_and_flagged(recognizer, detector, make_game, render):
    g = make_game(seed=7)
    g.elixir.value = 2.5
    img = render(g, (540, 960))
    L = detector.detect(img)
    h = recognizer.recognize_hand(img, L.card_slots)
    assert h.names == [c.name for c in g.deck.hand]
    assert [m.dimmed for m in h.slots] == [c.elixir > 2.5 for c in g.deck.hand]


def test_unknown_card_is_not_fabricated(detector, make_game, render):
    from royalevoice.vision.card_templates import TemplateLibrary

    g = make_game(seed=7)
    img = render(g, (540, 960))
    L = detector.detect(img)
    lib = TemplateLibrary()
    missing = g.deck.hand[0].name
    del lib.images[missing]  # pretend we have no reference image for this card
    h = CardRecognizer(lib).recognize_hand(img, L.card_slots)
    assert h.slots[0].card is None and h.slots[0].confidence <= 0.3
    assert h.names[1:] == [c.name for c in g.deck.hand[1:]]


def test_covered_slot_is_not_recognised(recognizer, detector, make_game, render):
    img = render(make_game(), (540, 960))
    L = detector.detect(img)
    r = L.card_slots[2]
    img[r.y : r.bottom, r.x : r.right] = (40, 40, 40)
    m = recognizer.recognize(r.crop(img), r)
    assert m.card is None


def test_add_template_from_screenshot(tmp_path, detector, make_game, render):
    from royalevoice.vision.card_templates import TemplateLibrary

    g = make_game(seed=7)
    img = render(g, (540, 960))
    L = detector.detect(img)
    lib = TemplateLibrary(tmp_path)
    lib.add("Knight", L.card_slots[1].crop(img))
    lib2 = TemplateLibrary(tmp_path)
    assert list(lib2.images) == ["Knight"]
    assert CardRecognizer(lib2).recognize(L.card_slots[1].crop(img)).score > 0.95


# ---------------------------------------------------------- rotation tracker
def test_rotation_tracking_through_real_plays(recognizer, detector, make_game, render):
    g = make_game(seed=7)
    g.elixir.value = 10
    tr = CardTracker(confirm_frames=2)
    t = 0.0
    played_truth = []

    def observe(n=2):
        nonlocal t
        img = render(g, (540, 960))
        L = detector.detect(img)
        for _ in range(n):
            t += 0.1
            tr.update(recognizer.recognize_hand(img, L.card_slots, L.next_slot), t)

    observe()
    assert tr.hand == [c.name for c in g.deck.hand]
    for slot in [1, 3, 0, 1, 2]:
        g.elixir.value = 10
        played_truth.append(g.deck.hand[slot].name)
        g.play(slot)
        observe()
        assert tr.hand == [c.name for c in g.deck.hand]
        assert tr.next.card == g.deck.next_card.name
    rot = tr.rotation()
    assert [c.played for c in tr.changes if c.played] == played_truth
    assert rot.last_played == played_truth[-1]
    assert len(rot.cards_seen) == 8  # whole deck observed after 5 plays


def test_tracker_debounces_and_never_guesses(recognizer):
    from royalevoice.vision.card_detector import CardMatch, HandDetection

    def hand(names):
        return HandDetection([CardMatch(n, 0.9, 0.1, 0.9) if n else CardMatch(None, 0.5, 0.0, 0.1) for n in names], None, 0)

    tr = CardTracker(confirm_frames=2)
    tr.update(hand(["A", "B", "C", "D"]), 0)
    tr.update(hand(["A", "B", "C", "D"]), 0.1)
    tr.update(hand(["X", "B", None, "D"]), 0.2)  # one-frame blip in slot 0, slot 2 unreadable
    assert tr.hand == ["A", "B", "C", "D"]
    tr.update(hand(["A", "B", None, "D"]), 0.3)
    assert tr.hand == ["A", "B", "C", "D"]
    tr.update(hand(["E", "B", "C", "D"]), 0.4)
    tr.update(hand(["E", "B", "C", "D"]), 0.5)
    assert tr.hand == ["E", "B", "C", "D"]


# ------------------------------------------------------------- elixir
@pytest.mark.parametrize("size", [(540, 960), (1080, 1920), (1280, 720), (400, 700)])
def test_elixir_read_visually_across_range(detector, make_game, render, size):
    g = make_game()
    det = ElixirDetector()
    errs = []
    for v in np.linspace(0, 10, 21):
        g.elixir.value = float(v)
        img = render(g, size)
        L = detector.detect(img)
        r = det.detect(img, L.elixir_bar, L.elixir_number)
        assert r.agree and r.digit_value == int(v + 1e-9), (size, v, r.to_dict())
        errs.append(abs(r.value - v))
        assert r.confidence > 0.6
    assert max(errs) < 0.15


def test_partial_bar_gives_fraction(detector, make_game, render):
    g = make_game()
    g.elixir.value = 6.4
    img = render(g, (540, 960))
    L = detector.detect(img)
    r = ElixirDetector().detect(img, L.elixir_bar, L.elixir_number)
    assert r.digit_value == 6 and r.value == pytest.approx(6.4, abs=0.1)


def test_elixir_disagreement_lowers_confidence(detector, make_game, render):
    g = make_game()
    g.elixir.value = 3.0
    img3 = render(g, (540, 960))
    g.elixir.value = 8.0
    img8 = render(g, (540, 960))
    L = detector.detect(img3)
    n = L.elixir_number
    img3[n.y : n.bottom, n.x : n.right] = img8[n.y : n.bottom, n.x : n.right]  # bar says 3, number says 8
    r = ElixirDetector().detect(img3, L.elixir_bar, L.elixir_number)
    assert not r.agree and r.confidence < 0.3 and r.issues


def test_elixir_without_ui_is_none(detector):
    r = ElixirDetector().detect(np.zeros((100, 100, 3), np.uint8), None, None)
    assert r.value is None and r.confidence == 0


def test_full_width_line_below_the_hand_is_not_taken_for_the_elixir_bar():
    # User's PC (2026-12-05): a full-width line in the capture (e.g. a taskbar edge) was taken
    # for the elixir bar at x=0, and the empty strip left of it crashed cv2.inRange.
    from royalevoice.simulator.config import BAR_OUTLINE
    from royalevoice.simulator.game import SimulatorGame
    from royalevoice.simulator.render import render_frame

    img = cv2.cvtColor(render_frame(SimulatorGame(), (540, 960)), cv2.COLOR_RGB2BGR)
    bar = ScreenDetector().detect(img).elixir_bar
    r, g, b = BAR_OUTLINE
    img[bar.bottom + 8 : bar.bottom + 12, :] = (b, g, r)
    layout = ScreenDetector().detect(img)  # must not raise
    assert layout.status is ScreenStatus.GAMEPLAY and layout.elixir_bar == bar


def test_pipeline_survives_a_detector_error():
    from royalevoice.vision.pipeline import VisionPipeline

    p = VisionPipeline()

    class Boom:
        def detect(self, img):
            raise RuntimeError("bad frame")

    p.detector = Boom()
    st = p.process(Frame(np.zeros((960, 540, 3), np.uint8), time.time(), 0, "test"))
    assert st.screen_status == "no_game" and "screen could not be read" in st.issues[0]
