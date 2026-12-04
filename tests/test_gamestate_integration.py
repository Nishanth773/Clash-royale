"""Coordinates, calibration, GameState, and Phase 1 -> GameState validation."""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import pytest

from royalevoice.game.game_state import CardSlotState, GameState, GameStateStore
from royalevoice.game.simulator_connection import ConnectionPolicy, connection_status
from royalevoice.integration.command_validator import GameStateValidator, Status
from royalevoice.integration.phase1_adapter import Phase1FormatError, commands_from_phase1
from royalevoice.vision.calibration import Calibration, calibrate
from royalevoice.vision.coordinate_mapper import POSITION_SIDES, CoordinateMapper
from royalevoice.vision.pipeline import VisionPipeline, VisionService
from royalevoice.vision.screen_capture import ArraySource, Frame, ScreenCapture
from royalevoice.vision.screen_detector import ScreenDetector

PHASE1_POSITIONS = json.loads((Path(__file__).resolve().parents[1] / "royalevoice/config/positions.json").read_text())


def frame(img, idx=1, t=None, source="window", origin=(0, 0)):
    return Frame(img, t or time.time(), idx, source, origin)


# ------------------------------------------------------------ coordinates
def test_every_phase1_position_is_mapped(make_game, render):
    names = [p["name"] for p in PHASE1_POSITIONS["positions"]]
    L = ScreenDetector().detect(render(make_game()))
    m = CoordinateMapper().map(L)
    for n in names + ["left", "right", "left_lane", "right_lane", "front", "back", "center"]:
        p = m.get(n)
        assert p is not None, n
        assert 0 <= p.u <= 1 and 0 <= p.v <= 1


def test_position_sides_match_phase1(make_game, render):
    for p in PHASE1_POSITIONS["positions"]:
        assert POSITION_SIDES[p["name"]] == p["side"]


def test_positions_are_resolution_independent(make_game, render):
    g = make_game()
    maps = [CoordinateMapper().map(ScreenDetector().detect(render(g, s))) for s in [(540, 960), (1280, 720), (1080, 1920)]]
    for name in POSITION_SIDES:
        us = [m.positions[name].u for m in maps]
        vs = [m.positions[name].v for m in maps]
        assert max(us) - min(us) < 0.015 and max(vs) - min(vs) < 0.015, name


def test_positions_land_in_the_right_place(make_game, render):
    L = ScreenDetector().detect(render(make_game()))
    m = CoordinateMapper().map(L)
    river = L.arena.river
    lb, rb = L.arena.bridges
    p = m.positions
    assert lb.x <= p["left_bridge"].x <= lb.right and p["left_bridge"].y > river.bottom
    assert rb.x <= p["right_bridge"].x <= rb.right
    assert p["back_center"].y > L.arena.towers["player_king"].center[1]
    assert p["enemy_king_tower"].y < river.y
    assert p["left"].x == p["left_bridge"].x  # Phase 1 says plain "left" = left bridge
    t = L.arena.towers["enemy_left"]
    assert t.x <= p["enemy_left_tower"].x <= t.right and t.y <= p["enemy_left_tower"].y <= t.bottom


def test_screen_coordinates_include_window_origin(make_game, render):
    L = ScreenDetector().detect(render(make_game()))
    m = CoordinateMapper().map(L, origin=(300, 120))
    c = m.positions["center"]
    assert (c.screen_x - c.x, c.screen_y - c.y) == (300, 120)


def test_calibration_roundtrip_and_fallback(tmp_path, make_game, render):
    g = make_game()
    det = ScreenDetector()
    layouts = [det.detect(render(g, (540, 960))) for _ in range(3)]
    cal = calibrate(layouts)
    path = cal.save(tmp_path / "cal.json")
    cal2 = Calibration.load(path)
    assert cal2.landmarks.bridge_left_u == pytest.approx(cal.landmarks.bridge_left_u)
    # arena not detectable in this frame -> calibration supplies it for the same window size
    blank = det.detect(np.zeros((960, 540, 3), np.uint8))
    m = CoordinateMapper(cal2).map(blank)
    assert m.source == "calibration" and m.confidence < 1
    live = CoordinateMapper().map(layouts[0])
    assert abs(m.positions["left_bridge"].x - live.positions["left_bridge"].x) <= 2


