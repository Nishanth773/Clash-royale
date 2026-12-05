"""Main window: header, dashboard (panels A-I) and settings page.

The window only displays what AppController reports and forwards button presses to it.
A QTimer drains the controller's event queue and refreshes the panels on the UI thread,
so background threads (vision, voice, executor) never touch widgets.
"""

from __future__ import annotations

import datetime as _dt
import json
from typing import Optional

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QFont, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout,
                               QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
                               QMainWindow, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy,
                               QSpinBox, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from ..execution.config import ExecutionConfig
from . import theme
from .controller import AppController, HudPreferences
from .history import CANCELLED, COMPLETED, CONTROL, EXECUTING, FAILED, PENDING, REJECTED, VALID
from .preview import PreviewWidget, bgr_to_qimage

NA = "N/A"
STEPS = [("received", "Received"), ("interpreted", "Interpreted"), ("gamestate_checked", "GameState checked"),
         ("validated", "Validated"), ("execution_started", "Execution started"), ("done", "Result")]


# ------------------------------------------------------------------ small widgets
def label(text: str = "", name: Optional[str] = None, wrap: bool = False) -> QLabel:
    lb = QLabel(text)
    if name:
        lb.setObjectName(name)
    lb.setWordWrap(wrap)
    return lb


class Badge(QLabel):
    """Small status pill. Colour follows the status keyword."""

    def __init__(self, text: str = "", kind: str = "off") -> None:
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set(text, kind)

    def set(self, text: str, kind: Optional[str] = None) -> None:
        kind = kind or text.lower()
        c = theme.color_for(kind)
        self.setText(text)
        self.setStyleSheet(f"QLabel {{ color: {c}; border: 1px solid {c}; border-radius: 9px; padding: 1px 9px;"
                           f" font-size: 11px; font-weight: 600; background: transparent; }}")


EXEC_TOOLTIP = ("Off: commands are checked and shown as recommendations only.\n"
                "On: valid commands are played in the RoyaleVoice Training Simulator window.")


class Panel(QFrame):
    def __init__(self, title: str, right: Optional[QWidget] = None) -> None:
        super().__init__()
        self.setObjectName("panel")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(14, 12, 14, 14)
        self.body.setSpacing(8)
        head = QHBoxLayout()
        self.title = label(title.upper(), "panelTitle")
        head.addWidget(self.title)
        head.addStretch(1)
        if right is not None:
            head.addWidget(right)
        self.body.addLayout(head)


class Metric(QFrame):
    def __init__(self, title: str, unit: str = "") -> None:
        super().__init__()
        self.setObjectName("tile")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(2)
        self.value = label(NA, "value")
        self.unit = unit
        lay.addWidget(label(title, "faint"))
        lay.addWidget(self.value)

    def set(self, v, fmt: str = "{:.1f}") -> None:
        self.value.setText(NA if v is None else (fmt.format(v) + (f" {self.unit}" if self.unit else "")))


class CardTile(QFrame):
    def __init__(self, slot: int) -> None:
        super().__init__()
        self.setObjectName("cardTile")
        self.slot = slot
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(4)
        top = QHBoxLayout()
        top.addWidget(label(f"Slot {slot + 1}", "faint"))
        top.addStretch(1)
        self.cost = label("", "faint")
        top.addWidget(self.cost)
        lay.addLayout(top)
        self.image = QLabel()
        self.image.setFixedSize(72, 92)
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image.setStyleSheet(f"background: #101216; border-radius: 6px; color: {theme.FAINT};")
        lay.addWidget(self.image, 0, Qt.AlignmentFlag.AlignHCenter)
        self.name = label("—", "value")
        self.name.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.name)
        self.conf = QProgressBar()
        self.conf.setRange(0, 100)
        self.conf.setTextVisible(False)
        self.conf.setFixedHeight(6)
        lay.addWidget(self.conf)
        self.conf_text = label("confidence N/A", "faint")
        self.conf_text.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        lay.addWidget(self.conf_text)
        self.avail = Badge("no data", "off")
        lay.addWidget(self.avail, 0, Qt.AlignmentFlag.AlignHCenter)

    def show_slot(self, slot_state, crop, cost, elixir) -> None:
        if slot_state is None:
            self.name.setText("—")
            self.cost.setText("")
            self.conf.setValue(0)
            self.conf_text.setText("confidence N/A")
            self.avail.set("no data", "off")
            self.image.clear()
            self._state("normal")
            return
        if crop is not None and crop.size:
            q = bgr_to_qimage(crop)
            self.image.setPixmap(QPixmap.fromImage(q).scaled(QSize(72, 92), Qt.AspectRatioMode.KeepAspectRatio,
                                                             Qt.TransformationMode.SmoothTransformation))
        if slot_state.card is None:
            self.name.setText("Unknown")
            self.cost.setText("")
            self.avail.set("not recognised", "warn")
            self._state("unknown")
        else:
            self.name.setText(slot_state.card)
            self.cost.setText(f"{cost} elixir" if cost is not None else "")
            if slot_state.dimmed:
                self.avail.set("dimmed", "warn")
                self._state("dimmed")
            elif cost is not None and elixir is not None and elixir + 1e-6 >= cost:
                self.avail.set("available", "ok")
                self._state("normal")
            elif cost is not None and elixir is not None:
                self.avail.set("needs elixir", "warn")
                self._state("dimmed")
            else:
                self.avail.set("elixir unknown", "off")
                self._state("normal")
        self.conf.setValue(int(round(slot_state.confidence * 100)))
        self.conf_text.setText(f"confidence {slot_state.confidence:.2f}")

    def _state(self, s: str) -> None:
        if self.property("state") != s:
            self.setProperty("state", s)
            self.style().unpolish(self)
            self.style().polish(self)


