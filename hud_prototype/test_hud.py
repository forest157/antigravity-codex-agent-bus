"""Unit and offscreen widget checks for the standalone HUD."""

import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PyQt5.QtCore import QPoint, QPointF, QRect, Qt, QTimeLine, QTimer
from PyQt5.QtGui import QImage, QPainter
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QApplication, QPushButton

from hud_prototype.brand_icons import draw_gemini, draw_gpt
from hud_prototype.bus_watcher import BusWatcher
from hud_prototype.hud_window import COLLAPSED_HEIGHT, EXPANDED_HEIGHT, HudWindow
from hud_prototype.paper_plane import FLIGHT_DURATION_MS, IDLE_LABEL, bezier_point, bezier_tangent_angle


SCHEMA = """
PRAGMA journal_mode = WAL;
CREATE TABLE messages (
    id INTEGER PRIMARY KEY, channel_key TEXT, display_path TEXT, sender TEXT,
    recipient TEXT, msg_type TEXT, subject TEXT, content TEXT, created_at TEXT, task_id TEXT
);
CREATE TABLE presence (
    channel_key TEXT, role TEXT, state TEXT, updated_at REAL, detail TEXT DEFAULT '',
    PRIMARY KEY(channel_key, role)
);
"""
INSERT = "INSERT INTO messages VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
PROJECT = r"D:\Projects\example"


def create_database(path: Path) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA)


def message_row(
    message_id: int, *, subject: str | None = None, second: int | None = None,
    sender: str = "antigravity", project: str = PROJECT,
) -> tuple:
    recipient = "codex" if sender == "antigravity" else "antigravity"
    second = message_id if second is None else second
    return (
        message_id, project, project, sender, recipient, "task", subject or f"Task {message_id}",
        "Body preview", f"2026-11-27T22:30:{second:02d}+08:00", None,
    )


def insert(path: Path, *rows: tuple) -> None:
    with closing(sqlite3.connect(path)) as db:
        db.executemany(INSERT, rows)
        db.commit()


def write_presence(path: Path, role: str, state: str, updated_at: float, detail: str = "") -> None:
    with closing(sqlite3.connect(path)) as db:
        db.execute("INSERT OR REPLACE INTO presence VALUES (?, ?, ?, ?, ?)", (PROJECT, role, state, updated_at, detail))
        db.commit()


class BusWatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.db = self.base / "agent bus #1.db"

    def test_loads_eight_history_entries_without_flying_and_reads_live_wal(self) -> None:
        create_database(self.db)
        insert(self.db, *(message_row(i) for i in range(1, 11)))
        watcher = BusWatcher(self.db)
        initial = watcher.poll()
        self.assertEqual([message.id for message in initial.history], list(range(10, 2, -1)))
        self.assertEqual(initial.new_messages, ())

        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute(INSERT, message_row(11, sender="codex"))
            writer.execute(INSERT, message_row(12))
            self.assertEqual(watcher.poll().new_messages, ())
            writer.commit()
            self.assertTrue(self.db.with_name(self.db.name + "-wal").exists())
            live = watcher.poll()
        self.assertEqual([message.id for message in live.new_messages], [11, 12])
        self.assertEqual(live.new_messages[0].recipient, "antigravity")
        self.assertEqual([message.id for message in live.history], list(range(12, 4, -1)))
        self.assertFalse(watcher.poll().new_messages)

    def test_auto_merges_databases_with_independent_cursors_and_latest_states(self) -> None:
        second = self.base / "another.db"
        for path in (self.db, second):
            create_database(path)
        insert(self.db, message_row(1, subject="Shared"))
        insert(second, message_row(1, subject="Separate"),
               message_row(6, subject="Shared", second=1, project=PROJECT.lower()))
        now = time.time()
        for path, rows in (
            (self.db, [(PROJECT, "codex", "idle", now - 2), (PROJECT, "antigravity", "waiting", now - 60)]),
            (second, [(PROJECT, "codex", "working", now)]),
        ):
            with closing(sqlite3.connect(path)) as db:
                db.executemany("INSERT INTO presence (channel_key, role, state, updated_at) VALUES (?, ?, ?, ?)", rows)
                db.commit()

        watcher = BusWatcher("auto", auto_paths=(self.db, second))
        initial = watcher.poll()
        self.assertCountEqual([message.subject for message in initial.history], ["Shared", "Separate"])
        self.assertEqual(initial.new_messages, ())
        self.assertEqual(initial.states, {"antigravity": "idle", "codex": "working"})

        insert(self.db, message_row(2, subject="New"))
        self.assertEqual([message.subject for message in watcher.poll().new_messages], ["New"])
        insert(second, message_row(7, subject="New", second=2), message_row(8, subject="Second source"))
        self.assertEqual([message.subject for message in watcher.poll().new_messages], ["Second source"])

    def test_missing_empty_and_invalid_databases_are_safe(self) -> None:
        missing = self.base / "missing.db"
        bad = self.base / "bad.db"
        bad.write_bytes(b"invalid SQLite contents")
        self.db.touch()
        watcher = BusWatcher("auto", auto_paths=(self.db, missing, bad))
        initial = watcher.poll()
        self.assertEqual(initial.history, ())
        self.assertEqual(initial.new_messages, ())
        self.assertFalse(missing.exists())
        self.assertEqual(initial.states, {"antigravity": "offline", "codex": "offline"})

        for path in (self.db, missing):
            create_database(path)
        insert(self.db, message_row(1))
        insert(missing, message_row(2))
        self.assertEqual([message.id for message in watcher.poll().new_messages], [1, 2])

    def test_reopens_replaced_database_without_replaying_history(self) -> None:
        create_database(self.db)
        insert(self.db, message_row(1))
        watcher = BusWatcher(self.db)
        replacement = self.base / "replacement.db"
        create_database(replacement)
        insert(replacement, message_row(1), message_row(2))
        replacement.replace(self.db)

        snapshot = watcher.poll()
        self.assertEqual([message.id for message in snapshot.history], [2, 1])
        self.assertFalse(snapshot.new_messages)
        insert(self.db, message_row(3))
        self.assertEqual([message.id for message in watcher.poll().new_messages], [3])

    def test_sent_feedback_expires_before_active_work_and_result_updates_immediately(self) -> None:
        create_database(self.db)
        now = 1800000000.0
        write_presence(self.db, "antigravity", "working", now, "已发送 #7 给 codex")
        write_presence(self.db, "codex", "working", now, "已通过 codex queue 推送到会话")
        watcher = BusWatcher(self.db)
        for age, expected in (
            (9.9, ("working", "working")),
            (10.1, ("idle", "working")),
            (1199, ("idle", "working")),
            (1201, ("idle", "idle")),
        ):
            with self.subTest(age=age), patch("hud_prototype.bus_watcher.time.time", return_value=now + age):
                self.assertEqual(watcher.poll().states, dict(zip(("antigravity", "codex"), expected)))

        write_presence(self.db, "codex", "idle", now + 20, "已发送 #8 给 antigravity")
        with patch("hud_prototype.bus_watcher.time.time", return_value=now + 20):
            self.assertEqual(watcher.poll().states["codex"], "idle")

        # Antigravity checking/receiving a Codex reply must decay promptly to idle (not stay working for 20 min).
        write_presence(self.db, "antigravity", "working", now + 30, "已接收 #10: 测试通过")
        with patch("hud_prototype.bus_watcher.time.time", return_value=now + 40):
            self.assertEqual(watcher.poll().states["antigravity"], "working")
        with patch("hud_prototype.bus_watcher.time.time", return_value=now + 46):
            self.assertEqual(watcher.poll().states["antigravity"], "idle")

    def test_waiting_ages_to_idle_then_offline_and_new_heartbeat_restores_it(self) -> None:
        create_database(self.db)
        now = 1800000000.0
        write_presence(self.db, "antigravity", "waiting", now, "正在待命监听新消息")
        write_presence(self.db, "codex", "idle", now)
        watcher = BusWatcher(self.db)

        for elapsed, expected in ((34, "waiting"), (36, "idle"), (3601, "offline")):
            with self.subTest(elapsed=elapsed), patch("hud_prototype.bus_watcher.time.time", return_value=now + elapsed):
                states = watcher.poll().states
                self.assertEqual(states["antigravity"], expected)
                self.assertEqual(states["codex"], "offline" if elapsed > 3600 else "idle")
        write_presence(self.db, "antigravity", "waiting", now + 3602, "正在待命监听新消息")
        with patch("hud_prototype.bus_watcher.time.time", return_value=now + 3602):
            self.assertEqual(watcher.poll().states["antigravity"], "waiting")

    def test_live_transcript_probes_detect_working_and_idle_without_mcp(self) -> None:
        create_database(self.db)
        base = self.db.parent
        brain = base / "brain"
        conv_log = brain / "conv-1" / ".system_generated" / "logs" / "transcript.jsonl"
        conv_log.parent.mkdir(parents=True)
        sessions = base / "codex_sessions" / "2026" / "11" / "27"
        sessions.mkdir(parents=True)
        rollout = sessions / "rollout-2026-11-27T23-00-00-01a21d4b-9043-7d42-8748-0b5fbfc8f5c1.jsonl"

        # Antigravity running a tool, Codex started a task
        conv_log.write_text(
            '{"step_index": 1, "type": "USER_INPUT", "status": "DONE", "content": "hi"}\n'
            '{"step_index": 2, "type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": [{"name": "edit_file"}]}\n',
            encoding="utf-8",
        )
        rollout.write_text(
            '{"type": "event_msg", "payload": {"type": "task_started"}}\n',
            encoding="utf-8",
        )

        watcher = BusWatcher(
            self.db,
            enable_live_probes=True,
            antigravity_brain_dir=brain,
            codex_sessions_dir=base / "codex_sessions",
        )
        states = watcher.poll().states
        self.assertEqual(states["antigravity"], "working")
        self.assertEqual(states["codex"], "working")

        # Both finish their turns -> immediately flip to idle!
        with conv_log.open("a", encoding="utf-8") as fh:
            fh.write('{"step_index": 3, "type": "PLANNER_RESPONSE", "status": "DONE", "content": "all done"}\n')
        with rollout.open("a", encoding="utf-8") as fh:
            fh.write('{"type": "event_msg", "payload": {"type": "task_complete"}}\n')

        states_done = watcher.poll().states
        self.assertEqual(states_done["antigravity"], "idle")
        self.assertEqual(states_done["codex"], "idle")

    def test_codex_pause_resume_with_stale_ntfs_mtime_and_large_lines(self) -> None:
        create_database(self.db)
        base = self.db.parent
        sessions = base / "codex_sessions" / "2026" / "11" / "28"
        sessions.mkdir(parents=True)
        now = time.time()
        iso_now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))

        # Spawn 8 newer idle guardian subagent rollouts to verify main session is never evicted.
        for idx in range(8):
            sub = sessions / f"rollout-2026-11-28T22-10-0{idx}-sub-{idx}.jsonl"
            sub.write_text(
                f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "task_complete"}}}}\n',
                encoding="utf-8",
            )

        main_rollout = sessions / "rollout-2026-11-28T22-00-00-main.jsonl"
        # Simulate Windows NTFS keeping st_mtime frozen 2 hours in the past while Codex appends.
        frozen_mtime = now - 7200
        main_rollout.write_text(
            f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "turn_aborted"}}}}\n',
            encoding="utf-8",
        )
        os.utime(main_rollout, (frozen_mtime, frozen_mtime))

        watcher = BusWatcher(
            self.db,
            enable_live_probes=True,
            antigravity_brain_dir=base / "empty_brain",
            codex_sessions_dir=base / "codex_sessions",
        )
        self.assertEqual(watcher.poll().states["codex"], "idle")

        # User resends instruction after manual pause (including an oversized >40KB line) with mtime still frozen!
        big_text = "x" * 45000
        with main_rollout.open("a", encoding="utf-8") as fh:
            fh.write(f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "thread_settings_applied"}}}}\n')
            fh.write(f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "task_started"}}}}\n')
            fh.write(f'{{"timestamp": "{iso_now}", "type": "turn_context", "payload": {{"cwd": "E:/proj"}}}}\n')
            fh.write(f'{{"timestamp": "{iso_now}", "type": "response_item", "payload": {{"type": "message", "role": "user", "text": "{big_text}"}}}}\n')
        os.utime(main_rollout, (frozen_mtime, frozen_mtime))
        self.assertEqual(watcher.poll().states["codex"], "working")

        # Mid-turn commentary + patch_apply_end + token_count keeps working state.
        with main_rollout.open("a", encoding="utf-8") as fh:
            fh.write(f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "patch_apply_end"}}}}\n')
            fh.write(f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "agent_message", "phase": "commentary"}}}}\n')
            fh.write(f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "token_count"}}}}\n')
        os.utime(main_rollout, (frozen_mtime, frozen_mtime))
        self.assertEqual(watcher.poll().states["codex"], "working")

        # Completing the turn immediately flips back to idle even while st_mtime stays frozen.
        with main_rollout.open("a", encoding="utf-8") as fh:
            fh.write(f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "task_complete"}}}}\n')
        os.utime(main_rollout, (frozen_mtime, frozen_mtime))
        self.assertEqual(watcher.poll().states["codex"], "idle")

    def test_waiting_state_preserved_during_wait_message_and_interactive_prompts(self) -> None:
        create_database(self.db)
        base = self.db.parent
        brain = base / "brain"
        conv_log = brain / "conv-wait" / ".system_generated" / "logs" / "transcript.jsonl"
        conv_log.parent.mkdir(parents=True)
        sessions = base / "codex_sessions" / "2026" / "11" / "28"
        sessions.mkdir(parents=True)
        rollout = sessions / "rollout-2026-11-28T22-25-00-wait.jsonl"
        now = time.time()
        iso_now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))

        # 1. Both agents calling MCP wait_message: transcript looks like active tool call,
        #    but DB presence has a live 'waiting' heartbeat -> must show 'waiting' (not clobbered to 'working').
        conv_log.write_text(
            '{"step_index": 1, "type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": [{"name": "call_mcp_tool"}]}\n',
            encoding="utf-8",
        )
        rollout.write_text(
            f'{{"timestamp": "{iso_now}", "type": "response_item", "payload": {{"type": "function_call", "name": "mcp__agent-bus__wait_message"}}}}\n',
            encoding="utf-8",
        )
        write_presence(self.db, "antigravity", "waiting", now, "正在待命监听新消息...")
        write_presence(self.db, "codex", "waiting", now, "正在待命监听新消息...")

        watcher = BusWatcher(
            self.db,
            enable_live_probes=True,
            antigravity_brain_dir=brain,
            codex_sessions_dir=base / "codex_sessions",
        )
        states = watcher.poll().states
        self.assertEqual(states["antigravity"], "waiting")
        self.assertEqual(states["codex"], "waiting")

        # 2. Without DB 'waiting', interactive ask_question (Antigravity) and approval/input request (Codex) show 'waiting'.
        write_presence(self.db, "antigravity", "idle", now)
        write_presence(self.db, "codex", "idle", now)
        conv_log.write_text(
            '{"step_index": 2, "type": "PLANNER_RESPONSE", "status": "DONE", "tool_calls": [{"name": "ask_question"}]}\n',
            encoding="utf-8",
        )
        rollout.write_text(
            f'{{"timestamp": "{iso_now}", "type": "event_msg", "payload": {{"type": "exec_approval_request"}}}}\n',
            encoding="utf-8",
        )
        states_prompt = watcher.poll().states
        self.assertEqual(states_prompt["antigravity"], "waiting")
        self.assertEqual(states_prompt["codex"], "waiting")


