"""Safely configure Antigravity (mcp_config.json) and Codex (config.toml) for Agent Bus MCP."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tomllib
from datetime import datetime
from pathlib import Path


REPO_DIR = Path(__file__).resolve().parent.parent
SERVER_PY = REPO_DIR / "server.py"
BEGIN_MARKER = "# BEGIN agent-bus-mcp (managed)"
END_MARKER = "# END agent-bus-mcp (managed)"


def _backup_file(path: Path) -> Path | None:
    if not path.exists():
        return None
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.bak.{stamp}")
    shutil.copy2(path, backup)
    return backup


def build_antigravity_entry(
    *,
    mode: str,
    python_exe: str,
    server_script: Path,
    host: str,
    port: int,
) -> dict:
    if mode == "http":
        return {
            "url": f"http://{host}:{port}/mcp?role=antigravity",
        }
    return {
        "command": python_exe,
        "args": [str(server_script), "--stdio", "--default-role", "antigravity"],
    }


def build_codex_toml_block(
    *,
    server_name: str,
    mode: str,
    python_exe: str,
    server_script: Path,
    host: str,
    port: int,
    tool_timeout_sec: float = 1860.0,
) -> str:
    # Quote server_name if it contains hyphens/special chars
    table_key = f'"{server_name}"' if not re.fullmatch(r"[A-Za-z0-9_]+", server_name) else server_name
    if mode == "http":
        body = (
            f"[mcp_servers.{table_key}]\n"
            f'url = "http://{host}:{port}/mcp?role=codex"\n'
            f"startup_timeout_sec = 15.0\n"
            f"tool_timeout_sec = {tool_timeout_sec:.1f}\n"
        )
    else:
        py_lit = python_exe.replace("\\", "\\\\")
        srv_lit = str(server_script).replace("\\", "\\\\")
        body = (
            f"[mcp_servers.{table_key}]\n"
            f'command = "{py_lit}"\n'
            f'args = ["{srv_lit}", "--stdio", "--default-role", "codex"]\n'
            f"startup_timeout_sec = 15.0\n"
            f"tool_timeout_sec = {tool_timeout_sec:.1f}\n"
        )
    return f"{BEGIN_MARKER}\n{body}{END_MARKER}\n"


def update_antigravity_json(
    config_path: Path,
    *,
    server_name: str,
    entry: dict | None,
    dry_run: bool = False,
) -> tuple[str, Path | None]:
    data: dict = {}
    if config_path.exists():
        raw = config_path.read_text(encoding="utf-8-sig").strip()
        if raw:
            data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError(f"{config_path} 根节点必须是 JSON 对象。")

    servers = data.setdefault("mcpServers", {})
    if not isinstance(servers, dict):
        raise ValueError(f"{config_path} 中的 mcpServers 必须是对象。")

    if entry is None:
        servers.pop(server_name, None)
    else:
        servers[server_name] = entry

    rendered = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    json.loads(rendered)

    backup: Path | None = None
    if not dry_run:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        backup = _backup_file(config_path)
        config_path.write_text(rendered, encoding="utf-8")
    return rendered, backup


def update_codex_toml(
    config_path: Path,
    *,
    server_name: str,
    block: str | None,
    dry_run: bool = False,
) -> tuple[str, Path | None]:
    original = config_path.read_text(encoding="utf-8-sig") if config_path.exists() else ""

    # Remove previously managed block if present.
    pattern = re.compile(
        rf"(?ms)^\s*{re.escape(BEGIN_MARKER)}.*?^{re.escape(END_MARKER)}\s*\n?"
    )
    cleaned = pattern.sub("", original)

    # Also check for an unmanaged duplicate section header if installing.
    if block is not None:
        dup_pat = re.compile(
            rf'(?m)^\s*\[mcp_servers\.(?:{re.escape(server_name)}|"{re.escape(server_name)}")\]\s*$'
        )
        if dup_pat.search(cleaned):
            raise ValueError(
                f"{config_path} 中已存在手动配置的 [mcp_servers.{server_name}]，请先手动移除或更换 --server-name。"
            )
        sep = "" if (not cleaned or cleaned.endswith("\n\n")) else ("\n" if cleaned.endswith("\n") else "\n\n")
        rendered = cleaned + sep + block
    else:
        rendered = cleaned

    # Validate resulting TOML before touching the file on disk.
    tomllib.loads(rendered)

    backup: Path | None = None
    if not dry_run:
        config_path.parent.mkdir(parents=True, exist_ok=True)
        backup = _backup_file(config_path)
        config_path.write_text(rendered, encoding="utf-8")
    return rendered, backup


def discover_antigravity_configs(home: Path) -> list[Path]:
    primary = home / ".gemini" / "config" / "mcp_config.json"
    legacy = home / ".gemini" / "antigravity" / "mcp_config.json"
    targets = [primary]
    if legacy.exists():
        targets.append(legacy)
    return targets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Configure Antigravity & Codex MCP settings for Agent Bus.")
    parser.add_argument("--mode", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--server-name", default="agent-bus")
    parser.add_argument("--python-exe", default=sys.executable)
    parser.add_argument("--antigravity-config", type=str, default=None)
    parser.add_argument("--codex-config", type=str, default=None)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    args = parser.parse_args(argv)

    home = Path.home()
    agy_paths = (
        [Path(args.antigravity_config)]
        if args.antigravity_config
        else discover_antigravity_configs(home)
    )
    codex_path = Path(args.codex_config) if args.codex_config else (home / ".codex" / "config.toml")

    agy_entry = None if args.uninstall else build_antigravity_entry(
        mode=args.mode,
        python_exe=args.python_exe,
        server_script=SERVER_PY,
        host=args.host,
        port=args.port,
    )
    codex_block = None if args.uninstall else build_codex_toml_block(
        server_name=args.server_name,
        mode=args.mode,
        python_exe=args.python_exe,
        server_script=SERVER_PY,
        host=args.host,
        port=args.port,
    )

    action = "卸载" if args.uninstall else f"写入 ({args.mode} 模式)"
    prefix = "[DRY-RUN] " if args.dry_run else ""

    for ap in agy_paths:
        rendered, backup = update_antigravity_json(
            ap,
            server_name=args.server_name,
            entry=agy_entry,
            dry_run=args.dry_run,
        )
        print(f"{prefix}Antigravity 配置已{action}: {ap}")
        if backup:
            print(f"  已自动备份原文件: {backup}")
        if args.dry_run:
            print(rendered)

    rendered_toml, backup_toml = update_codex_toml(
        codex_path,
        server_name=args.server_name,
        block=codex_block,
        dry_run=args.dry_run,
    )
    print(f"{prefix}Codex 配置已{action}: {codex_path}")
    if backup_toml:
        print(f"  已自动备份原文件: {backup_toml}")
    if args.dry_run:
        print(rendered_toml)

    if not args.dry_run:
        print("\n✅ 完成！请重启或重载 VS Code / Antigravity 窗口（Developer: Reload Window）使 MCP 配置生效。")
        if args.mode == "http":
            print("💡 你选择了 http 模式，请记得先运行 scripts\\start_http_bus.ps1 启动本地服务。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
