"""Colours and the Qt stylesheet: charcoal / graphite with restrained royal-blue accents."""

from __future__ import annotations

import sys

BG = "#15171c"
PANEL = "#1d2027"
PANEL_2 = "#23262f"
BORDER = "#2b2f3a"
TEXT = "#e6e8ee"
MUTED = "#9299a6"
FAINT = "#6b7280"
ACCENT = "#3b6fd8"
ACCENT_HOVER = "#4a7ee6"
ACCENT_SOFT = "#22304d"
OK = "#4caf7d"
WARN = "#d9a441"
BAD = "#d65b57"
INFO = "#5b8def"

STATUS_COLORS = {
    "ok": OK, "connected": OK, "listening": OK, "completed": OK, "valid": OK, "running": OK,
    "execute": ACCENT,
    "warn": WARN, "pending": WARN, "loading": WARN, "stale": WARN, "paused": WARN,
    "executing": INFO,
    "bad": BAD, "rejected": BAD, "failed": BAD, "error": BAD, "disconnected": BAD, "no_window": BAD,
    "cancelled": FAINT, "off": FAINT, "idle": FAINT, "control": FAINT,
    "recommend": MUTED, "no_gameplay": WARN, "starting": WARN, "stopped": FAINT,
}

FONT_FAMILY = "Segoe UI" if sys.platform.startswith("win") else "Inter, Noto Sans, DejaVu Sans"
MONO = "Cascadia Mono, Consolas" if sys.platform.startswith("win") else "JetBrains Mono, DejaVu Sans Mono"


def color_for(kind: str) -> str:
    """Colour for a status word; unknown words get the muted colour."""
    return STATUS_COLORS.get(kind, MUTED)


STYLESHEET = f"""
* {{ font-family: {FONT_FAMILY}; color: {TEXT}; }}
QMainWindow, QWidget#root {{ background: {BG}; }}
QWidget {{ font-size: 13px; }}
QFrame#header {{ background: {PANEL}; border-bottom: 1px solid {BORDER}; }}
QLabel#brand {{ font-size: 18px; font-weight: 600; letter-spacing: 0.3px; }}
QLabel#brandSub {{ color: {MUTED}; font-size: 12px; }}
QFrame#panel {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 10px; }}
QLabel#panelTitle {{ font-size: 12px; font-weight: 600; color: {MUTED}; letter-spacing: 0.8px; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#faint {{ color: {FAINT}; font-size: 12px; }}
QLabel#big {{ font-size: 30px; font-weight: 600; }}
QLabel#value {{ font-size: 15px; font-weight: 600; }}
QLabel#transcript {{ font-size: 16px; padding: 8px 10px; background: {PANEL_2}; border: 1px solid {BORDER};
                     border-radius: 8px; }}
QLabel#mono {{ font-family: {MONO}; font-size: 12px; color: {MUTED}; }}
QFrame#tile {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#cardTile {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 8px; }}
QFrame#cardTile[state="unknown"] {{ border: 1px dashed {WARN}; }}
QFrame#cardTile[state="dimmed"] {{ background: #1b1d23; }}
QPushButton {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 7px; padding: 7px 14px; }}
QPushButton:hover {{ border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {ACCENT_SOFT}; }}
QPushButton:disabled {{ color: {FAINT}; border-color: {BORDER}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#primary:disabled {{ background: {PANEL_2}; border-color: {BORDER}; }}
QPushButton#danger {{ background: #3a2224; border-color: #5a2f31; color: #f1c9c7; font-weight: 600; }}
QPushButton#danger:hover {{ border-color: {BAD}; }}
QPushButton#nav {{ background: transparent; border: none; color: {MUTED}; padding: 6px 12px; font-weight: 600; }}
QPushButton#nav:checked {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; border-radius: 0; }}
QPushButton#toggle {{ padding: 6px 12px; }}
QPushButton#toggle:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; color: #cfe0ff; }}
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox {{ background: {PANEL_2}; border: 1px solid {BORDER};
    border-radius: 7px; padding: 6px 8px; selection-background-color: {ACCENT}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: {PANEL_2}; border: 1px solid {BORDER}; selection-background-color: {ACCENT_SOFT}; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {BORDER}; border-radius: 4px; background: {PANEL_2}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QProgressBar {{ background: {PANEL_2}; border: 1px solid {BORDER}; border-radius: 5px; height: 10px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QProgressBar#elixir::chunk {{ background: #8e5fd6; }}
QTableWidget {{ background: {PANEL}; border: none; gridline-color: {BORDER}; alternate-background-color: #1a1d23; }}
QTableWidget::item {{ padding: 3px; }}
QTableWidget#history {{ font-size: 12px; }}
QTableWidget::item:selected {{ background: {ACCENT_SOFT}; }}
QHeaderView::section {{ background: {PANEL}; color: {MUTED}; border: none; border-bottom: 1px solid {BORDER};
    padding: 6px; font-weight: 600; font-size: 12px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar::handle:vertical {{ background: {BORDER}; border-radius: 5px; min-height: 30px; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QToolTip {{ background: {PANEL_2}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QGroupBox {{ border: 1px solid {BORDER}; border-radius: 10px; margin-top: 14px; padding: 14px 12px 10px; background: {PANEL}; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 12px; padding: 0 4px; color: {MUTED}; font-weight: 600; }}
"""
