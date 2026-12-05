"""Desktop app entry point:  python -m royalevoice hud   (or the ``royalevoice-hud`` command)."""

from __future__ import annotations

import argparse
import sys


def side_by_side(avail) -> tuple:
    """Screen layout: the simulator on the right (9:16, as tall as fits), the app filling the
    rest on the left, so the simulator is never covered. ``avail`` = the screen's free area
    (QRect without the taskbar). Returns ((x, y, w, h) for the simulator, (x, y, w, h) for the app)."""
    if avail is None:
        return None, None
    title = 32  # window title bar
    sh = min(960, avail.height() - title - 32)  # room for the frame: stay clear of the taskbar
    sw = int(round(sh * 540 / 960))
    sx = avail.x() + avail.width() - sw - 8
    sy = avail.y() + title
    aw = max(600, sx - avail.x() - 16)
    return (sx, sy, sw, sh), (avail.x() + 4, avail.y() + title, aw, avail.height() - title - 8)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="royalevoice hud", description="RoyaleVoice AI desktop app")
    ap.add_argument("--execute", action="store_true", help="start with execution in the simulator switched on")
    ap.add_argument("--open-simulator", action="store_true", help="also open the training simulator")
    ap.add_argument("--target", choices=("simulator", "original"),
                    help="game to watch: the training simulator (default) or the original Clash Royale "
                         "(read-only: recommendations, no input)")
    ap.add_argument("--screenshot", help="(testing) save a screenshot of the window after --seconds and quit")
    ap.add_argument("--seconds", type=float, default=0, help="(testing) close the app after N seconds")
    a = ap.parse_args(argv)
    try:
        from PySide6.QtGui import QFont
        from PySide6.QtWidgets import QApplication
    except ImportError as e:
        print(f"PySide6 is needed for the desktop app: pip install PySide6 ({e})", file=sys.stderr)
        return 2
    from . import theme
    from .controller import AppController
    from .window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("RoyaleVoice AI")
    app.setStyleSheet(theme.STYLESHEET)
    f = QFont()
    f.setPointSizeF(10)
    app.setFont(f)
    c = AppController()
    if a.execute:
        c.prefs.execution_on_launch = True
    if a.target:
        c.prefs.game_target = a.target
        c.target = __import__("royalevoice.targets", fromlist=["get_target"]).get_target(a.target)
    if a.open_simulator:
        c.prefs.open_simulator_on_launch = True
    sim_geo, app_geo = side_by_side(app.primaryScreen().availableGeometry() if app.primaryScreen() else None)
    c.simulator_placement = sim_geo
    c.start()
    w = MainWindow(c)
    if app_geo:
        w.setGeometry(*app_geo)
    w.show()
    if a.seconds:
        from PySide6.QtCore import QTimer

        def finish():
            if a.screenshot:
                w.grab().save(a.screenshot)
            w.close()

        QTimer.singleShot(int(a.seconds * 1000), finish)
    code = app.exec()
    if c.started:  # window closed some other way
        c.shutdown()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
