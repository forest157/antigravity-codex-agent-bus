"""Launch the Agent Bus desktop HUD with ``python -m hud_prototype.main``."""

from __future__ import annotations

import argparse
import os


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Agent Bus desktop message HUD")
    parser.add_argument("--db", default="auto", help="auto or a path to one Agent Bus SQLite database")
    parser.add_argument("--demo", action="store_true", help="Play two sample flights on startup")
    parser.add_argument("--self-test", action="store_true", help="Render a few animation frames and exit")
    args = parser.parse_args(argv)
    if args.self_test:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

    from PyQt5.QtCore import Qt, QTimer
    from PyQt5.QtWidgets import QApplication

    from .bus_watcher import BusWatcher
    from .hud_window import HudWindow

    app = QApplication.instance()
    if app is None:
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
        QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
        QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
        app = QApplication(["Agent Bus HUD"])
    window = HudWindow(BusWatcher(args.db))
    window.show()
    if args.self_test:
        from PyQt5.QtTest import QTest

        window.preview_working()
        window.simulate("antigravity")
        QTest.qWait(90)
        if window.track.progress <= 0 or window.grab().isNull():
            window.close()
            print("HUD self-test failed: animation did not render.")
            return 1
        window.close()
        print("HUD self-test passed: window rendered and animation advanced.")
        return 0
    if args.demo:
        def demo() -> None:
            window.preview_working()
            window.simulate("antigravity")
            window.simulate("codex")

        QTimer.singleShot(600, demo)
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
