"""Launch the Agent Bus desktop HUD with ``python -m hud_prototype.main``."""

from __future__ import annotations

import argparse
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path


def _pid_file_path() -> Path:
    return Path(__file__).resolve().parent.parent / "hud.pid"


def _crash_log_path() -> Path:
    return Path(__file__).resolve().parent.parent / "hud_crash.log"


def _install_crash_logger() -> None:
    prev_hook = sys.excepthook

    def _hook(exc_type, exc_value, exc_tb) -> None:
        try:
            stamp = datetime.now().astimezone().isoformat(timespec="seconds")
            body = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
            with _crash_log_path().open("a", encoding="utf-8") as fh:
                fh.write(f"=== {stamp} (PID {os.getpid()}) ===\n{body}\n")
        except OSError:
            pass
        prev_hook(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def _write_own_pid_file() -> None:
    try:
        _pid_file_path().write_text(str(os.getpid()), encoding="ascii")
    except OSError:
        pass


def _cleanup_own_pid_file() -> None:
    pid_file = _pid_file_path()
    try:
        if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
            pid_file.unlink()
    except OSError:
        pass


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

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)

    from .bus_watcher import BusWatcher
    from .hud_window import HudWindow

    app = QApplication.instance() or QApplication(["Agent Bus HUD"])
    window = HudWindow(BusWatcher(args.db))
    window.closed.connect(app.quit)
    window.show()
    if args.self_test:
        from PyQt5.QtTest import QTest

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
    _install_crash_logger()
    _write_own_pid_file()
    try:
        return app.exec_()
    finally:
        _cleanup_own_pid_file()


if __name__ == "__main__":
    raise SystemExit(main())
