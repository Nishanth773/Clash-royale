"""Phase 4: the PySide6 window on top of the real controller (offscreen Qt platform).

Frames and input come from tests/virtual_sim.py (the real simulator game rendered off-screen,
FakeBackend clicks routed to its mouse handler). Skipped when PySide6 is not installed.
"""
from __future__ import annotations

import os
import time

import pytest

if not os.environ.get("DISPLAY"):  # headless: Qt's offscreen platform; under xvfb-run the real X11 one
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from royalevoice.config import Settings  # noqa: E402
from royalevoice.execution.config import ExecutionConfig  # noqa: E402
from royalevoice.execution.simulator_adapter import SimulatorAdapter  # noqa: E402
from royalevoice.hud import theme  # noqa: E402
from royalevoice.hud.controller import AppController, HudPreferences  # noqa: E402
from royalevoice.hud.history import CANCELLED, COMPLETED  # noqa: E402
from virtual_sim import VirtualSimulator  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


@pytest.fixture
def ui(qapp, tmp_path):
    from royalevoice.hud.window import MainWindow

    made = []

    def make(execute=True, input_delay_s=0.05):
        sim = VirtualSimulator()
        sim.game.elixir.value = 10
        c = AppController(Settings(user_dir=str(tmp_path)),
                          ExecutionConfig(log_path=str(tmp_path / "x.jsonl"), input_delay_s=input_delay_s),
                          HudPreferences(execution_on_launch=execute, capture_fps=20),
                          source_factory=lambda: sim,
                          adapter=SimulatorAdapter(sim.backend, input_delay_s=input_delay_s), user_dir=tmp_path)
        c.start()
        w = MainWindow(c)
        w.show()
        made.append(w)
        return sim, c, w

    yield make
    for w in made:
        if w.isVisible():
            w.close()
        assert w.shutdown_report["threads_left"] == []


def pump(qapp, until=None, timeout=5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        qapp.processEvents()
        if until is not None and until():
            return True
        time.sleep(0.02)
    return until is None


def test_dashboard_shows_values_from_vision(qapp, ui):
    sim, c, w = ui()
    assert pump(qapp, lambda: w.hand_badge.text() == "4 recognised")
    # card images are cropped only from the exact frame the GameState came from
    assert pump(qapp, lambda: all(not t.image.pixmap().isNull() for t in w.card_tiles))
    truth = sim.truth()
    assert [t.name.text() for t in w.card_tiles] == truth["hand"]
    for t, name in zip(w.card_tiles, truth["hand"]):
        assert t.cost.text() == f"{c.card_cost(name)} elixir"
        assert t.conf_text.text().startswith("confidence ")
        assert t.image.pixmap() is not None and not t.image.pixmap().isNull()  # real crop of the frame
    st = c.snapshot()
    assert w.elixir_value.text() == f"{st.elixir:.1f}" or abs(float(w.elixir_value.text()) - st.elixir) < 0.3
    assert w.sim_badge.text() == "connected"
    assert "6/6" in w.a_towers.text() and w.a_bridges.text() == "2/2"
    assert w.preview._img is not None  # live frame painted
    assert w.exec_toggle.text() == "Execution: on"


def test_typed_command_flows_to_history_and_lifecycle(qapp, ui):
    sim, c, w = ui()
    pump(qapp, lambda: w.hand_badge.text() == "4 recognised")
    w.text_in.setText("Knight left bridge")
    w.text_in.returnPressed.emit()
    # row 0: the phrase; row 1: its command
    assert pump(qapp, lambda: w.table.rowCount() == 2 and w.table.item(1, 4).text() == COMPLETED, 10)
    assert w.table.item(0, 1).text() == "“Knight left bridge”  ·  typed"
    assert w.table.item(1, 1).text() == "deploy Knight" and w.table.item(1, 2).text() == "left_bridge"
    assert w.table.item(1, 3).text() == "valid"
    assert [d.card for d in sim.game.deployments] == ["Knight"]
    assert w.exec_phrase.text() == "“Knight left bridge”"
    pump(qapp, timeout=0.3)
    assert w.m["validation_ms"].value.text() != "N/A" and w.m["confirmation_ms"].value.text() != "N/A"


def test_stop_and_cancel_buttons(qapp, ui):
    sim, c, w = ui(input_delay_s=0.6)
    pump(qapp, lambda: w.hand_badge.text() == "4 recognised")
    c.submit_text("Knight left bridge and Fireball right bridge")
    assert pump(qapp, lambda: bool(sim.backend.presses), 5)
    w.stop_btn.click()
    assert c.runtime.wait_idle(5)
    pump(qapp, timeout=0.3)
    assert [d.card for d in sim.game.deployments] == []
    results = [w.table.item(i, 4).text() for i in range(w.table.rowCount()) if w.table.item(i, 4)]
    assert results == [CANCELLED, CANCELLED]
    w.resume_btn.click()
    w.pause_btn.click()
    c.submit_text("Knight left bridge")
    assert pump(qapp, lambda: c.executor_state()["pending"] == 1, 5)
    w.cancel_btn.click()
    assert c.executor_state()["pending"] == 0
    assert sim.backend.presses == [] or [d.card for d in sim.game.deployments] == []


def test_execution_toggle_asks_and_recommend_mode_never_clicks(qapp, ui, monkeypatch):
    sim, c, w = ui(execute=False)
    assert w.exec_toggle.text() == "Execution: off" and c.mode == "recommend"
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.StandardButton.No)
    w.exec_toggle.click()  # declined -> stays off
    pump(qapp, timeout=0.2)
    assert c.mode == "recommend" and not w.exec_toggle.isChecked()
    c.submit_text("Knight left bridge")
    assert pump(qapp, lambda: w.table.rowCount() == 2 and w.table.item(1, 4).text() == "valid", 5)
    assert sim.backend.presses == []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes)
    w.exec_toggle.click()
    pump(qapp, timeout=0.2)
    assert c.mode == "execute" and w.exec_toggle.text() == "Execution: on"


