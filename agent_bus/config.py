"""Configuration loading and project path canonicalization/allowlist enforcement."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


BASE_DIR = Path(__file__).resolve().parent.parent


def normalize_role(role: str | None) -> str | None:
    if role is None:
        return None
    cleaned = role.strip().lower()
    if not cleaned:
        return None
    aliases = {
        "agy": "antigravity",
        "gemini": "antigravity",
        "antigravity": "antigravity",
        "codex": "codex",
        "openai": "codex",
        "user": "user",
    }
    return aliases.get(cleaned, cleaned)


def default_peer_for(role: str | None) -> str | None:
    norm = normalize_role(role)
    if norm == "antigravity":
        return "codex"
    if norm == "codex":
        return "antigravity"
    return None


def _canonical_key(resolved_path: str) -> str:
    norm = os.path.normcase(resolved_path).replace("\\", "/")
    # Preserve drive root like "d:/" or "/"
    if len(norm) > 3 and norm.endswith("/"):
        norm = norm.rstrip("/")
    elif len(norm) > 1 and not (len(norm) == 3 and norm[1:3] == ":/") and norm.endswith("/"):
        norm = norm.rstrip("/")
    return norm


@dataclass
class BusConfig:
    base_dir: Path = field(default_factory=lambda: BASE_DIR)
    host: str = "127.0.0.1"
    port: int = 8765
    db_path: Path = field(default_factory=lambda: BASE_DIR / "data" / "agent_bus.db")
    log_dir: Path = field(default_factory=lambda: BASE_DIR / "data" / "logs")
    default_role: str | None = None
    require_existing_project_dir: bool = True
    allowed_projects: list[str] = field(default_factory=list)
    match_subdirectories: bool = False
    default_codex_delivery: str = "auto"
    multi_session_policy: str = "ask"
    codex_executable: str = ""
    codex_home: str = ""
    hud_dir: str = ""
    codex_push_timeout_sec: int = 30
    default_wait_timeout_sec: int = 180
    antigravity_wait_timeout_sec: int = 60
    codex_wait_timeout_sec: int = 300
    max_wait_timeout_sec: int = 1800
    poll_interval_sec: float = 0.15
    peer_stale_sec: int = 35
    config_file: Path | None = None

    @classmethod
    def load(
        cls,
        config_path: str | Path | None = None,
        *,
        host: str | None = None,
        port: int | None = None,
        db_path: str | Path | None = None,
        default_role: str | None = None,
        allowed_projects: Iterable[str] | None = None,
    ) -> "BusConfig":
        cfg_file = Path(config_path) if config_path else (BASE_DIR / "config.json")
        raw: dict = {}
        if cfg_file.exists():
            raw = json.loads(cfg_file.read_text(encoding="utf-8"))

        base = cfg_file.resolve().parent if cfg_file.exists() else BASE_DIR

        def resolve_rel(val: str | Path, default_rel: str) -> Path:
            p = Path(os.path.expandvars(os.path.expanduser(str(val or default_rel))))
            return p if p.is_absolute() else (base / p).resolve()

        env_db = os.environ.get("AGENT_BUS_DB")
        env_role = os.environ.get("AGENT_BUS_ROLE")
        env_allowed = os.environ.get("AGENT_BUS_ALLOWED_PROJECTS")

        resolved_db = resolve_rel(db_path or env_db or raw.get("db_path"), "data/agent_bus.db")
        if db_path or env_db:
            resolved_log = (resolved_db.parent / "logs").resolve()
        else:
            resolved_log = resolve_rel(raw.get("log_dir"), "data/logs")

        allow_list: list[str] = list(raw.get("allowed_projects") or [])
        if env_allowed:
            allow_list.extend([x.strip() for x in env_allowed.split(";") if x.strip()])
        if allowed_projects:
            allow_list.extend([x.strip() for x in allowed_projects if x and x.strip()])

        return cls(
            base_dir=base,
            host=host or os.environ.get("AGENT_BUS_HOST") or str(raw.get("host", "127.0.0.1")),
            port=int(port or os.environ.get("AGENT_BUS_PORT") or raw.get("port", 8765)),
            db_path=resolved_db,
            log_dir=resolved_log,
            default_role=normalize_role(default_role or env_role),
            require_existing_project_dir=bool(raw.get("require_existing_project_dir", True)),
            allowed_projects=allow_list,
            match_subdirectories=bool(raw.get("match_subdirectories", False)),
            default_codex_delivery=str(
                os.environ.get("AGENT_BUS_CODEX_DELIVERY") or raw.get("default_codex_delivery", "auto")
            ).strip().lower(),
            multi_session_policy=str(
                os.environ.get("AGENT_BUS_MULTI_SESSION") or raw.get("multi_session_policy", "ask")
            ).strip().lower(),
            codex_executable=str(
                os.environ.get("AGENT_BUS_CODEX_EXE") or raw.get("codex_executable", "")
            ).strip(),
            codex_home=str(
                os.environ.get("AGENT_BUS_CODEX_HOME") or raw.get("codex_home", "")
            ).strip(),
            hud_dir=str(
                os.environ.get("AGENT_BUS_HUD_DIR") or raw.get("hud_dir", "")
            ).strip(),
            codex_push_timeout_sec=max(5, int(raw.get("codex_push_timeout_sec", 30))),
            default_wait_timeout_sec=int(raw.get("default_wait_timeout_sec", 180)),
            antigravity_wait_timeout_sec=int(raw.get("antigravity_wait_timeout_sec", 60)),
            codex_wait_timeout_sec=int(raw.get("codex_wait_timeout_sec", 300)),
            max_wait_timeout_sec=int(raw.get("max_wait_timeout_sec", 1800)),
            poll_interval_sec=max(0.05, float(raw.get("poll_interval_sec", 0.15))),
            peer_stale_sec=max(10, int(raw.get("peer_stale_sec", 35))),
            config_file=cfg_file if cfg_file.exists() else None,
        )

    def default_timeout_for(self, role: str | None) -> int:
        norm = normalize_role(role)
        if norm == "antigravity":
            return min(self.antigravity_wait_timeout_sec, self.max_wait_timeout_sec)
        if norm == "codex":
            return min(self.codex_wait_timeout_sec, self.max_wait_timeout_sec)
        return min(self.default_wait_timeout_sec, self.max_wait_timeout_sec)

    def _allowed_canonical_keys(self) -> list[tuple[str, str]]:
        keys: list[tuple[str, str]] = []
        for entry in self.allowed_projects:
            cleaned = entry.strip().strip('"').strip("'")
            if not cleaned:
                continue
            resolved = os.path.realpath(os.path.abspath(os.path.expandvars(os.path.expanduser(cleaned))))
            keys.append((_canonical_key(resolved), resolved))
        return keys

    def canonicalize_project_dir(self, project_dir: str) -> tuple[str, str]:
        if not project_dir or not str(project_dir).strip():
            raise ValueError("`project_dir` 不能为空，必须传入目标项目的绝对路径。")

        cleaned = str(project_dir).strip().strip('"').strip("'")
        expanded = os.path.expandvars(os.path.expanduser(cleaned))
        if not os.path.isabs(expanded):
            raise ValueError(
                f"`project_dir` 必须是绝对路径，当前传入了相对路径: {project_dir!r}"
            )

        resolved = os.path.realpath(os.path.abspath(expanded))
        if self.require_existing_project_dir and not os.path.isdir(resolved):
            raise ValueError(
                f"指定的项目目录不存在或不是文件夹: {resolved}（原始输入: {project_dir!r}）"
            )

        key = _canonical_key(resolved)

        allowed = self._allowed_canonical_keys()
        if allowed:
            matched = False
            for allow_key, _ in allowed:
                if key == allow_key:
                    matched = True
                    break
                if self.match_subdirectories and key.startswith(allow_key.rstrip("/") + "/"):
                    matched = True
                    break
            if not matched:
                allowed_display = ", ".join(disp for _, disp in allowed)
                raise PermissionError(
                    f"项目路径 {resolved} 不在允许白名单内。当前白名单: [{allowed_display}]。"
                    f"如需放行，请在 config.json 的 allowed_projects 中添加该路径。"
                )

        return key, resolved
