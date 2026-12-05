"""Phase 5 Stage B: reading the original game's battle screen.

These tests use SYNTHETIC frames drawn here (green arena, blue card panel, pink elixir bar,
random-pattern "cards"): they check the plumbing and the layout maths only. They are not
evidence about the real game; real-game accuracy was measured on the user's own captures
(docs/phase5_testing_results.md) and those pictures are not in the repository.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import cv2
import numpy as np
import pytest

from royalevoice.integration.command_validator import GameStateValidator, Status
from royalevoice.integration.phase1_adapter import IncomingCommand
from royalevoice.targets import observe_state
from royalevoice.targets.original_vision import (
    CardMatcher, OriginalVision, elixir_rect, find_viewport, read_elixir, slot_rects)
from royalevoice.vision.card_templates import TemplateLibrary
from royalevoice.vision.geometry import Rect
from royalevoice.vision.screen_capture import Frame

ROOT = Path(__file__).resolve().parents[1]
CARDS = ["Knight", "Archers", "Fireball", "Giant", "Minions"]


def pattern(name: str, w: int, h: int) -> np.ndarray:
    """A made-up card face (coarse random colour blocks), different per name."""
    rng = np.random.default_rng(sum(map(ord, name)) * 7919)
    small = rng.integers(0, 255, (6, 5, 3), np.uint8)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)


def battle(vp_w=386, vp_h=689, elixir=6, hand=("Knight", "Archers", "Fireball", None), chrome=True) -> np.ndarray:
    left, top = (80, 45) if chrome else (0, 0)
    img = np.zeros((top + vp_h, left + vp_w, 3), np.uint8)
    if chrome:
        img[:, :left] = (20, 19, 19)  # host toolbar
        img[100:120, 20:50] = (150, 150, 150)  # a toolbar icon
        img[:top, :] = 0  # black title bar
        img[15:30, 120:300] = (200, 200, 200)  # title text
    vp = Rect(left, top, vp_w, vp_h)
    img[vp.y:vp.bottom, vp.x:vp.right] = (60, 170, 70)  # grass
    panel_top = int(vp.bottom - 0.32 * vp.w)
    img[panel_top:vp.bottom, vp.x:vp.right] = (200, 90, 30)  # blue card panel
    for name, r in zip(hand, slot_rects(vp)):
        if name is not None:
            img[r.y:r.bottom, r.x:r.right] = pattern(name, r.w, r.h)
    e = elixir_rect(vp)
    img[e.y:e.bottom, e.x:e.right] = (120, 40, 20)  # empty segments: dark blue
    fill = int(round(e.w * elixir / 10))
    img[e.y:e.bottom, e.x:e.x + fill] = (220, 40, 220)  # pink elixir
    return img


def library(tmp_path: Path, frame: np.ndarray, names) -> Path:
    folder = tmp_path / "original_templates"
    lib = TemplateLibrary(folder)
    vp = find_viewport(frame)
    for name, r in zip(names, slot_rects(vp)):
        if name:
            lib.add(name, frame[r.y:r.bottom, r.x:r.right])
    return folder


# ------------------------------------------------------------------ layout
def test_viewport_strips_the_host_title_bar_and_toolbar():
    vp = find_viewport(battle())
    assert vp is not None and abs(vp.x - 80) <= 2 and abs(vp.y - 45) <= 2
    assert abs(vp.w - 386) <= 2 and abs(vp.h - 689) <= 2
    assert find_viewport(battle(chrome=False)) == Rect(0, 0, 386, 689)
    # a landscape picture is not a portrait game
    assert find_viewport(np.full((400, 900, 3), 120, np.uint8)) is None


@pytest.mark.parametrize("elixir", [0, 1, 3, 6, 7, 10])
def test_elixir_is_read_from_the_bar(elixir):
    img = battle(elixir=elixir)
    value, conf, _ = read_elixir(img, find_viewport(img))
    assert conf > 0.9 and int(np.floor(value + 0.1)) == elixir


def test_battle_screen_vs_menus():
    ov = OriginalVision(matcher=CardMatcher(None))
    assert ov.read(battle()).gameplay
    menu = battle()
    menu[45:, 80:] = (200, 90, 30)  # all blue, no arena (chest / upgrade screens look like this)
    assert not ov.read(menu).gameplay
    noise = np.random.default_rng(3).integers(0, 255, (734, 466, 3), np.uint8)
    assert not ov.read(noise).gameplay


# ------------------------------------------------------------------ cards
def test_cards_come_only_from_the_users_templates_and_work_at_another_window_size(tmp_path):
    first = battle(hand=("Knight", "Archers", "Fireball", "Giant"))
    folder = library(tmp_path, first, ["Knight", "Archers", "Fireball", "Giant"])
    ov = OriginalVision(templates_dir=folder)
    bigger = battle(vp_w=545, vp_h=962, hand=("Fireball", "Giant", "Minions", None), elixir=4)
    r = ov.read(bigger)
    assert r.gameplay and [s.card for s in r.slots] == ["Fireball", "Giant", None, None]
    # Minions was never taught: Unknown, never guessed as another card
    assert r.slots[2].card is None and r.slots[2].candidates
    assert r.slots[3].candidates == [{"card": "(empty slot)"}]


def test_without_templates_every_card_is_unknown(tmp_path):
    img = battle()
    f = Frame(img, time.time(), 1, "window", (146, 198), 20.0, {"target": "original"})
    st = observe_state(f, vision=OriginalVision(templates_dir=tmp_path / "none"))
    assert st.screen_status == "gameplay" and st.elixir_whole == 6
    assert [s.card for s in st.hand] == [None, None, None, None]
    assert any("no card templates yet" in i for i in st.issues)


def test_battle_state_feeds_the_validator_as_recommendations(tmp_path):
    img = battle(elixir=6, hand=("Knight", "Archers", "Fireball", "Giant"))
    ov = OriginalVision(templates_dir=library(tmp_path, img, ["Knight", "Archers", "Fireball", "Giant"]))
    st = observe_state(Frame(img, time.time(), 1, "window", (146, 198), 20.0, {}), vision=ov)
    assert st.connection == "connected" and st.in_gameplay and st.hand_names == ["Knight", "Archers", "Fireball", "Giant"]
    assert st.position_source == "original_layout" and "left_bridge" in st.positions
    lb = st.positions["left_bridge"]
    assert lb["x"] < img.shape[1] / 2 and lb["screen_x"] == lb["x"] + 146
    v = GameStateValidator()
    ok = v.evaluate(IncomingCommand("deploy", "Knight", "left_bridge", None, "executable", 5, 0.95), st)
    assert ok.status == Status.VALID and ok.to_dict()["execute"] is False
    low = v.evaluate(IncomingCommand("deploy", "Giant", "right_bridge", None, "executable", 5, 0.95),
                     observe_state(Frame(battle(elixir=2, hand=("Knight", "Archers", "Fireball", "Giant")),
                                         time.time(), 2, "window", (0, 0), 20.0, {}), vision=ov))
    assert low.status == Status.INSUFFICIENT_ELIXIR
    missing = v.evaluate(IncomingCommand("deploy", "Minions", "left_bridge", None, "executable", 5, 0.95), st)
    assert missing.status == Status.CARD_UNAVAILABLE


# ------------------------------------------------------------------ the card-learning tool
def test_card_template_tool_learns_from_labelled_screenshots(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("p5cards", ROOT / "scripts" / "phase5_card_templates.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    shots = tmp_path / "phase5_probe"
    shots.mkdir()
    cv2.imwrite(str(shots / "frame_000.png"), battle(hand=("Knight", "Archers", "Fireball", None)))
    cv2.imwrite(str(shots / "frame_001.png"), battle(hand=("Archers", "Fireball", "Knight", "Giant"), elixir=8))
    menu = battle()
    menu[45:, 80:] = (200, 90, 30)
    cv2.imwrite(str(shots / "frame_002.png"), menu)
    out = tmp_path / "templates"
    # find the groups first, then label them by what each review picture shows
    assert mod.main([str(shots), "--out", str(out), "--no-window", "--labels", str(_labels(tmp_path, {}))]) == 0
    review = sorted((out / "_review").glob("card_*.png"))
    assert len(review) == 4
    names = {}
    for i, p in enumerate(review, 1):
        pic = cv2.imread(str(p))
        names[str(i)] = max(CARDS, key=lambda c: -np.abs(cv2.resize(pic, (20, 24)).astype(int)
                                                          - cv2.resize(pattern(c, 66, 82), (20, 24)).astype(int)).mean())
    names["1"] = names["1"].lower()  # typed in lower case: still resolved
    assert mod.main([str(shots), "--out", str(out), "--no-window", "--labels", str(_labels(tmp_path, names))]) == 0
    assert set(TemplateLibrary(out).images) == {"Knight", "Archers", "Fireball", "Giant"}
    assert mod.resolve("mini pekka", mod.card_names()) == "Mini P.E.K.K.A"
    assert mod.resolve("not a card", mod.card_names()) is None


def _labels(tmp_path: Path, d: dict) -> Path:
    p = tmp_path / f"labels_{len(d)}.json"
    p.write_text(json.dumps(d))
    return p


def test_card_tool_and_vision_have_no_input_path():
    banned = ("royalevoice.execution", "pyautogui", "pynput", "adb", "ppadb", "win32api", "Xlib", "SendInput",
              "mouse_event", "keybd_event", "PostMessage", "SendMessage")
    for p in [ROOT / "scripts" / "phase5_card_templates.py", ROOT / "royalevoice" / "targets" / "original_vision.py"]:
        src = p.read_text(encoding="utf-8")
        assert not [b for b in banned if b in src], p


# ------------------------------------------------------------------ in the app
def test_app_gives_a_valid_recommendation_for_the_original_game_and_never_clicks(tmp_path):
    """A VALID command on the original game stays a recommendation: no executor exists, and an
    input backend that could reach a 'Clash Royale' window receives nothing."""
    from royalevoice.config import Settings
    from royalevoice.execution.config import ExecutionConfig
    from royalevoice.execution.simulator_adapter import SimulatorAdapter
    from royalevoice.execution.windows import FakeBackend, WindowInfo
    from royalevoice.hud.controller import AppController, HudPreferences
    from royalevoice.hud.history import VALID
    from royalevoice.targets import ORIGINAL
    from royalevoice.targets.original import OriginalGameFinder, OriginalGameSource
    from royalevoice.targets.windows_enum import WindowRecord

    hand = ("Knight", "Archers", "Fireball", "Giant")
    img = battle(elixir=7, hand=hand)
    library(tmp_path, img, list(hand))  # the user's own templates, in the user folder
    client = Rect(146, 198, img.shape[1], img.shape[0])
    game = WindowRecord("265142", "Clash Royale - SilkenVariant11", "crosvm.exe", 500, "cls", client, client,
                        False, True, True)

    def frames():
        i = 0
        while True:  # a live picture (one pixel changes) so it isn't reported as frozen
            f = img.copy()
            f[0, 0] = (i % 255, 0, 0)
            i += 1
            yield f

    it = frames()
    src = OriginalGameSource(OriginalGameFinder(lister=lambda: [game]), grabber=lambda r: next(it),
                             top_window_at=lambda x, y: "265142")
    backend = FakeBackend([WindowInfo("265142", "Clash Royale - SilkenVariant11", client)])
    c = AppController(Settings(user_dir=str(tmp_path)), ExecutionConfig(log_path=str(tmp_path / "x.jsonl")),
                      HudPreferences(game_target=ORIGINAL, execution_on_launch=True, capture_fps=15),
                      source_factory=lambda: src, adapter=SimulatorAdapter(backend), user_dir=tmp_path)
    c.start()
    try:
        end = time.time() + 5
        while time.time() < end and not c.snapshot().in_gameplay:
            time.sleep(0.02)
        st = c.snapshot()
        assert st.in_gameplay and st.hand_names == list(hand) and st.elixir_whole == 7
        assert c.runtime.executor is None and c.set_execution(True) == "recommend"
        assert c.submit_text("Knight left bridge")
        end = time.time() + 5
        while time.time() < end and (c.history.latest() is None or c.history.latest().commands[0].validation is None):
            time.sleep(0.02)
        cmd = c.history.latest().commands[0]
        assert cmd.status == VALID and cmd.validation == "valid" and cmd.result == "recommendation only"
        assert backend.presses == []
    finally:
        assert c.shutdown()["threads_left"] == []


def test_next_card_preview_is_read(tmp_path):
    from royalevoice.targets.original_vision import next_rect

    img = battle(hand=("Knight", "Archers", "Fireball", "Giant"))
    folder = library(tmp_path, img, ["Knight", "Archers", "Fireball", "Giant"])
    nr = next_rect(find_viewport(img))
    img[nr.y:nr.bottom, nr.x:nr.right] = pattern("Archers", nr.w, nr.h)
    r = OriginalVision(templates_dir=folder).read(img)
    assert r.next_card is not None and r.next_card.card == "Archers"
    st = observe_state(Frame(img, time.time(), 1, "window", (0, 0), 1.0, {}), vision=OriginalVision(templates_dir=folder))
    assert st.next_card.index == -1 and st.next_card.card == "Archers"


def test_replay_tool_checks_a_command_on_recorded_pictures(tmp_path):
    import importlib.util
    import sys

    sys.path.insert(0, str(ROOT / "scripts"))
    spec = importlib.util.spec_from_file_location("p5replay", ROOT / "scripts" / "phase5_replay.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    hand = ("Knight", "Archers", "Fireball", "Giant")
    shots = tmp_path / "shots"
    shots.mkdir()
    first = battle(elixir=6, hand=hand)
    folder = library(tmp_path, first, list(hand))
    cv2.imwrite(str(shots / "frame_000.png"), first)
    cv2.imwrite(str(shots / "frame_001.png"), battle(elixir=1, hand=hand))
    out = tmp_path / "replay"
    assert mod.main([str(shots), "--templates", str(folder), "--command", "knight left bridge", "--out", str(out)]) == 0
    rep = json.loads((out / "replay.json").read_text())
    assert rep["battle"] == 2 and rep["templates"] == 4
    assert [r["command"][0]["status"] for r in rep["rows"]] == ["valid", "insufficient_elixir"]
    assert len(list(out.glob("replay_*.png"))) == 2
    src = (ROOT / "scripts" / "phase5_replay.py").read_text()
    assert not [b for b in ("royalevoice.execution", "pyautogui", "pynput", "SendInput", "win32api") if b in src]
