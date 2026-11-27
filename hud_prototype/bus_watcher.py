"""Read the Agent Bus SQLite databases without taking part in delivery."""

from __future__ import annotations

import hashlib
import json
import ntpath
import os
import sqlite3
import time
from collections.abc import Iterable
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


HISTORY_LIMIT = 8
ROLES = ("antigravity", "codex")
STATES = ("waiting", "working", "idle", "offline")
SEND_FEEDBACK_SECONDS = 10
REVIEW_FEEDBACK_SECONDS = 15
WAITING_STALE_SECONDS = 35
WORKING_STALE_SECONDS = 1200
OFFLINE_STALE_SECONDS = 3600
LIVE_ACTIVITY_STALE_SECONDS = 900
TAIL_READ_BYTES = 24576


def _read_tail_jsonl(path: Path, max_bytes: int = TAIL_READ_BYTES) -> list[dict]:
    """Read and parse the last few JSONL records from a file without loading the whole file."""
    try:
        size = path.stat().st_size
        if size <= 0:
            return []
        with path.open("rb") as fh:
            if size > max_bytes:
                fh.seek(size - max_bytes)
                # Drop potentially truncated first line
                fh.readline()
            chunk = fh.read().decode("utf-8", errors="replace")
    except OSError:
        return []

    records: list[dict] = []
    for line in chunk.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            records.append(obj)
    return records


def _probe_antigravity_live_state(brain_dir: Path, now: float) -> str | None:
    """Inspect recent Antigravity transcript.jsonl files to detect real-time working/idle state."""
    if not brain_dir.is_dir():
        return None
    recent: list[tuple[float, Path]] = []
    try:
        with os.scandir(brain_dir) as entries:
            for entry in entries:
                if not entry.is_dir():
                    continue
                log_path = Path(entry.path) / ".system_generated" / "logs" / "transcript.jsonl"
                try:
                    mtime = log_path.stat().st_mtime
                except OSError:
                    continue
                if now - mtime <= OFFLINE_STALE_SECONDS:
                    recent.append((mtime, log_path))
    except OSError:
        return None

    if not recent:
        return None
    recent.sort(key=lambda item: item[0], reverse=True)

    any_idle = False
    for mtime, log_path in recent[:5]:
        age = now - mtime
        records = _read_tail_jsonl(log_path)
        if not records:
            continue
        # Walk backwards skipping passive SYSTEM_MESSAGE notices.
        last_rec: dict | None = None
        for rec in reversed(records):
            if rec.get("type") == "SYSTEM_MESSAGE":
                continue
            last_rec = rec
            break
        if last_rec is None:
            continue

        status = str(last_rec.get("status") or "").upper()
        step_type = str(last_rec.get("type") or "").upper()
        has_tools = bool(last_rec.get("tool_calls"))

        # Working if:
        # - step is actively RUNNING, or
        # - last step is USER_INPUT (model thinking) or GENERIC (tool output returned, model thinking), or
        # - last step is PLANNER_RESPONSE that invoked tool_calls (tool executing).
        is_working = (
            status == "RUNNING"
            or step_type in ("USER_INPUT", "GENERIC")
            or (step_type == "PLANNER_RESPONSE" and has_tools)
        )
        if is_working and age <= LIVE_ACTIVITY_STALE_SECONDS:
            return "working"
        any_idle = True

    return "idle" if any_idle else None


def _probe_codex_live_state(sessions_dir: Path, now: float) -> str | None:
    """Inspect the latest Codex rollout JSONL files to detect real-time working/idle state."""
    if not sessions_dir.is_dir():
        return None

    # Find the most recent date leaf directories (YYYY/MM/DD) quickly without scanning old archives.
    day_dirs: list[Path] = []
    try:
        years = sorted((p for p in sessions_dir.iterdir() if p.is_dir()), reverse=True)
        for y in years[:2]:
            months = sorted((p for p in y.iterdir() if p.is_dir()), reverse=True)
            for m in months[:2]:
                days = sorted((p for p in m.iterdir() if p.is_dir()), reverse=True)
                day_dirs.extend(days[:2])
                if len(day_dirs) >= 3:
                    break
            if len(day_dirs) >= 3:
                break
    except OSError:
        return None

    recent: list[tuple[float, Path]] = []
    for d in day_dirs:
        try:
            with os.scandir(d) as entries:
                for entry in entries:
                    if not entry.name.endswith(".jsonl"):
                        continue
                    try:
                        mtime = entry.stat().st_mtime
                    except OSError:
                        continue
                    if now - mtime <= OFFLINE_STALE_SECONDS:
                        recent.append((mtime, Path(entry.path)))
        except OSError:
            continue

    if not recent:
        return None
    recent.sort(key=lambda item: item[0], reverse=True)

    any_idle = False
    for mtime, rollout_path in recent[:5]:
        age = now - mtime
        records = _read_tail_jsonl(rollout_path)
        if not records:
            continue

        # Determine whether the most recent turn event is active or finished.
        turn_state: str | None = None
        for rec in reversed(records):
            rtype = rec.get("type")
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            ptype = str(payload.get("type") or "")
            if rtype == "event_msg":
                if ptype in ("task_complete", "turn_aborted"):
                    turn_state = "idle"
                    break
                if ptype in ("task_started", "user_message", "agent_reasoning", "exec_command_begin", "mcp_tool_call_begin"):
                    turn_state = "working"
                    break
            elif rtype == "response_item":
                if ptype in ("function_call", "function_call_output", "custom_tool_call", "custom_tool_call_output", "reasoning"):
                    turn_state = "working"
                    break
                if ptype == "message" and payload.get("role") == "user":
                    turn_state = "working"
                    break

        if turn_state == "working" and age <= LIVE_ACTIVITY_STALE_SECONDS:
            return "working"
        any_idle = True

    return "idle" if any_idle else None


