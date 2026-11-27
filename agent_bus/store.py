"""SQLite WAL shared message bus store supporting both Stdio and HTTP transports."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import BusConfig, normalize_role


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_task_id() -> str:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return f"T-{stamp}-{uuid.uuid4().hex[:4]}"


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS channels (
    channel_key TEXT PRIMARY KEY,
    display_path TEXT NOT NULL,
    created_at TEXT NOT NULL,
    last_activity_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    channel_key TEXT NOT NULL,
    display_path TEXT NOT NULL,
    sender TEXT NOT NULL,
    recipient TEXT NOT NULL,
    msg_type TEXT NOT NULL DEFAULT 'task',
    subject TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL,
    priority TEXT NOT NULL DEFAULT 'normal',
    reply_to INTEGER,
    task_id TEXT,
    artifacts_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    delivered_at TEXT,
    acked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_messages_inbox
    ON messages(channel_key, recipient, status, id);

CREATE INDEX IF NOT EXISTS idx_messages_channel_id
    ON messages(channel_key, id);

CREATE TABLE IF NOT EXISTS presence (
    channel_key TEXT NOT NULL,
    role TEXT NOT NULL,
    state TEXT NOT NULL,
    detail TEXT NOT NULL DEFAULT '',
    pid INTEGER NOT NULL,
    updated_at REAL NOT NULL,
    updated_at_iso TEXT NOT NULL,
    PRIMARY KEY (channel_key, role)
);

CREATE TABLE IF NOT EXISTS session_bindings (
    channel_key TEXT NOT NULL,
    role TEXT NOT NULL,
    session_id TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (channel_key, role)
);
"""