# ------------------------------------------------------------------ main window
class MainWindow(QMainWindow):
    def __init__(self, controller: AppController) -> None:
        super().__init__()
        self.c = controller
        self.setWindowTitle("RoyaleVoice AI")
        self.resize(1480, 940)
        self.setMinimumSize(1180, 760)
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._build_header())
        self.pages = QStackedWidget()
        self.pages.addWidget(self._build_dashboard())
        self.pages.addWidget(self._build_settings())
        outer.addWidget(self.pages, 1)
        self._history_version = -1
        self._last_frame_index = None
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(int(1000 / max(1.0, self.c.prefs.preview_fps)))
        self.refresh()

    # ============================================================ header (A)
    def _build_header(self) -> QWidget:
        h = QFrame()
        h.setObjectName("header")
        lay = QHBoxLayout(h)
        lay.setContentsMargins(20, 10, 20, 10)
        lay.setSpacing(14)
        mark = QLabel("RV")
        mark.setFixedSize(34, 34)
        mark.setAlignment(Qt.AlignmentFlag.AlignCenter)
        mark.setStyleSheet(f"background: {theme.ACCENT}; border-radius: 8px; font-weight: 700; font-size: 14px;")
        lay.addWidget(mark)
        brand = QVBoxLayout()
        brand.setSpacing(0)
        brand.addWidget(label("RoyaleVoice AI", "brand"))
        brand.addWidget(label("Voice assistant for Clash Royale practice", "brandSub"))
        lay.addLayout(brand)
        lay.addSpacing(18)
        self.nav_dash = QPushButton("Dashboard")
        self.nav_set = QPushButton("Settings")
        grp = QButtonGroup(self)
        for i, b in enumerate((self.nav_dash, self.nav_set)):
            b.setObjectName("nav")
            b.setCheckable(True)
            grp.addButton(b, i)
            lay.addWidget(b)
        self.nav_dash.setChecked(True)
        grp.idClicked.connect(lambda i: self.pages.setCurrentIndex(i))
        lay.addStretch(1)
        # Phase 5: which game the app watches. The original game is read-only (recommendations).
        tcol = QVBoxLayout()
        tcol.setSpacing(2)
        tcol.addWidget(label("Game", "faint"))
        self.target_box = QComboBox()
        self.target_box.addItem("Training Simulator", "simulator")
        self.target_box.addItem("Original Clash Royale", "original")
        self.target_box.setCurrentIndex(max(0, self.target_box.findData(self.c.target.key)))
        self.target_box.setToolTip("Training Simulator: commands can be played for you (Execution switch).\n"
                                   "Original Clash Royale: watch and recommend only; you play the cards.")
        self.target_box.currentIndexChanged.connect(self._switch_target)
        tcol.addWidget(self.target_box)
        lay.addLayout(tcol)
        self.app_badge = Badge("starting", "starting")
        self.sim_badge = Badge("simulator: …", "off")
        self.mic_badge = Badge("mic off", "off")
        self.sim_badge_title = label("Simulator", "faint")
        for txt, b in (("App", self.app_badge), (None, self.sim_badge), ("Microphone", self.mic_badge)):
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(txt, "faint") if txt else self.sim_badge_title)
            col.addWidget(b)
            lay.addLayout(col)
        lay.addSpacing(10)
        self.exec_toggle = QPushButton("Execution: off")
        self.exec_toggle.setObjectName("toggle")
        self.exec_toggle.setCheckable(True)
        self.exec_toggle.setToolTip(EXEC_TOOLTIP)
        self.exec_toggle.clicked.connect(self._toggle_execution)
        lay.addWidget(self.exec_toggle)
        settings = QPushButton("Settings")
        settings.clicked.connect(lambda: (self.nav_set.setChecked(True), self.pages.setCurrentIndex(1)))
        lay.addWidget(settings)
        return h

    # ============================================================ dashboard
    def _build_dashboard(self) -> QWidget:
        page = QWidget()
        grid = QGridLayout(page)
        grid.setContentsMargins(16, 14, 16, 16)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(14)
        grid.addWidget(self._build_preview(), 0, 0, 2, 1)
        mid = QVBoxLayout()
        mid.setSpacing(14)
        mid.addWidget(self._build_cards())
        row = QHBoxLayout()
        row.setSpacing(14)
        row.addWidget(self._build_elixir(), 1)
        row.addWidget(self._build_arena(), 1)
        mid.addLayout(row)
        mid.addWidget(self._build_history(), 1)
        grid.addLayout(mid, 0, 1, 2, 1)
        right = QVBoxLayout()
        right.setSpacing(14)
        right.addWidget(self._build_voice())
        right.addWidget(self._build_execution(), 1)
        right.addWidget(self._build_performance())
        grid.addLayout(right, 0, 2, 2, 1)
        grid.setColumnStretch(0, 27)
        grid.setColumnStretch(1, 46)
        grid.setColumnStretch(2, 31)
        # below this width panels would clip text; smaller screens scroll instead
        page.setMinimumSize(1440, 860)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    # ---- C. preview
    def _build_preview(self) -> QWidget:
        self.overlay_box = QCheckBox("Overlay")
        self.overlay_box.setChecked(self.c.prefs.show_overlay)
        p = Panel("Live simulator", self.overlay_box)
        self.preview_panel = p
        self.preview = PreviewWidget()
        self.preview.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.overlay_box.toggled.connect(lambda v: setattr(self.preview, "show_overlay", v))
        self.preview.show_overlay = self.overlay_box.isChecked()
        p.body.addWidget(self.preview, 1)
        self.preview_info = label("", "mono", wrap=True)
        p.body.addWidget(self.preview_info)
        row = QHBoxLayout()
        self.open_sim_btn = QPushButton("Open simulator")
        self.open_sim_btn.clicked.connect(self._open_simulator)
        row.addWidget(self.open_sim_btn)
        self.vision_btn = QPushButton("Start vision")
        self.vision_btn.clicked.connect(self.c.start_vision)
        row.addWidget(self.vision_btn)
        row.addStretch(1)
        p.body.addLayout(row)
        return p

    # ---- D. cards
    def _build_cards(self) -> QWidget:
        self.hand_badge = Badge("no data", "off")
        p = Panel("Detected cards", self.hand_badge)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.card_tiles = [CardTile(i) for i in range(4)]
        for t in self.card_tiles:
            row.addWidget(t, 1)
        p.body.addLayout(row)
        self.next_label = label("Next card: N/A", "muted")
        p.body.addWidget(self.next_label)
        return p

    # ---- E. elixir
    def _build_elixir(self) -> QWidget:
        self.elixir_badge = Badge("no data", "off")
        p = Panel("Elixir", self.elixir_badge)
        row = QHBoxLayout()
        self.elixir_value = label(NA, "big")
        self.elixir_value.setMinimumWidth(72)  # "10.0" never clips while the value changes
        row.addWidget(self.elixir_value)
        row.addWidget(label("/ 10", "muted"), 0, Qt.AlignmentFlag.AlignBottom)
        row.addStretch(1)
        p.body.addLayout(row)
        self.elixir_bar = QProgressBar()
        self.elixir_bar.setObjectName("elixir")
        self.elixir_bar.setRange(0, 100)
        self.elixir_bar.setTextVisible(False)
        p.body.addWidget(self.elixir_bar)
        self.elixir_conf = label("confidence N/A", "muted")
        self.elixir_detail = label("", "faint", wrap=True)
        self.elixir_afford = label("", "faint", wrap=True)
        for w in (self.elixir_conf, self.elixir_detail, self.elixir_afford):
            p.body.addWidget(w)
        p.body.addStretch(1)
        return p

    # ---- F. arena
    def _build_arena(self) -> QWidget:
        self.arena_badge = Badge("no data", "off")
        p = Panel("Arena and positions", self.arena_badge)
        form = QFormLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(4)
        self.a_arena, self.a_towers, self.a_bridges, self.a_mapping, self.a_capture = (label("N/A", "muted")
                                                                                         for _ in range(5))
        for k, w in (("Arena", self.a_arena), ("Towers", self.a_towers), ("Bridges", self.a_bridges),
                     ("Mapping", self.a_mapping), ("Capture", self.a_capture)):
            form.addRow(label(k, "faint"), w)
        p.body.addLayout(form)
        self.a_positions = label("", "faint", wrap=True)
        p.body.addWidget(self.a_positions)
        p.body.addStretch(1)
        return p

    # ---- H. history
    def _build_history(self) -> QWidget:
        p = Panel("Command history")
        # one row per phrase (time + what was said / typed), then one row per command in it
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("history")
        self.table.setHorizontalHeaderLabels(["Time", "Action and card", "Position", "Validation", "Result"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.setShowGrid(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        hh.setMinimumSectionSize(40)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.table.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.table.setWordWrap(False)
        p.body.addWidget(self.table, 1)
        return p

    # ---- B. voice
    def _build_voice(self) -> QWidget:
        self.voice_badge = Badge("off", "off")
        p = Panel("Voice control", self.voice_badge)
        row = QHBoxLayout()
        self.listen_btn = QPushButton("Start listening")
        self.listen_btn.setObjectName("primary")
        self.listen_btn.clicked.connect(self.c.start_listening)
        self.stop_listen_btn = QPushButton("Stop listening")
        self.stop_listen_btn.clicked.connect(self.c.stop_listening)
        row.addWidget(self.listen_btn)
        row.addWidget(self.stop_listen_btn)
        p.body.addLayout(row)
        self.voice_msg = label("", "faint", wrap=True)
        p.body.addWidget(self.voice_msg)
        p.body.addWidget(label("Last heard", "faint"))
        self.transcript = label("—", "transcript", wrap=True)
        p.body.addWidget(self.transcript)
        form = QFormLayout()
        form.setVerticalSpacing(3)
        self.v_parsed, self.v_card, self.v_pos, self.v_conf = (label("—", "muted") for _ in range(4))
        for k, w in (("Parsed", self.v_parsed), ("Card", self.v_card), ("Position", self.v_pos),
                     ("Confidence", self.v_conf)):
            form.addRow(label(k, "faint"), w)
        p.body.addLayout(form)
        typed = QHBoxLayout()
        self.text_in = QLineEdit()
        self.text_in.setPlaceholderText("Or type a command, e.g. Knight left bridge")
        self.text_in.returnPressed.connect(self._send_text)
        send = QPushButton("Send")
        send.clicked.connect(self._send_text)
        typed.addWidget(self.text_in, 1)
        typed.addWidget(send)
        p.body.addLayout(typed)
        return p

    # ---- G. execution
    def _build_execution(self) -> QWidget:
        self.exec_badge = Badge("recommend", "recommend")
        p = Panel("Command execution", self.exec_badge)
        self.exec_phrase = label("No command yet.", "value", wrap=True)
        p.body.addWidget(self.exec_phrase)
        steps = QHBoxLayout()
        steps.setSpacing(4)
        self.step_labels = []
        for _key, name in STEPS:
            lb = QLabel(name)
            lb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lb.setWordWrap(True)
            lb.setMinimumHeight(34)
            self.step_labels.append(lb)
            steps.addWidget(lb, 1)
        p.body.addLayout(steps)
        self.exec_rows = QVBoxLayout()
        self.exec_rows.setSpacing(4)
        p.body.addLayout(self.exec_rows)
        p.body.addStretch(1)
        self.exec_state = label("", "faint", wrap=True)
        p.body.addWidget(self.exec_state)
        ctl = QHBoxLayout()
        self.stop_btn = QPushButton("STOP")
        self.stop_btn.setObjectName("danger")
        self.stop_btn.setToolTip("Abort the action in progress and discard every queued action")
        self.stop_btn.clicked.connect(self.c.stop_actions)
        self.pause_btn = QPushButton("Pause")
        self.pause_btn.clicked.connect(self.c.pause)
        self.resume_btn = QPushButton("Resume")
        self.resume_btn.clicked.connect(self.c.resume)
        self.cancel_btn = QPushButton("Cancel pending")
        self.cancel_btn.clicked.connect(lambda: self.c.cancel("all"))
        for b in (self.stop_btn, self.pause_btn, self.resume_btn, self.cancel_btn):
            ctl.addWidget(b)
        p.body.addLayout(ctl)
        return p

    # ---- I. performance
    def _build_performance(self) -> QWidget:
        self.perf_panel = Panel("Performance")
        grid = QGridLayout()
        grid.setSpacing(8)
        self.m = {
            "vision_fps": Metric("Vision FPS"), "capture_ms": Metric("Capture", "ms"),
            "vision_ms": Metric("Vision processing", "ms"), "card_confidence": Metric("Card confidence (min)"),
            "voice_asr_ms": Metric("Speech recognition", "ms"), "voice_total_ms": Metric("Speech end → command", "ms"),
            "validation_ms": Metric("Command validation", "ms"), "execution_ms": Metric("Command → card placed", "ms"),
            "confirmation_ms": Metric("Placed → confirmed", "ms"),
        }
        for i, w in enumerate(self.m.values()):
            grid.addWidget(w, i // 3, i % 3)
        self.perf_panel.body.addLayout(grid)
        self.perf_panel.setVisible(self.c.prefs.show_performance)
        return self.perf_panel

    # ============================================================ settings page
    def _build_settings(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        page = QWidget()
        scroll.setWidget(page)
        lay = QGridLayout(page)
        lay.setContentsMargins(20, 18, 20, 20)
        lay.setHorizontalSpacing(16)
        lay.setVerticalSpacing(16)
        s = self.c.settings
        # microphone + voice
        g = QGroupBox("Microphone and voice recognition (Phase 1)")
        f = QFormLayout(g)
        self.s_mic = QComboBox()
        self.s_mic.addItem("System default", None)
        try:
            from ..voice.devices import list_input_devices

            for d in list_input_devices():
                self.s_mic.addItem(f"{d.name}{' (default)' if d.is_default else ''}", d.name)
        except Exception as e:  # no PortAudio / no devices on this machine
            self.s_mic.addItem(f"(no microphones found: {type(e).__name__})", None)
            self.s_mic.setEnabled(False)
        if s.audio.device:
            i = self.s_mic.findData(s.audio.device)
            if i < 0:
                self.s_mic.addItem(str(s.audio.device), s.audio.device)
                i = self.s_mic.count() - 1
            self.s_mic.setCurrentIndex(i)
        f.addRow("Microphone", self.s_mic)
        self.s_backend = QComboBox()
        self.s_backend.addItems(["auto", "faster-whisper", "vosk"])
        self.s_backend.setCurrentText(s.recognizer.backend)
        f.addRow("Recogniser", self.s_backend)
        self.s_model = QComboBox()
        self.s_model.setEditable(True)
        self.s_model.addItems(["tiny.en", "base.en", "small.en"])
        self.s_model.setCurrentText(s.recognizer.whisper_model)
        f.addRow("Whisper model", self.s_model)
        self.s_vosk = QLineEdit(s.recognizer.vosk_model_path or "")
        self.s_vosk.setPlaceholderText("folder of a Vosk model (optional)")
        f.addRow("Vosk model", self.s_vosk)
        self.s_hang = QSpinBox()
        self.s_hang.setRange(150, 1500)
        self.s_hang.setSingleStep(25)
        self.s_hang.setSuffix(" ms")
        self.s_hang.setValue(s.audio.vad_hangover_ms)
        f.addRow("Pause that ends a phrase", self.s_hang)
        self.s_asr = QDoubleSpinBox()
        self.s_asr.setRange(0.0, 1.0)
        self.s_asr.setSingleStep(0.05)
        self.s_asr.setValue(s.validation.min_asr_confidence)
        f.addRow("Min speech confidence", self.s_asr)
        save_v = QPushButton("Save voice settings")
        save_v.setObjectName("primary")
        save_v.clicked.connect(self._save_voice)
        f.addRow("", save_v)
        f.addRow("", label("Applies the next time you press Start listening.", "faint"))
        lay.addWidget(g, 0, 0)
        # execution thresholds
        e = self.c.exec_cfg
        g = QGroupBox("Execution safety thresholds (Phase 3)")
        f = QFormLayout(g)
        self.s_age = QDoubleSpinBox()
        self.s_age.setRange(0.1, 1.0)
        self.s_age.setSingleStep(0.1)
        self.s_age.setSuffix(" s")
        self.s_age.setValue(e.max_state_age_s)
        f.addRow("Max GameState age", self.s_age)
        self.s_cardc = QDoubleSpinBox()
        self.s_cardc.setRange(0.35, 1.0)
        self.s_cardc.setSingleStep(0.05)
        self.s_cardc.setValue(e.min_card_confidence)
        f.addRow("Min card confidence", self.s_cardc)
        self.s_elxc = QDoubleSpinBox()
        self.s_elxc.setRange(0.5, 1.0)
        self.s_elxc.setSingleStep(0.05)
        self.s_elxc.setValue(e.min_elixir_confidence)
        f.addRow("Min elixir confidence", self.s_elxc)
        self.s_conf_to = QDoubleSpinBox()
        self.s_conf_to.setRange(0.2, 10.0)
        self.s_conf_to.setSingleStep(0.5)
        self.s_conf_to.setSuffix(" s")
        self.s_conf_to.setValue(e.confirm_timeout_s)
        f.addRow("Confirmation timeout", self.s_conf_to)
        self.s_delay = QDoubleSpinBox()
        self.s_delay.setRange(0.0, 1.0)
        self.s_delay.setSingleStep(0.02)
        self.s_delay.setSuffix(" s")
        self.s_delay.setValue(e.input_delay_s)
        f.addRow("Delay between clicks", self.s_delay)
        save_e = QPushButton("Save thresholds")
        save_e.setObjectName("primary")
        save_e.clicked.connect(self._save_exec)
        f.addRow("", save_e)
        f.addRow("", label("These can only be made stricter than the Phase 2 defaults. They apply the next time "
                           "execution is switched on.", "faint", wrap=True))
        lay.addWidget(g, 0, 1)
        # vision info (read only)
        g = QGroupBox("Vision configuration (read only)")
        v = QVBoxLayout(g)
        self.s_vision = label("", "mono", wrap=True)
        v.addWidget(self.s_vision)
        lay.addWidget(g, 1, 0)
        self._fill_vision_info()
        # simulator
        g = QGroupBox("Training simulator connection")
        v = QVBoxLayout(g)
        v.addWidget(label(f"Window title: {e.window_title}", "muted"))
        v.addWidget(label("Input is only ever sent to the window with exactly this title.", "faint", wrap=True))
        self.s_sim = label("", "mono", wrap=True)
        v.addWidget(self.s_sim)
        b = QHBoxLayout()
        chk = QPushButton("Check window")
        chk.clicked.connect(self._check_window)
        b.addWidget(chk)
        op = QPushButton("Open simulator")
        op.clicked.connect(self._open_simulator)
        b.addWidget(op)
        b.addStretch(1)
        v.addLayout(b)
        lay.addWidget(g, 1, 1)
        # startup + performance prefs
        pr = self.c.prefs
        g = QGroupBox("Startup and monitoring")
        f = QFormLayout(g)
        self.p_vision = QCheckBox("Start vision when the app opens")
        self.p_vision.setChecked(pr.start_vision_on_launch)
        self.p_sim = QCheckBox("Open the training simulator when the app opens")
        self.p_sim.setChecked(pr.open_simulator_on_launch)
        self.p_listen = QCheckBox("Start listening when the app opens")
        self.p_listen.setChecked(pr.start_listening_on_launch)
        self.p_exec = QCheckBox("Turn execution on when the app opens")
        self.p_exec.setChecked(pr.execution_on_launch)
        self.p_perf = QCheckBox("Show the performance panel")
        self.p_perf.setChecked(pr.show_performance)
        for w in (self.p_vision, self.p_sim, self.p_listen, self.p_exec, self.p_perf):
            f.addRow("", w)
        self.p_capfps = QDoubleSpinBox()
        self.p_capfps.setRange(2, 30)
        self.p_capfps.setValue(pr.capture_fps)
        f.addRow("Capture FPS", self.p_capfps)
        self.p_prevfps = QDoubleSpinBox()
        self.p_prevfps.setRange(2, 30)
        self.p_prevfps.setValue(pr.preview_fps)
        f.addRow("Dashboard refresh FPS", self.p_prevfps)
        save_p = QPushButton("Save preferences")
        save_p.setObjectName("primary")
        save_p.clicked.connect(self._save_prefs)
        f.addRow("", save_p)
        f.addRow("", label("Capture FPS applies at the next start.", "faint"))
        lay.addWidget(g, 2, 0)
        lay.setRowStretch(3, 1)
        return scroll

    def _fill_vision_info(self) -> None:
        from pathlib import Path

        lines = []
        try:
            vc = json.loads((Path(__file__).resolve().parents[1] / "vision" / "vision_config.json").read_text())
            cm = vc.get("card_match", {})
            lines.append(f"card match: min_score {cm.get('min_score')}, min_margin {cm.get('min_margin')}")
            lines.append(f"detection pixels: {vc.get('detection_pixels')}")
        except Exception as ex:
            lines.append(f"vision_config.json unreadable: {ex}")
        tdir = Path(__file__).resolve().parents[1] / "assets" / "cards" / "templates"
        lines.append(f"card templates: {len(list(tdir.glob('*.png')))} ({tdir.name}/)")
        cal = Path(self.c.user_dir) / "calibration.json"
        lines.append(f"calibration: {'saved' if cal.exists() else 'none (positions from live detection)'}")
        lines.append(f"capture: {self.c.prefs.capture_fps:g} FPS")
        self.s_vision.setText("\n".join(lines))

    # ============================================================ actions
    def _send_text(self) -> None:
        t = self.text_in.text().strip()
        if t and self.c.submit_text(t):
            self.text_in.clear()

    def _switch_target(self, _i: int) -> None:
        key = self.target_box.currentData()
        if key == self.c.target.key:
            return
        self.c.switch_target(key)
        self._last_frame_index = -1
        self._history_version = -1

    def _toggle_execution(self, on: bool) -> None:
        if on and not self.c.target.execution_allowed:
            self.exec_toggle.setChecked(False)
            QMessageBox.information(self, "Execution not available", self.c.target.execution_note)
            return
        if on:
            r = QMessageBox.question(
                self, "Turn execution on?",
                "Valid commands will be played with your mouse in the window titled\n"
                "\"RoyaleVoice Training Simulator\" (and nowhere else).\n\nSay or press STOP at any time.")
            if r != QMessageBox.StandardButton.Yes:
                self.exec_toggle.setChecked(False)
                return
        self.c.set_execution(on)

    def _open_simulator(self) -> None:
        self.c.open_simulator()

    def _check_window(self) -> None:
        r = self.c.window_check()
        if r.get("ok"):
            w = r["window"]["rect"]
            self.s_sim.setText(f"found ({r.get('backend')}): {w['w']}x{w['h']} at ({w['x']}, {w['y']})")
        else:
            self.s_sim.setText(f"not found: {r.get('message')}")

    def _save_voice(self) -> None:
        import copy

        s = copy.deepcopy(self.c.settings)
        s.audio.device = self.s_mic.currentData()
        s.recognizer.backend = self.s_backend.currentText()
        s.recognizer.whisper_model = self.s_model.currentText().strip() or s.recognizer.whisper_model
        s.recognizer.vosk_model_path = self.s_vosk.text().strip() or None
        s.audio.vad_hangover_ms = self.s_hang.value()
        s.validation.min_asr_confidence = round(self.s_asr.value(), 2)
        path = self.c.save_settings(s)
        self.voice_msg.setText(f"Voice settings saved to {path}.")

    def _save_exec(self) -> None:
        e = self.c.exec_cfg
        cfg = ExecutionConfig(enabled=False, max_state_age_s=self.s_age.value(),
                              min_card_confidence=self.s_cardc.value(), min_elixir_confidence=self.s_elxc.value(),
                              confirm_timeout_s=self.s_conf_to.value(), input_delay_s=self.s_delay.value(),
                              log_path=e.log_path)
        warnings = self.c.save_execution_config(cfg)
        for k in ("max_state_age_s", "min_card_confidence", "min_elixir_confidence", "confirm_timeout_s",
                  "input_delay_s"):
            setattr(e, k, getattr(cfg, k))
        QMessageBox.information(self, "Thresholds saved",
                                "Saved." + ("\n" + "\n".join(warnings) if warnings else ""))

    def _save_prefs(self) -> None:
        pr = HudPreferences(start_vision_on_launch=self.p_vision.isChecked(),
                            open_simulator_on_launch=self.p_sim.isChecked(),
                            start_listening_on_launch=self.p_listen.isChecked(),
                            execution_on_launch=self.p_exec.isChecked(), capture_fps=self.p_capfps.value(),
                            preview_fps=self.p_prevfps.value(), show_overlay=self.overlay_box.isChecked(),
                            show_performance=self.p_perf.isChecked(), history_limit=self.c.prefs.history_limit)
        self.c.save_prefs(pr)
        self.perf_panel.setVisible(pr.show_performance)
        self.timer.setInterval(int(1000 / max(1.0, pr.preview_fps)))

    # ============================================================ refresh
    def refresh(self) -> None:
        try:
            while True:
                kind, payload = self.c.events.get_nowait()
                if kind == "error":
                    self.voice_msg.setText(str(payload))
        except Exception:
            pass
        sim_err = self.c.simulator_exit_error()
        if sim_err:
            self.voice_msg.setText(sim_err)
        st = self.c.snapshot()
        self._refresh_header(st)
        self._refresh_preview(st)
        self._refresh_cards(st)
        self._refresh_elixir(st)
        self._refresh_arena(st)
        self._refresh_voice()
        self._refresh_execution()
        self._refresh_history()
        self._refresh_perf(st)

    def _refresh_header(self, st) -> None:
        self.app_badge.set("running" if self.c.started else "stopped")
        conn = st.connection if self.c.vision_running else "vision off"
        ts = self.c.target_status()
        original = ts["target"] == "original"
        self.sim_badge_title.setText("Clash Royale" if original else "Simulator")
        self.preview_panel.title.setText("LIVE ORIGINAL GAME" if original else "LIVE SIMULATOR")
        win = ts.get("window") or {}
        if original and win.get("status") not in (None, "ok") and conn != "connected":
            conn = {"not_running": "not running", "minimised": "minimised", "ambiguous": "2+ windows",
                    "too_small": "too small", "searching": "searching"}.get(win["status"], win["status"])
            self.sim_badge.set(conn, "bad" if win["status"] != "searching" else "warn")
        else:
            self.sim_badge.set(conn.replace("_", " "), conn if self.c.vision_running else "off")
        self.sim_badge.setToolTip(win.get("message", "") if original else "")
        self.exec_toggle.setEnabled(ts["execution_allowed"])
        self.exec_toggle.setToolTip(ts["execution_note"] or EXEC_TOOLTIP)
        self.open_sim_btn.setVisible(not original)
        vs = self.c.voice_status
        self.mic_badge.set({"off": "mic off", "loading": "loading", "listening": "listening",
                            "error": "mic error"}[vs], vs)
        on = self.c.mode == "execute"
        self.exec_toggle.setChecked(on)
        self.exec_toggle.setText("Execution: on" if on else "Execution: off")
        self.vision_btn.setEnabled(not self.c.vision_running)
        self.vision_btn.setText("Vision running" if self.c.vision_running else "Start vision")
        self.open_sim_btn.setEnabled(not self.c.simulator_launched)

    def _refresh_preview(self, st) -> None:
        fr = self.c.latest_frame()
        if fr is None:
            self.preview.set_frame(None, None)
            if self.c.target.key == "original":
                win = self.c.target_status().get("window") or {}
                self.preview.message = win.get("message") or "Looking for the Clash Royale window."
            else:
                self.preview.message = "Waiting for the first captured frame. Open the training simulator to start."
            self.preview.update()
            self.preview_info.setText("no frames captured yet")
            return
        if fr.index != self._last_frame_index:
            self._last_frame_index = fr.index
            self.preview.set_frame(fr.image, st, fr.index)
        w, h = fr.size
        age = st.age_s()
        self.preview_info.setText(f"{st.capture_source} {w}x{h} at {st.capture_origin} · frame {st.frame_index} · "
                                  f"{age * 1000:.0f} ms old · screen: {st.screen_status}")

    def _refresh_cards(self, st) -> None:
        fr = self.c.latest_frame()
        img = fr.image if fr is not None and fr.index == st.frame_index else None
        for i, tile in enumerate(self.card_tiles):
            s = st.hand[i] if i < len(st.hand) else None
            crop = None
            if s is not None and s.rect and img is not None:
                r = s.rect
                crop = img[r["y"]:r["y"] + r["h"], r["x"]:r["x"] + r["w"]]
            tile.show_slot(s, crop, self.c.card_cost(s.card) if s else None, st.elixir)
        if len(st.hand) == 4:
            unknown = sum(1 for s in st.hand if s.card is None)
            self.hand_badge.set("4 recognised" if not unknown else f"{unknown} unknown", "ok" if not unknown else "warn")
        else:
            self.hand_badge.set("not found", "bad" if self.c.vision_running else "off")
        n = st.next_card.card if st.next_card else None
        last = (st.rotation or {}).get("last_played")
        self.next_label.setText(f"Next card: {n or 'N/A'}   ·   last played: {last or 'none seen'}")

    def _refresh_elixir(self, st) -> None:
        if st.elixir is None:
            self.elixir_value.setText(NA)
            self.elixir_bar.setValue(0)
            self.elixir_conf.setText("confidence N/A")
            self.elixir_detail.setText("elixir bar not found" if self.c.vision_running else "")
            self.elixir_badge.set("not detected", "bad" if self.c.vision_running else "off")
            self.elixir_afford.setText("")
            return
        self.elixir_value.setText(f"{st.elixir:.1f}")
        self.elixir_bar.setValue(int(st.elixir * 10))
        self.elixir_conf.setText(f"confidence {st.elixir_confidence:.2f}")
        d = st.elixir_detail or {}
        agree = d.get("agree")
        self.elixir_detail.setText(f"bar {d.get('bar_value', NA)} · digit {d.get('digit_value', NA)} · "
                                   f"{'readings agree' if agree else 'readings disagree'}")
        self.elixir_badge.set("detected" if agree else "uncertain", "ok" if agree else "warn")
        costs = [(s.card, self.c.card_cost(s.card)) for s in st.hand if s.card]
        ok = [c for c, k in costs if k is not None and st.elixir + 1e-6 >= k]
        self.elixir_afford.setText(f"Affordable now: {', '.join(ok) if ok else 'none'}")

    def _refresh_arena(self, st) -> None:
        if not st.arena:
            self.arena_badge.set("not detected", "bad" if self.c.vision_running else "off")
            for w in (self.a_arena, self.a_towers, self.a_bridges, self.a_mapping):
                w.setText(NA)
            self.a_capture.setText(st.capture_source or NA)
            self.a_positions.setText("")
            return
        a = st.arena
        self.arena_badge.set("detected", "ok")
        self.a_arena.setText(f"{a['w']}x{a['h']} at ({a['x']}, {a['y']})")
        self.a_towers.setText(f"{len(st.towers)}/6 " + ("found" if len(st.towers) == 6 else "missing some"))
        self.a_bridges.setText(f"{len(st.bridges)}/2")
        self.a_mapping.setText(f"{st.position_source}, confidence {st.mapping_confidence:.2f}")
        res = st.screen_resolution
        self.a_capture.setText(f"{st.capture_source} {res[0]}x{res[1]}" if res else st.capture_source)
        self.a_positions.setText(f"{len(st.positions)} positions: " + ", ".join(sorted(st.positions)))

    def _refresh_voice(self) -> None:
        vs = self.c.voice_status
        self.voice_badge.set(vs, vs)
        self.listen_btn.setEnabled(vs in ("off", "error"))
        self.stop_listen_btn.setEnabled(vs in ("listening", "loading"))
        if vs == "error":
            self.voice_msg.setText(f"Microphone or speech model unavailable: {self.c.voice_error}")
        elif vs == "loading":
            self.voice_msg.setText("Loading the speech model and opening the microphone…")
        elif vs == "listening":
            self.voice_msg.setText("Listening. Speak a command; say “stop” to halt.")
        p = self.c.history.latest()
        tr = self.c.last_transcript
        if p is None:
            return
        self.transcript.setText(f"“{p.text}”" + ("" if p.source == "voice" else "  (typed)"))
        cmds = [c for c in p.commands]
        self.v_parsed.setText(", ".join(f"{c.action} {c.card or ''} {('→ ' + c.position) if c.position else ''}".strip()
                                        for c in cmds) or "nothing understood")
        self.v_card.setText(", ".join(c.card for c in cmds if c.card) or "—")
        self.v_pos.setText(", ".join(c.position for c in cmds if c.position) or "—")
        parts = []
        if p.source == "voice" and p.transcript_confidence is not None:
            parts.append(f"speech {p.transcript_confidence:.2f}")
        cc = [c.confidence for c in cmds if c.confidence is not None]
        if cc:
            parts.append(f"command {min(cc):.2f}")
        self.v_conf.setText(" · ".join(parts) or NA)

    def _refresh_execution(self) -> None:
        ex = self.c.executor_state()
        mode = ex["mode"]
        self.exec_badge.set("executing in simulator" if mode == "execute" else "recommendations only",
                            "execute" if mode == "execute" else "recommend")
        if mode == "execute":
            self.exec_state.setText(f"{'PAUSED · ' if ex['paused'] else ''}{ex['pending']} pending"
                                    f"{' · working' if ex['busy'] else ''}")
        else:
            self.exec_state.setText(self.c.target.execution_note or
                                    "Execution is off: commands are only checked against the screen.")
        for b in (self.stop_btn, self.pause_btn, self.resume_btn, self.cancel_btn):
            b.setEnabled(mode == "execute")
        p = self.c.history.latest()
        if p is None:
            return
        self.exec_phrase.setText(f"“{p.text}”")
        cmds = [c for c in p.commands if c.status != CONTROL] or p.commands
        focus = next((c for c in cmds if c.status in (EXECUTING, PENDING)), cmds[-1] if cmds else None)
        done_steps = {s for s, _ in focus.steps} if focus else set()
        final = focus.status if focus else None
        for (key, name), lb in zip(STEPS, self.step_labels):
            if key == "done":
                kind = final if final in (COMPLETED, FAILED, REJECTED, CANCELLED, VALID) else None
                txt = {COMPLETED: "Completed", FAILED: "Failed", REJECTED: "Rejected", CANCELLED: "Cancelled",
                       VALID: "Valid (not executed)"}.get(final, "Result")
            else:
                kind = "ok" if key in done_steps else (
                    "executing" if key == "execution_started" and final == EXECUTING else None)
                txt = name
            c = theme.color_for(kind) if kind else theme.FAINT
            lb.setText(txt)
            lb.setStyleSheet(f"QLabel {{ color: {c}; border-top: 3px solid {c}; padding-top: 4px; font-size: 11px; }}")
        while self.exec_rows.count():
            w = self.exec_rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        for c in p.commands:
            row = QFrame()
            hl = QHBoxLayout(row)
            hl.setContentsMargins(0, 0, 0, 0)
            what = f"{c.action} {c.card or ''}" + (f" → {c.position}" if c.position else "")
            hl.addWidget(label(what.strip(), "muted"), 1)
            hl.addWidget(Badge(c.status, c.status))
            row.setToolTip(c.detail or "")
            self.exec_rows.addWidget(row)
            if c.detail and c.status in (REJECTED, FAILED, CANCELLED):
                self.exec_rows.addWidget(label(c.detail, "faint", wrap=True))

    def _refresh_history(self) -> None:
        from PySide6.QtGui import QColor, QFont

        v = self.c.history.version
        if v == self._history_version:
            return
        self._history_version = v
        phrases = list(reversed(self.c.history.snapshot()))
        self.table.clearSpans()
        self.table.setRowCount(sum(1 + len(p.commands) for p in phrases))
        row = 0
        for p in phrases:
            t = _dt.datetime.fromtimestamp(p.timestamp).strftime("%H:%M:%S")
            self.table.setItem(row, 0, QTableWidgetItem(t))
            said = QTableWidgetItem(f"“{p.text}”  ·  {'voice' if p.source == 'voice' else 'typed'}")
            said.setToolTip(p.text)
            f = QFont(said.font())
            f.setBold(True)
            said.setFont(f)
            self.table.setItem(row, 1, said)
            self.table.setSpan(row, 1, 1, 4)
            row += 1
            for c in p.commands:
                action = f"{c.action} {c.card}" if c.card else c.action
                vals = ["", action, c.position or "—", (c.validation or "—").replace("_", " "), c.status]
                for j, v_ in enumerate(vals):
                    it = QTableWidgetItem(str(v_))
                    if j == 4:
                        it.setForeground(QColor(theme.color_for(c.status)))
                        it.setToolTip(c.detail or "")
                    self.table.setItem(row, j, it)
                row += 1

    def _refresh_perf(self, st) -> None:
        if not self.perf_panel.isVisible():
            return
        perf = self.c.performance()
        for k, w in self.m.items():
            w.set(perf.get(k), "{:.2f}" if "confidence" in k else "{:.1f}")

    # ============================================================ close
    def closeEvent(self, ev) -> None:  # noqa: N802
        self.timer.stop()
        self.shutdown_report = self.c.shutdown()
        ev.accept()