def _default_antigravity_brain_dir() -> Path:
    return Path.home() / ".gemini" / "antigravity" / "brain"


def _default_codex_sessions_dir() -> Path:
    codex_home = os.environ.get("CODEX_HOME", "").strip()
    base = Path(os.path.expandvars(os.path.expanduser(codex_home))) if codex_home else (Path.home() / ".codex")
    return base / "sessions"


def _discover_default_databases() -> tuple[Path, ...]:
    """Locate Agent Bus SQLite databases portably across dev and deployed tool layouts."""
    candidates: list[Path] = []
    env_db = os.environ.get("AGENT_BUS_DB", "").strip()
    if env_db:
        candidates.append(Path(os.path.expandvars(os.path.expanduser(env_db))))

    # 1. Configured Antigravity MCP server path (~/.gemini/config/mcp_config.json)
    try:
        mcp_cfg = Path.home() / ".gemini" / "config" / "mcp_config.json"
        if mcp_cfg.exists():
            data = json.loads(mcp_cfg.read_text(encoding="utf-8-sig"))
            entry = (data.get("mcpServers") or {}).get("agent-bus") or {}
            args = entry.get("args") or []
            if args:
                srv_path = Path(str(args[0]))
                if srv_path.is_absolute():
                    candidates.append(srv_path.parent / "data" / "agent_bus.db")
    except (OSError, ValueError, TypeError):
        pass

    # 2. Sibling tools layout (e.g. <tools>/agent-bus-hud alongside <tools>/agent-bus-mcp)
    repo_root = Path(__file__).resolve().parent.parent
    candidates.append(repo_root.parent / "agent-bus-mcp" / "data" / "agent_bus.db")
    # 3. Monorepo / local workspace layout
    candidates.append(repo_root / "data" / "agent_bus.db")

    return tuple(dict.fromkeys(p.resolve() for p in candidates))


DEFAULT_DATABASES = _discover_default_databases()

MESSAGE_QUERY = """
    SELECT id, channel_key, display_path, sender, recipient, msg_type,
           subject, content, created_at, task_id
    FROM messages
    WHERE ((sender = 'antigravity' AND recipient = 'codex')
        OR (sender = 'codex' AND recipient = 'antigravity'))
"""


@dataclass(frozen=True)
class Message:
    id: int
    channel_key: str
    project_dir: str
    sender: str
    recipient: str
    msg_type: str
    subject: str
    content: str
    created_at: str
    task_id: str | None = None

    @property
    def time_key(self) -> tuple[float, int]:
        try:
            return datetime.fromisoformat(self.created_at).timestamp(), self.id
        except (ValueError, OSError, OverflowError):
            return 0.0, self.id

    @property
    def fingerprint(self) -> bytes:
        # The two databases can assign different IDs to the same message.
        identity = (
            ntpath.normcase(ntpath.normpath(self.channel_key)),
            self.sender, self.recipient, self.msg_type, self.subject, self.content,
            self.created_at, self.task_id,
        )
        return hashlib.blake2b(repr(identity).encode("utf-8"), digest_size=16).digest()


@dataclass(frozen=True)
class Snapshot:
    history: tuple[Message, ...]
    new_messages: tuple[Message, ...]
    states: dict[str, str]


@dataclass(frozen=True)
class Presence:
    updated_at: float
    state: str
    detail: str

    def state_at(self, now: float, role: str = "") -> str:
        age = now - self.updated_at
        if age > OFFLINE_STALE_SECONDS or self.state not in STATES:
            return "offline"
        if self.state == "waiting" and age > WAITING_STALE_SECONDS:
            return "idle"
        if self.state == "working":
            if self.detail.startswith("已发送"):
                limit = SEND_FEEDBACK_SECONDS
            elif self.detail.startswith("已查收回执") or (role == "antigravity" and self.detail.startswith("已接收")):
                limit = REVIEW_FEEDBACK_SECONDS
            else:
                limit = WORKING_STALE_SECONDS
            if age > limit:
                return "idle"
        return self.state


