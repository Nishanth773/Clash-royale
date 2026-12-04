"""Live simulator preview: the captured frame with what vision detected drawn on top.

The image is the frame the vision pipeline analysed (HudPipeline.last_frame). Every shape
comes from the GameState that frame produced. Nothing is drawn that vision didn't report.
"""

from __future__ import annotations

from typing import Optional

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..game.game_state import GameState
from . import theme


def bgr_to_qimage(img: np.ndarray) -> QImage:
    rgb = np.ascontiguousarray(img[:, :, ::-1])
    h, w = rgb.shape[:2]
    q = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888)
    return q.copy()  # own the pixels (the numpy buffer can go away)


def focus_rect(state: GameState, w: int, h: int) -> tuple[int, int, int, int]:
    """Region to show: the whole frame for a window capture; for a full-monitor capture,
    the area around what vision found (arena + cards), so the simulator isn't tiny."""
    if state.capture_source == "window" or not state.arena:
        return 0, 0, w, h
    rects = [state.arena] + [s.rect for s in state.hand if s.rect]
    if state.next_card and state.next_card.rect:
        rects.append(state.next_card.rect)
    x0 = min(r["x"] for r in rects)
    y0 = min(r["y"] for r in rects)
    x1 = max(r["x"] + r["w"] for r in rects)
    y1 = max(r["y"] + r["h"] for r in rects)
    pad_x, pad_y = int((x1 - x0) * 0.06) + 4, int((y1 - y0) * 0.06) + 4
    x0, y0 = max(0, x0 - pad_x), max(0, y0 - pad_y)
    x1, y1 = min(w, x1 + pad_x), min(h, y1 + pad_y)
    return x0, y0, x1 - x0, y1 - y0


class PreviewWidget(QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setMinimumSize(320, 420)
        self._img: Optional[QImage] = None
        self._state: Optional[GameState] = None
        self._crop = (0, 0, 1, 1)
        self.show_overlay = True
        self.message = "Waiting for the first captured frame. Open the training simulator to start."
        self.frame_index = None

    def set_frame(self, image: Optional[np.ndarray], state: Optional[GameState], frame_index=None) -> None:
        if image is None or state is None:
            self._img, self._state = None, state
        else:
            h, w = image.shape[:2]
            self._crop = focus_rect(state, w, h)
            x, y, cw, ch = self._crop
            self._img = bgr_to_qimage(image[y:y + ch, x:x + cw])
            self._state = state
        self.frame_index = frame_index
        self.update()

    def paintEvent(self, _ev) -> None:  # noqa: N802 (Qt API)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#101216"))
        if self._img is None:
            p.setPen(QColor(theme.MUTED))
            p.drawText(self.rect().adjusted(24, 24, -24, -24), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       self.message)
            p.end()
            return
        iw, ih = self._img.width(), self._img.height()
        s = min(self.width() / iw, self.height() / ih)
        dw, dh = iw * s, ih * s
        ox, oy = (self.width() - dw) / 2, (self.height() - dh) / 2
        p.drawImage(QRectF(ox, oy, dw, dh), self._img)
        if self.show_overlay and self._state is not None:
            self._overlay(p, s, ox, oy)
        p.end()

    def _overlay(self, p: QPainter, s: float, ox: float, oy: float) -> None:
        st = self._state
        cx, cy = self._crop[0], self._crop[1]

        def R(r):
            return QRectF(ox + (r["x"] - cx) * s, oy + (r["y"] - cy) * s, r["w"] * s, r["h"] * s)

        def pen(color, width=1.6, style=Qt.PenStyle.SolidLine):
            q = QPen(QColor(color))
            q.setWidthF(width)
            q.setStyle(style)
            return q

        small = QFont()
        small.setPointSizeF(max(7.0, 8.0 * min(1.0, s * 1.6)))
        p.setFont(small)
        p.setBrush(Qt.BrushStyle.NoBrush)
        if st.arena:
            p.setPen(pen(theme.ACCENT, 2.0))
            p.drawRect(R(st.arena))
        if st.river:
            p.setPen(pen("#62b6d9", 1.2, Qt.PenStyle.DashLine))
            p.drawRect(R(st.river))
        for i, b in enumerate(st.bridges):
            p.setPen(pen(theme.WARN, 1.8))
            r = R(b)
            p.drawRect(r)
            p.drawText(r.topLeft() + QPointF(2, -3), f"bridge {'LR'[i] if i < 2 else i}")
        for name, t in st.towers.items():
            enemy = name.startswith("enemy")
            p.setPen(pen("#e07a76" if enemy else "#7fa6f0", 1.8))
            r = R(t)
            p.drawRect(r)
        for slot in st.hand:
            if slot.rect:
                p.setPen(pen(theme.OK if slot.card else theme.WARN, 1.6))
                p.drawRect(R(slot.rect))
        p.setPen(pen("#d7dcff", 1.4))
        for name, pos in st.positions.items():
            x, y = ox + (pos["x"] - cx) * s, oy + (pos["y"] - cy) * s
            p.drawLine(QPointF(x - 4, y), QPointF(x + 4, y))
            p.drawLine(QPointF(x, y - 4), QPointF(x, y + 4))
