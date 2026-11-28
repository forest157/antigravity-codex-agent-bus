"""Main CLI entrypoint for Antigravity <-> Codex local Agent Bus MCP."""

from __future__ import annotations

import argparse
import os
import signal
import sys
import threading
from pathlib import Path

from agent_bus import __version__
from agent_bus.config import BusConfig
from agent_bus.http_transport import create_http_server
from agent_bus.protocol import MCPHandler, _format_received_messages
from agent_bus.stdio_transport import run_stdio_server
from agent_bus.store import BusStore


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Local Agent Bus MCP for Antigravity <-> Codex sidebar collaboration."
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--stdio",
        action="store_true",
        help="Run as zero-daemon MCP stdio server (shares SQLite WAL DB across processes).",
    )
    mode.add_argument(
        "--http",
        action="store_true",
        help="Run as shared local Streamable HTTP MCP server + Live Monitor Web UI (default).",
    )
    mode.add_argument(
        "--ui-only",
        action="store_true",
        help="Run only the Live Monitor Web UI (reads the same shared SQLite WAL DB).",
    )
    mode.add_argument(
        "--wait-reply",
        action="store_true",
        help="Block (0 LLM tokens) until a reply arrives for --project/--role, print it, and exit.",
    )

    parser.add_argument("--config", type=str, default=None, help="Path to config.json.")
    parser.add_argument("--host", type=str, default=None, help="Bind host for HTTP mode (default: 127.0.0.1).")
    parser.add_argument("--port", type=int, default=None, help="Bind port for HTTP mode (default: 8765).")
    parser.add_argument("--db", type=str, default=None, help="Override SQLite database file path.")
    parser.add_argument(
        "--default-role",
        type=str,
        default=None,
        help="Default role for this MCP connection ('antigravity' or 'codex').",
    )
    parser.add_argument(
        "--allow-project",
        action="append",
        default=None,
        help="Restrict bus to specific project directory (can be repeated).",
    )
    parser.add_argument(
        "--pid-file",
        type=str,
        default=None,
        help="Optional PID file path for background HTTP process management.",
    )
    # Options for --wait-reply mode
    parser.add_argument("--project", type=str, default=None, help="Target project_dir for --wait-reply.")
    parser.add_argument("--role", type=str, default="antigravity", help="Recipient role for --wait-reply.")
    parser.add_argument("--after-id", type=int, default=0, help="Wait only for messages with id > after-id.")
    parser.add_argument("--timeout", type=int, default=1800, help="Timeout seconds for --wait-reply (default 1800).")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    config = BusConfig.load(
        args.config,
        host=args.host,
        port=args.port,
        db_path=args.db,
        default_role=args.default_role,
        allowed_projects=args.allow_project,
    )
    store = BusStore(config)
    handler = MCPHandler(store, config)

    if args.stdio:
        run_stdio_server(handler)
        return 0

    if args.wait_reply:
        if not args.project:
            sys.stderr.write("Error: --wait-reply requires --project <project_dir>\n")
            return 1
        # Allow longer wait windows explicitly in CLI background wakeup mode.
        config.max_wait_timeout_sec = max(config.max_wait_timeout_sec, int(args.timeout))
        cancel_event = threading.Event()

        def _cancel_wait(_signum: int, _frame: object) -> None:
            cancel_event.set()

        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is not None:
                try:
                    signal.signal(sig, _cancel_wait)
                except (ValueError, OSError):
                    pass

        try:
            res = store.wait_message(
                project_dir=args.project,
                role=args.role,
                timeout_sec=int(args.timeout),
                limit=10,
                after_id=int(args.after_id),
                cancel_event=cancel_event,
            )
        except KeyboardInterrupt:
            store.update_presence(args.project, args.role, "idle", "监听已取消")
            return 130
        if res.get("cancelled"):
            return 130
        if res["messages"]:
            out = _format_received_messages(
                res["messages"],
                res["project_dir"],
                res["role"],
                res["remaining_pending"],
            )
            sys.stdout.buffer.write((out + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()
            return 0
        msg = f"⏳ 等待回复超时 ({res['waited_sec']}s)，暂未收到来自对方的回执。\n"
        sys.stdout.buffer.write(msg.encode("utf-8"))
        sys.stdout.buffer.flush()
        return 2

    enable_mcp = not args.ui_only
    httpd = create_http_server(handler, store, config, enable_mcp=enable_mcp)
    pid_path = Path(args.pid_file) if args.pid_file else None
    if pid_path:
        pid_path.parent.mkdir(parents=True, exist_ok=True)
        pid_path.write_text(str(os.getpid()), encoding="utf-8")

    def _shutdown(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _shutdown)
    except (ValueError, OSError):
        pass

    base_url = f"http://{config.host}:{config.port}"
    sys.stderr.write(
        f"Agent Bus MCP v{__version__} started\n"
        f"  Live Monitor UI : {base_url}/\n"
        + (
            f"  MCP (Antigravity): {base_url}/mcp?role=antigravity\n"
            f"  MCP (Codex)      : {base_url}/mcp?role=codex\n"
            if enable_mcp
            else "  Mode             : ui-only (reads shared SQLite DB)\n"
        )
        + f"  SQLite DB        : {config.db_path}\n"
    )
    sys.stderr.flush()

    try:
        httpd.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        if pid_path and pid_path.exists():
            try:
                pid_path.unlink()
            except OSError:
                pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