def test_unknown_card_tile(qapp, ui):
    sim, c, w = ui()
    orig = c.pipeline.process

    def process(frame, n=0):
        st = orig(frame, n)
        st.hand[1].card, st.hand[1].confidence = None, 0.0
        return st

    c.pipeline.process = process
    assert pump(qapp, lambda: w.card_tiles[1].name.text() == "Unknown")
    assert w.card_tiles[1].avail.text() == "not recognised" and w.hand_badge.text() == "1 unknown"


def test_performance_shows_na_until_measured(qapp, ui):
    sim, c, w = ui()
    pump(qapp, timeout=0.5)
    for k in ("voice_asr_ms", "voice_total_ms", "validation_ms", "execution_ms", "confirmation_ms"):
        assert w.m[k].value.text() == "N/A", k
    assert pump(qapp, lambda: w.m["vision_fps"].value.text() not in ("N/A", "0.0"))


def test_close_shuts_everything_down(qapp, ui):
    sim, c, w = ui()
    pump(qapp, timeout=0.3)
    w.close()
    rep = w.shutdown_report
    assert rep["threads_left"] == [] and "executor and vision stopped" in rep["steps"]
    assert not c.vision_running and not c.started


def test_game_target_selector_original_is_read_only(qapp, tmp_path):
    """Phase 5: switching the header's Game box to Original Clash Royale (fake window list and
    synthetic pixels here; not real-game evidence)."""
    import numpy as np

    from royalevoice.hud.window import MainWindow
    from royalevoice.targets.original import OriginalGameFinder, OriginalGameSource
    from royalevoice.targets.windows_enum import WindowRecord
    from royalevoice.vision.geometry import Rect

    sim = VirtualSimulator()
    rng = np.random.default_rng(0)
    gw = WindowRecord("10", "Clash Royale", "crosvm.exe", 1, None, Rect(0, 0, 600, 1000), Rect(0, 0, 600, 1000))
    game = OriginalGameSource(OriginalGameFinder(lister=lambda: [gw]),
                              grabber=lambda r: rng.integers(0, 255, (r.h, r.w, 3), np.uint8),
                              top_window_at=lambda x, y: "10")
    c = AppController(Settings(user_dir=str(tmp_path)), ExecutionConfig(log_path=str(tmp_path / "x.jsonl")),
                      HudPreferences(execution_on_launch=True, capture_fps=20),
                      source_factory=lambda: sim if c.prefs.game_target == "simulator" else game,
                      adapter=SimulatorAdapter(sim.backend, input_delay_s=0.05), user_dir=tmp_path)
    c.start()
    w = MainWindow(c)
    w.show()
    try:
        assert pump(qapp, lambda: w.exec_toggle.text() == "Execution: on" and w.exec_toggle.isEnabled())
        w.target_box.setCurrentIndex(w.target_box.findData("original"))
        # the fake window shows noise, not a battle: captured, but "no gameplay" (Phase 5 Stage B vision)
        assert pump(qapp, lambda: w.sim_badge_title.text() == "Clash Royale" and w.sim_badge.text() == "no gameplay")
        assert not w.exec_toggle.isEnabled() and w.exec_toggle.text() == "Execution: off"
        assert w.preview_panel.title.text() == "LIVE ORIGINAL GAME"
        assert "Terms of Service" in w.exec_state.text()
        assert pump(qapp, lambda: w.card_tiles[0].name.text() == "—")  # nothing recognised: no invented cards
        w.target_box.setCurrentIndex(w.target_box.findData("simulator"))
        assert pump(qapp, lambda: w.hand_badge.text() == "4 recognised")
        assert w.exec_toggle.isEnabled() and c.mode == "recommend"
    finally:
        w.close()
    assert w.shutdown_report["threads_left"] == []