class BusStore:
    """Process-safe and thread-safe SQLite WAL message bus store."""

    def __init__(self, config: BusConfig) -> None:
        self.config = config
        self.config.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.config.log_dir.mkdir(parents=True, exist_ok=True)
        self._cond = threading.Condition()
        self._event_seq = 0
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            str(self.config.db_path),
            timeout=15.0,
            isolation_level=None,
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=15000;")
        return conn

    def _init_db(self) -> None:
        conn = self._connect()
        try:
            conn.executescript(SCHEMA_SQL)
        finally:
            conn.close()

    def _notify_local(self) -> None:
        with self._cond:
            self._event_seq += 1
            self._cond.notify_all()

    def _append_audit_log(self, msg: dict[str, Any]) -> None:
        try:
            day = datetime.now().strftime("%Y-%m-%d")
            log_file = self.config.log_dir / f"bus_{day}.jsonl"
            line = json.dumps(msg, ensure_ascii=False) + "\n"
            with log_file.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            # Audit logging must never break primary bus delivery.
            pass

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict[str, Any]:
        try:
            artifacts = json.loads(row["artifacts_json"] or "[]")
            if not isinstance(artifacts, list):
                artifacts = []
        except json.JSONDecodeError:
            artifacts = []
        return {
            "id": row["id"],
            "channel_key": row["channel_key"],
            "project_dir": row["display_path"],
            "sender": row["sender"],
            "recipient": row["recipient"],
            "msg_type": row["msg_type"],
            "subject": row["subject"],
            "content": row["content"],
            "priority": row["priority"],
            "reply_to": row["reply_to"],
            "task_id": row["task_id"],
            "artifacts": artifacts,
            "status": row["status"],
            "created_at": row["created_at"],
            "delivered_at": row["delivered_at"],
            "acked_at": row["acked_at"],
        }

    def _format_presence(self, row: sqlite3.Row | None) -> dict[str, Any]:
        if row is None:
            return {
                "state": "offline",
                "detail": "尚未进入频道",
                "updated_at": None,
                "age_sec": None,
            }
        age = max(0.0, time.time() - float(row["updated_at"]))
        raw_state = str(row["state"])
        effective_state = raw_state
        if raw_state == "waiting" and age > self.config.peer_stale_sec:
            effective_state = "offline"
        return {
            "role": row["role"],
            "state": effective_state,
            "raw_state": raw_state,
            "detail": row["detail"],
            "pid": row["pid"],
            "updated_at": row["updated_at_iso"],
            "age_sec": round(age, 1),
        }

    def _upsert_channel(self, conn: sqlite3.Connection, channel_key: str, display_path: str, ts: str) -> None:
        conn.execute(
            """
            INSERT INTO channels (channel_key, display_path, created_at, last_activity_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(channel_key) DO UPDATE SET
                display_path = excluded.display_path,
                last_activity_at = excluded.last_activity_at
            """,
            (channel_key, display_path, ts, ts),
        )

    def _upsert_presence(
        self,
        conn: sqlite3.Connection,
        channel_key: str,
        role: str,
        state: str,
        detail: str,
    ) -> None:
        now_epoch = time.time()
        ts = now_iso()
        conn.execute(
            """
            INSERT INTO presence (channel_key, role, state, detail, pid, updated_at, updated_at_iso)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_key, role) DO UPDATE SET
                state = excluded.state,
                detail = excluded.detail,
                pid = excluded.pid,
                updated_at = excluded.updated_at,
                updated_at_iso = excluded.updated_at_iso
            """,
            (channel_key, role, state, detail, os.getpid(), now_epoch, ts),
        )

    def update_presence(self, project_dir: str, role: str, state: str, detail: str = "") -> dict[str, Any]:
        norm_role = normalize_role(role)
        if not norm_role:
            raise ValueError("`role` 不能为空。")
        channel_key, display_path = self.config.canonicalize_project_dir(project_dir)
        ts = now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            self._upsert_channel(conn, channel_key, display_path, ts)
            self._upsert_presence(conn, channel_key, norm_role, state, detail)
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()
        self._notify_local()
        return {
            "channel_key": channel_key,
            "project_dir": display_path,
            "role": norm_role,
            "state": state,
            "detail": detail,
            "updated_at": ts,
        }

    def send_message(
        self,
        *,
        project_dir: str,
        sender: str,
        recipient: str,
        content: str,
        subject: str = "",
        msg_type: str = "task",
        priority: str = "normal",
        reply_to: int | None = None,
        task_id: str | None = None,
        artifacts: list[str] | None = None,
    ) -> dict[str, Any]:
        norm_sender = normalize_role(sender)
        norm_recipient = normalize_role(recipient)
        if not norm_sender:
            raise ValueError("`sender` 不能为空。")
        if not norm_recipient:
            raise ValueError("`to` (recipient) 不能为空。")
        if not content or not str(content).strip():
            raise ValueError("`content` 不能为空。")

        channel_key, display_path = self.config.canonicalize_project_dir(project_dir)
        ts = now_iso()
        resolved_task_id = (task_id or "").strip() or (new_task_id() if msg_type == "task" else None)
        clean_artifacts = [str(a) for a in (artifacts or []) if str(a).strip()]
        clean_subject = (subject or "").strip() or content.strip().splitlines()[0][:60]

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            self._upsert_channel(conn, channel_key, display_path, ts)

            # Inherit task_id from replied message if omitted.
            if reply_to is not None and not resolved_task_id:
                parent = conn.execute(
                    "SELECT task_id FROM messages WHERE id = ?",
                    (int(reply_to),),
                ).fetchone()
                if parent and parent["task_id"]:
                    resolved_task_id = parent["task_id"]

            cur = conn.execute(
                """
                INSERT INTO messages (
                    channel_key, display_path, sender, recipient,
                    msg_type, subject, content, priority,
                    reply_to, task_id, artifacts_json, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    channel_key,
                    display_path,
                    norm_sender,
                    norm_recipient,
                    msg_type,
                    clean_subject,
                    str(content),
                    priority,
                    int(reply_to) if reply_to is not None else None,
                    resolved_task_id,
                    json.dumps(clean_artifacts, ensure_ascii=False),
                    ts,
                ),
            )
            msg_id = int(cur.lastrowid)

            sender_state = "idle" if msg_type == "result" else "working"
            self._upsert_presence(
                conn,
                channel_key,
                norm_sender,
                sender_state,
                f"已发送 #{msg_id} 给 {norm_recipient}: {clean_subject}",
            )

            row = conn.execute("SELECT * FROM messages WHERE id = ?", (msg_id,)).fetchone()
            peer_row = conn.execute(
                "SELECT * FROM presence WHERE channel_key = ? AND role = ?",
                (channel_key, norm_recipient),
            ).fetchone()
            unread_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM messages
                WHERE channel_key = ? AND recipient = ? AND status = 'pending'
                """,
                (channel_key, norm_recipient),
            ).fetchone()
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

        msg = self._row_to_message(row)
        self._append_audit_log(msg)
        self._notify_local()

        return {
            "message": msg,
            "peer_presence": self._format_presence(peer_row),
            "recipient_pending_count": int(unread_row["cnt"]) if unread_row else 1,
        }

    def fetch_pending(
        self,
        *,
        project_dir: str,
        role: str,
        limit: int = 10,
        mark_read: bool = True,
        after_id: int = 0,
    ) -> dict[str, Any]:
        norm_role = normalize_role(role)
        if not norm_role:
            raise ValueError("`role` 不能为空。")
        channel_key, display_path = self.config.canonicalize_project_dir(project_dir)
        limit = max(1, min(int(limit), 50))
        after_id = max(0, int(after_id))
        ts = now_iso()

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            rows = conn.execute(
                """
                SELECT * FROM messages
                WHERE channel_key = ? AND recipient = ? AND status = 'pending' AND id > ?
                ORDER BY id ASC
                LIMIT ?
                """,
                (channel_key, norm_role, after_id, limit),
            ).fetchall()

            messages = [self._row_to_message(r) for r in rows]
            if messages and mark_read:
                ids = [m["id"] for m in messages]
                placeholders = ",".join("?" for _ in ids)
                conn.execute(
                    f"UPDATE messages SET status = 'delivered', delivered_at = ? WHERE id IN ({placeholders})",
                    [ts, *ids],
                )
                for m in messages:
                    m["status"] = "delivered"
                    m["delivered_at"] = ts
                last_msg = messages[-1]
                self._upsert_channel(conn, channel_key, display_path, ts)
                is_result = last_msg.get("msg_type") == "result"
                self._upsert_presence(
                    conn,
                    channel_key,
                    norm_role,
                    "idle" if is_result else "working",
                    (f"已查收回执 #{last_msg['id']}: {last_msg['subject']}" if is_result else f"已接收 #{last_msg['id']}: {last_msg['subject']}"),
                )

            remaining_row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM messages
                WHERE channel_key = ? AND recipient = ? AND status = 'pending'
                """,
                (channel_key, norm_role),
            ).fetchone()
            peers = conn.execute(
                "SELECT * FROM presence WHERE channel_key = ?",
                (channel_key,),
            ).fetchall()
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

        if messages and mark_read:
            self._notify_local()

        return {
            "channel_key": channel_key,
            "project_dir": display_path,
            "role": norm_role,
            "messages": messages,
            "remaining_pending": int(remaining_row["cnt"]) if remaining_row else 0,
            "presence": {r["role"]: self._format_presence(r) for r in peers},
        }

    def wait_message(
        self,
        *,
        project_dir: str,
        role: str,
        timeout_sec: int,
        limit: int = 5,
        after_id: int = 0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        norm_role = normalize_role(role)
        if not norm_role:
            raise ValueError("`role` 不能为空。")
        channel_key, display_path = self.config.canonicalize_project_dir(project_dir)
        timeout_sec = max(1, min(int(timeout_sec), self.config.max_wait_timeout_sec))

        start = time.monotonic()
        deadline = start + timeout_sec

        # Fast path: return immediately if pending messages are already queued.
        immediate = self.fetch_pending(
            project_dir=display_path,
            role=norm_role,
            limit=limit,
            mark_read=True,
            after_id=after_id,
        )
        if immediate["messages"]:
            immediate["timed_out"] = False
            immediate["waited_sec"] = round(time.monotonic() - start, 2)
            return immediate

        self.update_presence(display_path, norm_role, "waiting", "正在待命监听新消息...")
        last_heartbeat = time.monotonic()

        while True:
            if cancel_event is not None and cancel_event.is_set():
                self.update_presence(display_path, norm_role, "idle", "监听已取消")
                return {
                    "channel_key": channel_key,
                    "project_dir": display_path,
                    "role": norm_role,
                    "messages": [],
                    "remaining_pending": 0,
                    "timed_out": True,
                    "cancelled": True,
                    "waited_sec": round(time.monotonic() - start, 2),
                }

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break

            with self._cond:
                self._cond.wait(timeout=min(self.config.poll_interval_sec, remaining))

            res = self.fetch_pending(
                project_dir=display_path,
                role=norm_role,
                limit=limit,
                mark_read=True,
                after_id=after_id,
            )
            if res["messages"]:
                res["timed_out"] = False
                res["waited_sec"] = round(time.monotonic() - start, 2)
                return res

            now_m = time.monotonic()
            if now_m - last_heartbeat >= 5.0:
                self.update_presence(display_path, norm_role, "waiting", "正在待命监听新消息...")
                last_heartbeat = now_m

        self.update_presence(display_path, norm_role, "idle", "本轮监听超时，暂无新消息")
        final_status = self.fetch_pending(
            project_dir=display_path,
            role=norm_role,
            limit=limit,
            mark_read=False,
        )
        final_status["timed_out"] = True
        final_status["waited_sec"] = round(time.monotonic() - start, 2)
        return final_status

    def ack_message(self, message_id: int, role: str | None = None, note: str = "") -> dict[str, Any]:
        ts = now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (int(message_id),)).fetchone()
            if row is None:
                conn.execute("ROLLBACK;")
                raise ValueError(f"未找到消息 #{message_id}。")
            conn.execute(
                """
                UPDATE messages
                SET status = 'acknowledged',
                    delivered_at = COALESCE(delivered_at, ?),
                    acked_at = ?
                WHERE id = ?
                """,
                (ts, ts, int(message_id)),
            )
            if role:
                norm_role = normalize_role(role)
                if norm_role:
                    detail = note.strip() or f"已确认消息 #{message_id}"
                    self._upsert_presence(conn, row["channel_key"], norm_role, "working", detail)
            updated = conn.execute("SELECT * FROM messages WHERE id = ?", (int(message_id),)).fetchone()
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()
        self._notify_local()
        return self._row_to_message(updated)

    def mark_message_delivered(
        self,
        message_id: int,
        *,
        recipient: str | None = None,
        detail: str = "",
    ) -> dict[str, Any]:
        """Mark a message delivered (e.g., after pushing directly via `codex queue`)."""
        ts = now_iso()
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            row = conn.execute("SELECT * FROM messages WHERE id = ?", (int(message_id),)).fetchone()
            if row is None:
                conn.execute("ROLLBACK;")
                raise ValueError(f"未找到消息 #{message_id}。")
            conn.execute(
                """
                UPDATE messages
                SET status = CASE WHEN status = 'pending' THEN 'delivered' ELSE status END,
                    delivered_at = COALESCE(delivered_at, ?)
                WHERE id = ?
                """,
                (ts, int(message_id)),
            )
            norm_rec = normalize_role(recipient or row["recipient"])
            if norm_rec:
                self._upsert_presence(
                    conn,
                    row["channel_key"],
                    norm_rec,
                    "working",
                    detail or f"已推送消息 #{message_id}",
                )
            updated = conn.execute("SELECT * FROM messages WHERE id = ?", (int(message_id),)).fetchone()
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()
        self._notify_local()
        return self._row_to_message(updated)

    def bind_session(
        self,
        *,
        project_dir: str,
        role: str,
        session_id: str,
        label: str = "",
    ) -> dict[str, Any]:
        norm_role = normalize_role(role)
        if not norm_role:
            raise ValueError("`role` 不能为空。")
        sid = str(session_id or "").strip()
        if not sid:
            raise ValueError("`thread_id` / `session_id` 不能为空。")
        channel_key, display_path = self.config.canonicalize_project_dir(project_dir)
        ts = now_iso()

        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            self._upsert_channel(conn, channel_key, display_path, ts)
            conn.execute(
                """
                INSERT INTO session_bindings (channel_key, role, session_id, label, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(channel_key, role) DO UPDATE SET
                    session_id = excluded.session_id,
                    label = excluded.label,
                    updated_at = excluded.updated_at
                """,
                (channel_key, norm_role, sid, label.strip(), ts),
            )
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()

        self._notify_local()
        return {
            "channel_key": channel_key,
            "project_dir": display_path,
            "role": norm_role,
            "session_id": sid,
            "label": label.strip(),
            "updated_at": ts,
        }

    def get_session_binding(self, project_dir: str, role: str) -> dict[str, Any] | None:
        norm_role = normalize_role(role)
        if not norm_role:
            return None
        channel_key, display_path = self.config.canonicalize_project_dir(project_dir)
        conn = self._connect()
        try:
            row = conn.execute(
                "SELECT * FROM session_bindings WHERE channel_key = ? AND role = ?",
                (channel_key, norm_role),
            ).fetchone()
        finally:
            conn.close()
        if row is None:
            return None
        return {
            "channel_key": channel_key,
            "project_dir": display_path,
            "role": row["role"],
            "session_id": row["session_id"],
            "label": row["label"],
            "updated_at": row["updated_at"],
        }

    def unbind_session(self, project_dir: str, role: str) -> bool:
        norm_role = normalize_role(role)
        if not norm_role:
            return False
        channel_key, _ = self.config.canonicalize_project_dir(project_dir)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            cur = conn.execute(
                "DELETE FROM session_bindings WHERE channel_key = ? AND role = ?",
                (channel_key, norm_role),
            )
            conn.execute("COMMIT;")
            deleted = cur.rowcount > 0
        except Exception:
            conn.execute("ROLLBACK;")
            raise
        finally:
            conn.close()
        if deleted:
            self._notify_local()
        return deleted

    def get_history(self, project_dir: str, limit: int = 20, after_id: int = 0) -> dict[str, Any]:
        channel_key, display_path = self.config.canonicalize_project_dir(project_dir)
        limit = max(1, min(int(limit), 200))
        after_id = max(0, int(after_id))

        conn = self._connect()
        try:
            if after_id > 0:
                rows = conn.execute(
                    """
                    SELECT * FROM messages
                    WHERE channel_key = ? AND id > ?
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (channel_key, after_id, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM (
                        SELECT * FROM messages
                        WHERE channel_key = ?
                        ORDER BY id DESC
                        LIMIT ?
                    ) sub ORDER BY id ASC
                    """,
                    (channel_key, limit),
                ).fetchall()
            peers = conn.execute(
                "SELECT * FROM presence WHERE channel_key = ?",
                (channel_key,),
            ).fetchall()
        finally:
            conn.close()

        return {
            "channel_key": channel_key,
            "project_dir": display_path,
            "messages": [self._row_to_message(r) for r in rows],
            "presence": {r["role"]: self._format_presence(r) for r in peers},
        }

    def get_bus_status(self, project_dir: str | None = None) -> dict[str, Any]:
        filter_key: str | None = None
        if project_dir:
            filter_key, _ = self.config.canonicalize_project_dir(project_dir)

        conn = self._connect()
        try:
            if filter_key:
                ch_rows = conn.execute(
                    "SELECT * FROM channels WHERE channel_key = ? ORDER BY last_activity_at DESC",
                    (filter_key,),
                ).fetchall()
            else:
                ch_rows = conn.execute(
                    "SELECT * FROM channels ORDER BY last_activity_at DESC LIMIT 50"
                ).fetchall()

            channels: list[dict[str, Any]] = []
            for ch in ch_rows:
                ck = ch["channel_key"]
                p_rows = conn.execute(
                    "SELECT * FROM presence WHERE channel_key = ?",
                    (ck,),
                ).fetchall()
                pending_rows = conn.execute(
                    """
                    SELECT recipient, COUNT(*) AS cnt
                    FROM messages
                    WHERE channel_key = ? AND status = 'pending'
                    GROUP BY recipient
                    """,
                    (ck,),
                ).fetchall()
                total_row = conn.execute(
                    "SELECT COUNT(*) AS cnt, MAX(id) AS last_id FROM messages WHERE channel_key = ?",
                    (ck,),
                ).fetchone()
                bind_rows = conn.execute(
                    "SELECT * FROM session_bindings WHERE channel_key = ?",
                    (ck,),
                ).fetchall()

                channels.append(
                    {
                        "channel_key": ck,
                        "project_dir": ch["display_path"],
                        "created_at": ch["created_at"],
                        "last_activity_at": ch["last_activity_at"],
                        "total_messages": int(total_row["cnt"]) if total_row else 0,
                        "last_message_id": total_row["last_id"] if total_row else None,
                        "pending_by_recipient": {r["recipient"]: int(r["cnt"]) for r in pending_rows},
                        "presence": {r["role"]: self._format_presence(r) for r in p_rows},
                        "bindings": {
                            r["role"]: {
                                "session_id": r["session_id"],
                                "label": r["label"],
                                "updated_at": r["updated_at"],
                            }
                            for r in bind_rows
                        },
                    }
                )
        finally:
            conn.close()

        return {
            "db_path": str(self.config.db_path),
            "allowed_projects": self.config.allowed_projects,
            "channels": channels,
        }

    def snapshot_all(self, limit_messages: int = 100) -> dict[str, Any]:
        """Full snapshot for the Live Monitor Web UI."""
        status = self.get_bus_status()
        conn = self._connect()
        try:
            rows = conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages
                    ORDER BY id DESC
                    LIMIT ?
                ) sub ORDER BY id ASC
                """,
                (max(1, min(limit_messages, 500)),),
            ).fetchall()
        finally:
            conn.close()
        return {
            "server_time": now_iso(),
            "db_path": status["db_path"],
            "allowed_projects": status["allowed_projects"],
            "channels": status["channels"],
            "messages": [self._row_to_message(r) for r in rows],
        }

    def get_change_marker(self) -> tuple[int, float]:
        """Lightweight marker to detect cross-process SQLite changes for SSE UI."""
        conn = self._connect()
        try:
            m = conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id, COUNT(*) AS cnt FROM messages"
            ).fetchone()
            d = conn.execute(
                "SELECT COUNT(*) AS cnt FROM messages WHERE status = 'pending'"
            ).fetchone()
            p = conn.execute(
                "SELECT COALESCE(MAX(updated_at), 0.0) AS max_ts FROM presence"
            ).fetchone()
            sig = int(m["max_id"]) * 100000 + int(m["cnt"]) * 100 + int(d["cnt"])
            return sig, float(p["max_ts"])
        finally:
            conn.close()