def test_calibration_needs_clean_frames():
    with pytest.raises(ValueError):
        calibrate([ScreenDetector().detect(np.zeros((960, 540, 3), np.uint8))])


def test_calibration_position_override(make_game, render):
    cal = Calibration(position_overrides={"center": [0.5, 0.6]})
    m = CoordinateMapper(cal).map(ScreenDetector().detect(render(make_game())))
    assert m.positions["center"].v == pytest.approx(0.6)


# --------------------------------------------------------------- GameState
def test_pipeline_builds_gamestate_from_pixels(make_game, render):
    g = make_game(seed=7)
    g.elixir.value = 6.5
    p = VisionPipeline(confirm_frames=1)
    st = p.process(frame(render(g)))
    assert st.connected and st.in_gameplay
    assert st.hand_names == [c.name for c in g.deck.hand]
    assert st.next_card.card == g.deck.next_card.name
    assert st.elixir == pytest.approx(6.5, abs=0.15) and st.elixir_whole == 6 and st.elixir_confidence > 0.6
    assert st.screen_resolution == (540, 960)
    assert len(st.towers) == 6 and len(st.bridges) == 2 and "left_bridge" in st.positions
    assert st.position_source == "detected"
    for k in ("capture", "arena_detect", "cards", "elixir", "mapping", "vision_total", "frame_to_state"):
        assert k in st.latency_ms
    json.dumps(st.to_dict())  # serialisable


def test_vision_service_updates_store_continuously(make_game, render):
    g = make_game(seed=7)
    imgs = []
    for _ in range(3):
        imgs += [render(g)] * 3
        g.elixir.value = 10
        g.play(0)
    store = GameStateStore()
    seen = []
    store.add_listener(lambda s: seen.append((s.frame_index, tuple(s.hand_names))))
    svc = VisionService(ScreenCapture(ArraySource(imgs), fps=60), VisionPipeline(confirm_frames=2), store)
    svc.start()
    t0 = time.time()
    while not svc.capture.finished and time.time() - t0 < 10:
        time.sleep(0.02)
    time.sleep(0.3)
    svc.stop()
    assert store.updates >= 6 and svc.errors == 0
    assert len({h for _, h in seen}) >= 3  # the hand changed as cards were played
    assert [i for i, _ in seen] == sorted(i for i, _ in seen)


def test_connection_states():
    pol = ConnectionPolicy(stale_after_s=1.0, disconnect_after_errors=3)
    now = time.time()
    assert connection_status("window", "gameplay", 0, now, pol, now) == "connected"
    assert connection_status("window", "overlay", 0, now, pol, now) == "connected"
    assert connection_status("window", "gameplay", 0, now - 5, pol, now) == "stale"
    assert connection_status("window", "gameplay", 3, now, pol, now) == "disconnected"
    assert connection_status("monitor", "no_game", 0, now, pol, now) == "no_window"
    assert connection_status("window", "no_game", 0, now, pol, now) == "no_gameplay"
    assert connection_status("window", "gameplay", 0, None, pol, now) == "disconnected"


def test_store_snapshot_is_a_copy():
    s = GameStateStore()
    s.update(GameState(elixir=3.0))
    snap = s.snapshot()
    snap.elixir = 9
    assert s.snapshot().elixir == 3.0


# --------------------------------------------------------- Phase 1 adapter
def test_adapter_reads_real_phase1_output(parser, validator):
    report = validator.validate(parser.parse("pause then hog left bridge"))
    for src in (report, report.to_dict(), json.loads(json.dumps(report.to_dict()))):
        cmds = commands_from_phase1(src)
        assert [c.action for c in cmds] == ["pause", "deploy"]  # Phase 1 dispatch order
        assert cmds[1].card == "Hog Rider" and cmds[1].position == "left_bridge" and cmds[1].executable


@pytest.mark.parametrize("bad", [{"commands": []}, {"schema_version": "9.9", "commands": []},
                                 {"schema_version": "1.0"}, {"schema_version": "1.0", "commands": [{"card": "x"}]}, "text"])
def test_adapter_rejects_unknown_formats(bad):
    with pytest.raises(Phase1FormatError):
        commands_from_phase1(bad)


