"""Zero-polling push delivery to Codex sidebar/desktop/CLI via official `codex queue`."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from .config import BusConfig, _canonical_key


UUID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


@dataclass
class CodexSessionInfo:
    thread_id: str
    cwd: str
    channel_key: str
    rollout_path: str
    mtime: float
    updated_at: str
    source: str = ""
    title: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "thread_id": self.thread_id,
            "cwd": self.cwd,
            "channel_key": self.channel_key,
            "rollout_path": self.rollout_path,
            "updated_at": self.updated_at,
            "source": self.source,
            "title": self.title,
        }


def resolve_codex_home(cfg: BusConfig) -> Path:
    if cfg.codex_home:
        return Path(cfg.codex_home)
    env_home = os.environ.get("CODEX_HOME")
    if env_home:
        return Path(os.path.expandvars(os.path.expanduser(env_home)))
    return Path.home() / ".codex"


def _load_session_index_titles(codex_home: Path) -> dict[str, str]:
    titles: dict[str, str] = {}
    index_file = codex_home / "session_index.jsonl"
    if not index_file.exists():
        return titles
    try:
        with index_file.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                sid = rec.get("id") or rec.get("thread_id") or rec.get("session_id")
                name = rec.get("thread_name") or rec.get("name") or rec.get("title")
                if sid and name:
                    titles[str(sid)] = str(name)
    except OSError:
        pass
    return titles


_WRAPPER_PREFIXES = (
    "<environment_context>",
    "<permissions",
    "<instructions>",
    "<user_instructions>",
    "<collaboration_mode>",
    "<app-context>",
    "<skill>",
    "# agents.md",
)


def _clean_user_title(raw_text: str) -> str:
    text = raw_text.strip()
    if not text:
        return ""
    low = text.lower()
    if any(low.startswith(p) for p in _WRAPPER_PREFIXES):
        return ""
    # If the first message was pushed by agent-bus, extract its clean subject line.
    if text.startswith("[来自 ") and "的协作指令" in text.splitlines()[0]:
        for ln in text.splitlines()[1:8]:
            if ln.strip().startswith("主题:"):
                subj = ln.split(":", 1)[1].strip()
                if subj:
                    return subj[:80]
    first_line = " ".join(text.splitlines()[0].split())
    return first_line[:80]


def _parse_rollout_meta(rollout_file: Path, titles: dict[str, str]) -> CodexSessionInfo | None:
    try:
        st = rollout_file.stat()
    except OSError:
        return None

    thread_id = ""
    cwd = ""
    source = ""
    meta_title = ""
    first_user_text = ""

    try:
        with rollout_file.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                if idx >= 120:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue

                rec_type = rec.get("type")
                payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}

                if rec_type == "session_meta" and payload:
                    if not thread_id and payload.get("id"):
                        thread_id = str(payload["id"])
                    if not cwd and payload.get("cwd"):
                        cwd = str(payload["cwd"])
                    if not meta_title and (payload.get("thread_name") or payload.get("title")):
                        meta_title = str(payload.get("thread_name") or payload.get("title")).strip()[:80]
                    if not source and payload.get("source"):
                        src = payload["source"]
                        if isinstance(src, dict):
                            source = json.dumps(src, ensure_ascii=False)
                        else:
                            source = str(src)
                elif rec_type == "turn_context" and payload and not cwd:
                    if payload.get("cwd"):
                        cwd = str(payload["cwd"])
                elif not first_user_text and rec_type in ("event_msg", "response_item") and payload:
                    if payload.get("type") == "user_message" and payload.get("message"):
                        cleaned = _clean_user_title(str(payload["message"]))
                        if cleaned:
                            first_user_text = cleaned
                    elif payload.get("role") == "user" and isinstance(payload.get("content"), list):
                        for part in payload["content"]:
                            if isinstance(part, dict) and part.get("text"):
                                cleaned = _clean_user_title(str(part["text"]))
                                if cleaned:
                                    first_user_text = cleaned
                                    break
                if thread_id and cwd and (meta_title or first_user_text):
                    break
    except OSError:
        return None

    if not thread_id:
        m = UUID_RE.search(rollout_file.name)
        if m:
            thread_id = m.group(0)
    if not thread_id or not cwd:
        return None

    # Ignore subagent sessions when auto-picking user sidebar sessions if explicitly tagged as subagent.
    resolved_cwd = os.path.realpath(os.path.abspath(cwd))
    ch_key = _canonical_key(resolved_cwd)
    updated_at = datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")
    title = titles.get(thread_id) or meta_title or first_user_text or "(未命名对话)"

    return CodexSessionInfo(
        thread_id=thread_id,
        cwd=resolved_cwd,
        channel_key=ch_key,
        rollout_path=str(rollout_file),
        mtime=st.st_mtime,
        updated_at=updated_at,
        source=source,
        title=title,
    )


def discover_codex_sessions(
    cfg: BusConfig,
    *,
    project_dir: str | None = None,
    limit: int = 10,
    include_subagents: bool = False,
) -> list[CodexSessionInfo]:
    """Discover recent Codex sessions from ~/.codex/sessions, optionally filtered by project_dir."""
    codex_home = resolve_codex_home(cfg)
    sessions_root = codex_home / "sessions"
    if not sessions_root.is_dir():
        return []

    target_key: str | None = None
    if project_dir:
        target_key, _ = cfg.canonicalize_project_dir(project_dir)

    candidates: list[tuple[float, Path]] = []
    for root_str, _dirs, files in os.walk(sessions_root):
        for fname in files:
            if not fname.endswith(".jsonl"):
                continue
            fpath = Path(root_str) / fname
            try:
                mtime = fpath.stat().st_mtime
            except OSError:
                continue
            candidates.append((mtime, fpath))

    candidates.sort(key=lambda item: item[0], reverse=True)
    titles = _load_session_index_titles(codex_home)

    results: list[CodexSessionInfo] = []
    seen_ids: set[str] = set()
    # Scan up to 150 most recent rollout files for fast response (<20ms typical).
    for _, fpath in candidates[:150]:
        info = _parse_rollout_meta(fpath, titles)
        if info is None or info.thread_id in seen_ids:
            continue
        if not include_subagents and "subagent" in info.source.lower():
            continue
        if target_key and info.channel_key != target_key:
            continue
        seen_ids.add(info.thread_id)
        results.append(info)
        if len(results) >= limit:
            break

    return results


def resolve_codex_command(cfg: BusConfig) -> list[str]:
    """Return a CreateProcessW-safe argv prefix (never going through cmd.exe .cmd quoting)."""
    if cfg.codex_executable:
        exe = str(Path(os.path.expandvars(os.path.expanduser(cfg.codex_executable))))
        if exe.lower().endswith(".js"):
            node = shutil.which("node") or "node"
            return [node, exe]
        return [exe]

    # Try locating npm-installed native codex.exe or codex.js first on Windows
    found = shutil.which("codex") or shutil.which("codex.exe") or shutil.which("codex.ps1") or shutil.which("codex.cmd")
    if found:
        found_path = Path(found).resolve()
        if found_path.suffix.lower() == ".exe" or os.name != "nt":
            return [str(found_path)]

        # On Windows, npm global shim lives beside node_modules/@openai/codex/...
        basedir = found_path.parent
        vendor_glob = list(
            (basedir / "node_modules" / "@openai" / "codex").glob(
                "node_modules/@openai/codex-win32-*/vendor/*/bin/codex.exe"
            )
        )
        if vendor_glob:
            return [str(vendor_glob[0])]

        codex_js = basedir / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if codex_js.exists():
            node_exe = basedir / "node.exe"
            if not node_exe.exists():
                node_found = shutil.which("node")
                node_exe = Path(node_found) if node_found else Path("node")
            return [str(node_exe), str(codex_js)]

        return [str(found_path)]

    raise FileNotFoundError(
        "未在 PATH 中找到 `codex` CLI。请在 config.json 中设置 `codex_executable` 或安装 `@openai/codex`。"
    )


def format_codex_push_message(msg: dict[str, Any]) -> str:
    """Format an incoming message so Codex displays it visibly in the sidebar and reports back cleanly."""
    lines = [
        f"[来自 {str(msg['sender']).upper()} 的协作指令 | 消息 #{msg['id']} | 任务ID: {msg.get('task_id') or '-'}]",
        f"项目路径: {msg['project_dir']}",
        f"主题: {msg.get('subject') or '(无主题)'}",
        f"类型: {msg.get('msg_type', 'task')} | 优先级: {msg.get('priority', 'normal')}",
    ]
    if msg.get("reply_to"):
        lines.append(f"关联回复消息: #{msg['reply_to']}")
    if msg.get("artifacts"):
        lines.append("关联文件: " + ", ".join(str(a) for a in msg["artifacts"]))
    lines.extend(
        [
            "",
            str(msg["content"]),
            "",
            "---",
            "[窗口可见性与回传要求]",
            "1. 请先在本窗口简明告知用户已收到来自 Antigravity 的上述指令内容，再严格在指定项目路径内执行。",
            (
                "2. 执行完成后，请调用 agent-bus 的 `send_message` 回传结果给 antigravity"
                f"（project_dir=\"{msg['project_dir']}\", to=\"antigravity\", msg_type=\"result\", "
                f"reply_to={msg['id']}, task_id=\"{msg.get('task_id') or ''}\", artifacts=[变更文件清单]）。"
            ),
            "3. 完成后直接结束本轮即可，不需要挂起等待下一条消息。",
        ]
    )
    return "\n".join(lines)


def push_to_codex_queue(
    cfg: BusConfig,
    *,
    thread_id: str,
    message_text: str,
    cwd: str | None = None,
    timeout_sec: int = 30,
) -> dict[str, Any]:
    """Push a message directly to an existing Codex thread via `codex queue`."""
    cmd_prefix = resolve_codex_command(cfg)
    argv = [*cmd_prefix, "queue", "--thread", thread_id, "--message", message_text]

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    run_cwd = cwd if (cwd and os.path.isdir(cwd)) else None

    try:
        proc = subprocess.run(
            argv,
            cwd=run_cwd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            shell=False,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "thread_id": thread_id,
            "command": cmd_prefix[0],
            "error": f"`codex queue` 超时 ({timeout_sec}s): {exc}",
        }
    except OSError as exc:
        return {
            "ok": False,
            "thread_id": thread_id,
            "command": cmd_prefix[0],
            "error": f"启动 `codex queue` 失败: {exc}",
        }

    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        detail = stderr or stdout or f"exit code {proc.returncode}"
        return {
            "ok": False,
            "thread_id": thread_id,
            "command": cmd_prefix[0],
            "returncode": proc.returncode,
            "stdout": stdout,
            "stderr": stderr,
            "error": detail,
        }

    return {
        "ok": True,
        "thread_id": thread_id,
        "command": cmd_prefix[0],
        "returncode": 0,
        "stdout": stdout,
        "stderr": stderr,
    }
