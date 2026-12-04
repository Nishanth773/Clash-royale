"""Training simulator: runs on its own, rotation, elixir, start/stop, reset, any size."""

from __future__ import annotations

import numpy as np
import pytest

from royalevoice.simulator import SimulatorConfig, SimulatorGame
from royalevoice.simulator.cards import CardSpec, Deck
from royalevoice.simulator.elixir import ElixirModel


def test_initial_state(make_game):
    g = make_game(seed=7)
    assert len(g.deck.hand) == 4 and len(g.deck.queue) == 4
    assert {c.name for c in g.deck.hand + g.deck.queue} == set(SimulatorConfig().deck)
    assert g.elixir.value == 5.0 and g.running


def test_rotation_played_card_goes_to_back():
    cards = [CardSpec(f"c{i}", 1, "troop") for i in range(8)]
    d = Deck(cards, seed=None)
    hand0, nxt = list(d.hand), d.next_card
    played = d.play(2)
    assert played == hand0[2]
    assert d.hand[2] == nxt
    assert d.queue[-1] == played
    for _ in range(20):  # cycle stays a permutation of the 8 cards
        d.play(0)
    assert sorted(c.name for c in d.hand + d.queue) == sorted(c.name for c in cards)


def test_play_spends_elixir_and_rotates(make_game):
    g = make_game(seed=7)
    g.elixir.value = 10
    card, nxt = g.deck.hand[1], g.deck.next_card
    assert g.play(1) == card
    assert g.elixir.value == pytest.approx(10 - card.elixir)
    assert g.deck.hand[1] == nxt


def test_cannot_play_without_elixir_or_when_stopped(make_game):
    g = make_game(seed=7)
    g.elixir.value = 0.5
    assert g.play(0) is None and g.message == "not enough elixir"
    g.elixir.value = 10
    g.toggle_running()
    assert g.play(0) is None and g.message == "simulator stopped"


def test_elixir_regenerates_and_caps():
    e = ElixirModel(0, 10, 1 / 2.8)
    e.tick(2.8)
    assert e.value == pytest.approx(1.0)
    e.tick(1000)
    assert e.value == 10
    with pytest.raises(ValueError):
        ElixirModel(1).spend(3)


def test_stop_freezes_time_and_reset(make_game):
    g = make_game(seed=7)
    g.toggle_running()
    v = g.elixir.value
    g.tick(5)
    assert g.elixir.value == v
    g.toggle_running()
    g.tick(2.8)
    assert g.elixir.value == pytest.approx(v + 1)
    g.play(0)
    g.reset()
    assert g.elixir.value == 5.0 and g.deck.plays == 0


@pytest.mark.parametrize("deck", [["Knight"] * 8, ["Knight", "Valkyrie"], ["Not a card"] + SimulatorConfig().deck[:7]])
def test_bad_deck_rejected(deck):
    with pytest.raises(ValueError):
        SimulatorGame(SimulatorConfig(deck=deck))


@pytest.mark.parametrize("size", [(540, 960), (1280, 720), (400, 700), (1080, 1920)])
def test_renders_at_any_window_size(make_game, render, size):
    img = render(make_game(), size)
    assert img.shape == (size[1], size[0], 3)
    assert img.std() > 20  # not a blank frame


def test_letterbox_keeps_aspect(render, make_game):
    from royalevoice.simulator.render import Renderer

    s, ox, oy = Renderer.viewport((1280, 720))
    assert s == pytest.approx(720 / 800) and ox > 0 and oy == 0
    img = render(make_game(), (1280, 720))
    assert np.all(img[:, : ox - 1] == img[0, 0])  # side bars are plain background


def test_card_art_is_unique_per_card(catalog):
    import pygame

    from royalevoice.simulator.cards import draw_card_face

    pygame.font.init()
    seen = set()
    for n, c in catalog.cards.items():
        surf = draw_card_face(CardSpec(n, c.elixir, c.kind), 84, 108)
        key = pygame.image.tobytes(surf, "RGB")
        assert key not in seen, n
        seen.add(key)


def test_simulator_cli_runs_headless(tmp_path, monkeypatch):
    """The real window loop starts, renders and exits on its own (SDL dummy driver)."""
    from royalevoice.simulator.main import main

    assert main(["--seconds", "0.5", "--width", "300", "--height", "540"]) == 0


def test_screenshot_saves_ground_truth(tmp_path, make_game):
    import json

    import pygame

    from royalevoice.simulator.main import save_screenshot
    from royalevoice.simulator.render import Renderer

    pygame.font.init()
    g = make_game()
    surf = pygame.Surface((540, 960))
    Renderer().draw(surf, g)
    png = save_screenshot(surf, g, str(tmp_path))
    assert png.exists()
    assert json.loads(png.with_suffix(".json").read_text())["hand"] == [c.name for c in g.deck.hand]