# ------------------------------------------------------ GameState validator
@pytest.fixture
def live_state(make_game, render):
    def build(elixir=7.0, seed=7, size=(540, 960), running=True, plays=()):
        g = make_game(seed=seed)
        g.elixir.value = 10
        for p in plays:
            g.play(p)
        g.elixir.value = elixir
        g.running = running
        st = VisionPipeline(confirm_frames=1).process(frame(render(g, size), origin=(100, 50)))
        return g, st

    return build


def _recs(parser, validator, text, state, gv=None):
    cmds = commands_from_phase1(validator.validate(parser.parse(text)))
    return (gv or GameStateValidator()).evaluate_all(cmds, state)


def test_valid_recommendation_has_slot_target_and_never_executes(parser, validator, live_state):
    g, st = live_state(elixir=7)
    card = g.deck.hand[2].name
    r = _recs(parser, validator, f"{card} left bridge", st)[0]
    assert r.status is Status.VALID and r.slot == 2
    assert r.target == {k: st.positions["left_bridge"][k] for k in ("u", "v", "x", "y", "screen_x", "screen_y")}
    assert r.target["screen_x"] == r.target["x"] + 100
    d = r.to_dict()
    assert d["execute"] is False and d["mode"] == "recommendation_only"


def test_card_unavailable(parser, validator, live_state):
    g, st = live_state()
    missing = next(c.name for c in g.deck.queue)
    r = _recs(parser, validator, f"{missing} in the middle", st)[0]
    assert r.status is Status.CARD_UNAVAILABLE


def test_insufficient_elixir_with_wait_estimate(parser, validator, live_state):
    g, st = live_state(elixir=1.0)
    card = max(g.deck.hand, key=lambda c: c.elixir)
    r = _recs(parser, validator, f"{card.name} middle", st)[0]
    assert r.status is Status.INSUFFICIENT_ELIXIR
    assert r.elixir["cost"] == card.elixir and r.elixir["wait_s"] == pytest.approx((card.elixir - st.elixir) * 2.8, abs=0.2)


def test_sequence_uses_projected_elixir(parser, validator, live_state):
    g, st = live_state(elixir=5.0, seed=7)  # hand: The Log(2) Knight(3) Fireball(4) Musketeer(4)
    assert st.hand_names == ["The Log", "Knight", "Fireball", "Musketeer"]
    recs = _recs(parser, validator, "knight in the middle then fireball the right bridge", st)
    assert recs[0].status is Status.VALID
    assert recs[1].status is Status.INSUFFICIENT_ELIXIR and recs[1].projected  # 5 - 3 = 2 < 4


def test_unknown_position_when_arena_not_mapped(parser, validator, live_state):
    _, st = live_state()
    st.positions.pop("left_bridge")
    r = _recs(parser, validator, f"{st.hand_names[0]} left bridge", st)[0]
    assert r.status is Status.UNKNOWN_POSITION


def test_low_recognition_confidence(parser, validator, live_state):
    _, st = live_state()
    st.hand[1] = CardSlotState(1, None, 0.1)
    r = _recs(parser, validator, "hog rider middle", st)[0]  # not visible, and slot 1 unreadable
    assert r.status is Status.LOW_RECOGNITION_CONFIDENCE
    _, st2 = live_state()
    st2.elixir_confidence = 0.1
    r2 = _recs(parser, validator, f"{st2.hand_names[0]} middle", st2)[0]
    assert r2.status is Status.LOW_RECOGNITION_CONFIDENCE


def test_disconnected_stale_and_stopped(parser, validator, live_state):
    _, st = live_state()
    card = st.hand_names[0]
    st_disc = GameState()  # nothing ever captured
    assert _recs(parser, validator, f"{card} middle", st_disc)[0].status is Status.SIMULATOR_DISCONNECTED
    st.frame_timestamp -= 10
    assert _recs(parser, validator, f"{card} middle", st)[0].status is Status.STALE_STATE
    _, st_stop = live_state(running=False)
    assert st_stop.screen_status == "overlay"
    assert _recs(parser, validator, f"{card} middle", st_stop)[0].status is Status.NOT_IN_GAMEPLAY


def test_phase1_refusals_and_controls_pass_through(parser, validator, live_state):
    _, st = live_state()
    r = _recs(parser, validator, "hog at the bridge", st)[0]
    assert r.status is Status.NOT_EXECUTABLE and r.reasons
    r = _recs(parser, validator, "stop", st)[0]
    assert r.status is Status.CONTROL and r.action == "stop"
    r = _recs(parser, validator, "knight on their king tower", st)[0]
    assert r.status is Status.NOT_EXECUTABLE