@dataclass
class Database:
    path: Path
    cursor: int | None = None
    identity: tuple[int, int] | None = None
    presence: dict[str, Presence] = field(default_factory=dict)

    def scan(self) -> tuple[bool, list[Message]]:
        """Return (history_only, messages), leaving cursors intact on errors."""
        try:
            stat = self.path.stat()
            identity = stat.st_dev, stat.st_ino
            history_only = self.cursor is None or self.identity not in (None, identity)
            with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=0.025)) as db:
                db.execute("BEGIN")
                tables = {row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name IN ('messages', 'presence')"
                )}
                messages = self._read_messages(db, history_only) if "messages" in tables else []
                presence = self._read_presence(db) if "presence" in tables else {}
        except FileNotFoundError:
            if self.cursor is None:
                self.cursor = 0
            self.presence.clear()
            return False, []
        except (OSError, sqlite3.Error):
            return False, []

        self.identity = identity
        self.presence = presence
        previous_id = 0 if history_only else self.cursor
        self.cursor = max((message.id for message in messages), default=previous_id)
        return history_only, messages

    def _read_messages(self, db: sqlite3.Connection, history_only: bool) -> list[Message]:
        if history_only:
            rows = reversed(db.execute(MESSAGE_QUERY + " ORDER BY id DESC LIMIT ?", (HISTORY_LIMIT,)).fetchall())
        else:
            rows = db.execute(MESSAGE_QUERY + " AND id > ? ORDER BY id", (self.cursor,))
        return [Message(*row) for row in rows]

    @staticmethod
    def _read_presence(db: sqlite3.Connection) -> dict[str, Presence]:
        cursor = db.cursor()
        cursor.row_factory = sqlite3.Row
        rows = cursor.execute("""
            SELECT * FROM (
                SELECT presence.*,
                       ROW_NUMBER() OVER (PARTITION BY role ORDER BY updated_at DESC, channel_key) AS rank
                FROM presence WHERE role IN ('antigravity', 'codex')
            ) WHERE rank = 1
        """)
        return {
            row["role"]: Presence(
                row["updated_at"], row["state"], (row["detail"] or "") if "detail" in row.keys() else "",
            )
            for row in rows
        }


class BusWatcher:
    def __init__(
        self,
        db: str | Path = "auto",
        *,
        auto_paths: Iterable[Path] = DEFAULT_DATABASES,
        enable_live_probes: bool | None = None,
        antigravity_brain_dir: Path | None = None,
        codex_sessions_dir: Path | None = None,
    ):
        paths = auto_paths if db == "auto" else (Path(db),)
        self._sources = [Database(path) for path in dict.fromkeys(Path(path).resolve() for path in paths)]
        self._seen: dict[bytes, tuple[Path, int]] = {}
        self._history: tuple[Message, ...] = ()
        self._enable_live_probes = (
            (db == "auto" and auto_paths is DEFAULT_DATABASES)
            if enable_live_probes is None
            else enable_live_probes
        )
        self._brain_dir = antigravity_brain_dir or _default_antigravity_brain_dir()
        self._codex_sessions_dir = codex_sessions_dir or _default_codex_sessions_dir()
        self.poll()

    def poll(self) -> Snapshot:
        """Return the latest eight messages, new arrivals, and current role states."""
        historic = []
        arrivals = []
        latest_presence: dict[str, Presence] = {}
        for source in self._sources:
            history_only, messages = source.scan()
            batch = historic if history_only else arrivals
            batch.extend((source.path, message) for message in messages)
            for role, presence in source.presence.items():
                if role not in latest_presence or presence.updated_at > latest_presence[role].updated_at:
                    latest_presence[role] = presence

        history = self._distinct(historic)
        new_messages = tuple(sorted(self._distinct(arrivals), key=lambda message: message.time_key))
        if history or new_messages:
            merged = [*self._history, *history, *new_messages]
            self._history = tuple(sorted(merged, key=lambda message: message.time_key, reverse=True)[:HISTORY_LIMIT])

        now = time.time()
        states = dict.fromkeys(ROLES, "offline")
        states.update({role: presence.state_at(now, role) for role, presence in latest_presence.items()})

        if self._enable_live_probes:
            agy_live = _probe_antigravity_live_state(self._brain_dir, now)
            if agy_live == "working":
                states["antigravity"] = "working"
            elif agy_live == "idle" and states["antigravity"] != "waiting":
                states["antigravity"] = "idle"

            cdx_live = _probe_codex_live_state(self._codex_sessions_dir, now)
            if cdx_live == "working":
                states["codex"] = "working"
            elif cdx_live == "idle" and states["codex"] != "waiting":
                states["codex"] = "idle"

        return Snapshot(self._history, new_messages, states)

    def _distinct(self, batch: list[tuple[Path, Message]]) -> list[Message]:
        messages = []
        for path, message in batch:
            key = message.fingerprint
            # Preserve repeated sends with separate IDs in the owning database.
            seen_path, seen_id = self._seen.get(key, (path, 0))
            if path == seen_path and message.id > seen_id:
                self._seen[key] = path, message.id
                messages.append(message)
        return messages