class BezierTests(unittest.TestCase):
    def test_endpoints_and_midpoint(self) -> None:
        curve = ((0, 0), (50, -50), (100, 0))
        self.assertEqual(bezier_point(*curve, 0), (0, 0))
        self.assertEqual(bezier_point(*curve, 0.5), (50, -25))
        self.assertEqual(bezier_point(*curve, 1), (100, 0))

    def test_tangent_in_both_directions(self) -> None:
        start, control, end = (0, 0), (50, -50), (100, 0)
        self.assertAlmostEqual(bezier_tangent_angle(start, control, end, 0), -45.0)
        self.assertAlmostEqual(bezier_tangent_angle(start, control, end, 0.5), 0.0)
        self.assertAlmostEqual(bezier_tangent_angle(start, control, end, 1), 45.0)
        self.assertAlmostEqual(bezier_tangent_angle(end, control, start, 0.5), 180.0)
        self.assertAlmostEqual(bezier_tangent_angle(end, control, start, 1), 135.0)


class BrandIconTests(unittest.TestCase):
    def test_icons_render_at_fractional_scales_with_open_blossom_center(self) -> None:
        for scale in (1.25, 1.5):
            for draw, filled_center in ((draw_gemini, True), (draw_gpt, False)):
                with self.subTest(scale=scale, icon=draw.__name__):
                    size = int(48 * scale)
                    image = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
                    image.setDevicePixelRatio(scale)
                    image.fill(Qt.transparent)
                    painter = QPainter(image)
                    try:
                        painter.setRenderHint(QPainter.Antialiasing)
                        draw(painter, QPointF(24, 24), 34)
                    finally:
                        painter.end()

                    center = size // 2
                    self.assertEqual(image.pixelColor(center, center).alpha() > 0, filled_center)
                    self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
                    self.assertGreater(sum(
                        image.pixelColor(x, y).alpha() > 200
                        for x in range(size) for y in range(size)
                    ), 100)


class HudWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "hud.db"
        create_database(self.db)
        insert(self.db, message_row(1, subject="Before startup"))
        self.window = HudWindow(BusWatcher(self.db))
        self.addCleanup(self.window.deleteLater)
        self.addCleanup(self.window.close)
        self.window.show()
        self.app.processEvents()

    def test_window_initialization_and_capsule_clicks(self) -> None:
        window = self.window
        self.assertTrue(window.windowFlags() & Qt.FramelessWindowHint)
        self.assertTrue(window.windowFlags() & Qt.WindowStaysOnTopHint)
        self.assertTrue(window.testAttribute(Qt.WA_TranslucentBackground))
        self.assertEqual((window.width(), window.height()), (376, 92))
        self.assertEqual(window._capsule_bounds(), QRect(10, 34, 356, 48))
        self.assertIsNone(window.track.active_message)

        QTest.mouseClick(window, Qt.LeftButton, pos=window._capsule_bounds().center())
        self.assertTrue(window.drawer.isVisible())
        self.assertEqual(window.height(), EXPANDED_HEIGHT)
        self.assertFalse(window.grab().isNull())
        QTest.mouseClick(window, Qt.LeftButton, pos=window._capsule_bounds().center())
        self.assertTrue(window.drawer.isHidden())
        self.assertEqual(window.height(), COLLAPSED_HEIGHT)

    def test_hover_close_button_hidden_by_default_and_closes_on_click(self) -> None:
        window = self.window
        btn = window.close_button
        # Hidden & click-transparent by default
        self.assertEqual(btn.opacity, 0.0)
        self.assertTrue(btn.testAttribute(Qt.WA_TransparentForMouseEvents))

        # Reveal on hover
        btn.set_revealed(True, instant=True)
        self.assertEqual(btn.opacity, 1.0)
        self.assertFalse(btn.testAttribute(Qt.WA_TransparentForMouseEvents))
        self.assertFalse(window.grab().isNull())

        # Clicking close button closes HUD, emits closed signal, and stops timers
        closed_events: list[bool] = []
        window.closed.connect(lambda: closed_events.append(True))
        QTest.mouseClick(btn, Qt.LeftButton, pos=btn.rect().center())
        self.assertFalse(window.isVisible())
        self.assertFalse(window.drawer.isVisible())
        self.assertEqual(closed_events, [True])
        self.assertFalse(window._poll_timer.isActive())
        self.assertFalse(window._breath_timer.isActive())

    def test_qt_tool_window_close_exits_app_exec_loop(self) -> None:
        window = self.window
        window.closed.connect(self.app.quit)
        QTimer.singleShot(30, window.close)
        # Failsafe timer in case quit is not triggered
        failsafe = QTimer()
        failsafe.setSingleShot(True)
        timed_out: list[bool] = []
        failsafe.timeout.connect(lambda: (timed_out.append(True), self.app.quit()))
        failsafe.start(2000)
        try:
            self.app.exec_()
        finally:
            failsafe.stop()
        self.assertEqual(timed_out, [])
        self.assertFalse(window.isVisible())

    def test_badges_keep_tooltips_and_pass_clicks_through_to_the_capsule(self) -> None:
        gemini = self.window.badges["antigravity"]
        gpt = self.window.badges["codex"]
        gemini.set_state("waiting")
        self.assertEqual(gemini.toolTip(), "Gemini (Antigravity) · 待命")
        self.assertEqual(gpt.toolTip(), "GPT (Codex) · 离线")
        QTest.mouseClick(gemini, Qt.LeftButton, pos=gemini.rect().center())
        self.assertTrue(self.window.drawer.isVisible())
        close = self.window.drawer.findChild(QPushButton, "drawerClose")
        QTest.mouseClick(close, Qt.LeftButton)
        self.assertTrue(self.window.drawer.isHidden())

    def test_drag_moves_without_expanding(self) -> None:
        window = self.window
        origin = window.pos()
        at = window._capsule_bounds().center()
        delta = QPoint(21, 12)
        QTest.mousePress(window, Qt.LeftButton, pos=at)
        QTest.mouseRelease(window, Qt.LeftButton, pos=at + delta)
        self.assertEqual(window.pos(), origin + delta)
        self.assertTrue(window.drawer.isHidden())

    def test_status_tags_render_all_states_above_the_matching_badges(self) -> None:
        for role, tag in self.window.status_tags.items():
            badge = self.window.badges[role]
            self.assertEqual(tag.mapTo(self.window, tag.rect().center()).x(),
                             badge.mapTo(self.window, badge.rect().center()).x())
        tag = self.window.status_tags["antigravity"]
        for state, label in (("working", "工作中"), ("waiting", "待命"), ("idle", "空闲"), ("offline", "离线")):
            with self.subTest(state=state):
                write_presence(self.db, "antigravity", state, time.time())
                self.window.poll_bus()
                self.assertEqual(tag.state, state)
                self.assertEqual(tag.accessibleName(), f"Gemini (Antigravity) · {label}")
                frame = tag.grab().toImage()
                self.assertFalse(frame.isNull())
                self.assertGreater(frame.pixelColor(frame.width() // 2, frame.height() // 2).alpha(), 0)

    def test_status_area_click_and_drag(self) -> None:
        window = self.window
        tag = window.status_tags["codex"]
        center = tag.rect().center()
        QTest.mouseClick(tag, Qt.LeftButton, pos=center)
        self.assertTrue(window.drawer.isVisible())
        QTest.mouseClick(tag, Qt.LeftButton, pos=center)
        self.assertTrue(window.drawer.isHidden())

        origin = window.pos()
        delta = QPoint(18, 8)
        QTest.mousePress(tag, Qt.LeftButton, pos=center)
        QTest.mouseRelease(tag, Qt.LeftButton, pos=center + delta)
        self.assertEqual(window.pos(), origin + delta)
        self.assertTrue(window.drawer.isHidden())

    def test_working_preview_animates_both_layers_then_restores_live_states(self) -> None:
        window = self.window
        window.preview_working()
        tag = window.status_tags["codex"]
        badge = window.badges["codex"]
        self.assertEqual(tag.state, "working")
        self.assertEqual(window._breath_timer.interval(), 16)
        self.assertTrue(window._breath_timer.isActive())
        QTest.qWait(140)
        self.assertGreater(tag._breath, 0)
        self.assertEqual(badge._breath, tag._breath)

        write_presence(self.db, "codex", "waiting", time.time())
        window.poll_bus()
        self.assertEqual(tag.state, "working")
        window._working_preview.start(1)
        QTest.qWait(30)
        self.assertEqual(tag.state, "waiting")
        self.assertEqual(badge._breath, 0)
        self.assertFalse(window._breath_timer.isActive())

    def test_live_message_and_both_demo_directions_fly_in_order(self) -> None:
        track = self.window.track
        arrivals = []
        track.arrived.connect(arrivals.append)
        self.window.simulate("antigravity")
        self.window.simulate("codex")
        insert(self.db, message_row(2, subject="Live"))
        self.window.poll_bus()

        self.assertEqual(track.active_message.recipient, "codex")
        for _ in range(4):
            track.advance(16)
            self.assertFalse(self.window.grab().isNull())
        self.assertGreater(track.progress, 0)
        track.advance(FLIGHT_DURATION_MS)
        self.assertEqual(self.window.badges["codex"]._ripple.state(), QTimeLine.Running)
        self.assertEqual(track.active_message.recipient, "antigravity")
        for _ in range(4):
            track.advance(16)
            self.assertFalse(self.window.grab().isNull())
        track.advance(FLIGHT_DURATION_MS)
        self.assertEqual(self.window.badges["antigravity"]._ripple.state(), QTimeLine.Running)
        self.assertEqual(track.active_message.subject, "Live")
        track.advance(FLIGHT_DURATION_MS)
        self.assertEqual(arrivals, ["codex", "antigravity", "codex"])
        self.assertIsNone(track.active_message)

    def test_idle_label_on_startup_and_reverts_after_flight_hold(self) -> None:
        track = self.window.track
        # Startup ignores pre-existing historical DB subjects and shows the fixed idle label.
        self.assertEqual(track.display_label, IDLE_LABEL)
        self.assertFalse(track._subject_timer.isActive())

        insert(self.db, message_row(2, subject="Live sync"))
        self.window.poll_bus()
        self.assertIsNotNone(track.active_message)
        self.assertEqual(track.display_label, "Live sync")
        self.assertFalse(track._subject_timer.isActive())

        # After landing, the subject stays briefly then reverts to the fixed idle label.
        track.advance(FLIGHT_DURATION_MS)
        self.assertIsNone(track.active_message)
        self.assertEqual(track.display_label, "Live sync")
        self.assertTrue(track._subject_timer.isActive())

        track._subject_timer.start(1)
        QTest.qWait(30)
        self.assertEqual(track.display_label, IDLE_LABEL)
        self.assertFalse(track._subject_timer.isActive())


if __name__ == "__main__":
    unittest.main()