def test_correction_applies_to_previous_command(parser, validator, live_state):
    _, st = live_state()
    gv = GameStateValidator()
    assert _recs(parser, validator, "no, right bridge", st, gv)[0].status is Status.NOTHING_TO_CORRECT
    first = _recs(parser, validator, f"{st.hand_names[1]} left bridge", st, gv)[0]
    assert first.ok
    fixed = _recs(parser, validator, "no, right bridge", st, gv)[0]
    assert fixed.ok and fixed.card == first.card and fixed.position == "right_bridge"


def test_assist_session_text_end_to_end(tmp_path, make_game, render):
    from royalevoice.app import build_pipeline
    from royalevoice.config import Settings
    from royalevoice.integration.runner import AssistSession, format_recommendations

    g = make_game(seed=7)
    g.elixir.value = 8
    store = GameStateStore()
    store.update(VisionPipeline(confirm_frames=1).process(frame(render(g))))
    s = AssistSession(build_pipeline(Settings(user_dir=str(tmp_path))), store, log_path=tmp_path / "rec.jsonl")
    out = s.handle_text("Drop Valkyrie in the middle, then Fireball the right bridge")
    assert [r["status"] for r in out["recommendations"]] == ["card_unavailable", "valid"]
    assert "phase1_interpret" in out["timings_ms"] and "gamestate_validation" in out["timings_ms"]
    assert out["phase1"]["schema_version"] == "1.0"
    assert (tmp_path / "rec.jsonl").read_text().count("\n") == 1
    assert "VALID" in format_recommendations(out)


def test_assist_session_receives_voice_engine_results(tmp_path, make_game, render, parser, validator):
    """Phase 1 VoiceEngine (audio -> VAD -> recogniser -> parser) feeding Phase 2.
    A scripted recogniser stands in for Whisper; everything else is the real Phase 1 engine."""
    from royalevoice.app import build_pipeline
    from royalevoice.config import Settings
    from royalevoice.integration.runner import AssistSession
    from royalevoice.voice.engine import VoiceEngine
    from royalevoice.voice.sources import FileSource
    from tests_helpers_voice import ScriptedRecognizer, noise, tone

    g = make_game(seed=7)
    g.elixir.value = 8
    store = GameStateStore()
    store.update(VisionPipeline(confirm_frames=1).process(frame(render(g))))
    session = AssistSession(build_pipeline(Settings(user_dir=str(tmp_path))), store)
    outs = []
    audio = np.concatenate([noise(0.5), tone(0.8), noise(1.0)])
    eng = VoiceEngine(FileSource(audio=audio, realtime=False), ScriptedRecognizer(["Fireball the left bridge"]),
                      parser, validator, Settings(), on_result=lambda r: outs.append(session.handle_voice(r)))
    eng.start()
    assert eng.wait_until_idle(10)
    eng.stop()
    assert eng.errors == [] and len(outs) == 1
    rec = outs[0]["recommendations"][0]
    assert (rec["status"], rec["card"], rec["slot"], rec["execute"]) == ("valid", "Fireball", 2, False)
    assert "asr" in outs[0]["timings_ms"]


# ------------------------------------------------- vision reads pixels only
def test_runtime_vision_code_does_not_read_simulator_state():
    root = Path(__file__).resolve().parents[1] / "royalevoice"
    runtime = ["vision/screen_capture.py", "vision/screen_detector.py", "vision/arena_detector.py",
               "vision/card_detector.py", "vision/card_tracker.py", "vision/elixir_detector.py",
               "vision/coordinate_mapper.py", "vision/calibration.py", "vision/pipeline.py",
               "game/game_state.py", "game/simulator_connection.py",
               "integration/phase1_adapter.py", "integration/command_validator.py", "integration/runner.py"]
    for f in runtime:
        src = (root / f).read_text()
        assert "simulator" not in [line.split()[1].split(".")[-1] for line in src.splitlines()
                                   if line.startswith(("from ..simulator", "import royalevoice.simulator", "from royalevoice.simulator"))], f
        assert "from ..simulator" not in src and "royalevoice.simulator" not in src, f
