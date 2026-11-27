"""Windows-safe binary UTF-8 MCP Stdio transport with concurrent cancellation support."""

from __future__ import annotations

import json
import sys
import threading
from typing import Any

from .protocol import MCPHandler


def run_stdio_server(handler: MCPHandler) -> None:
    """Serve MCP JSON-RPC 2.0 over newline-delimited UTF-8 stdin/stdout."""
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    write_lock = threading.Lock()
    active_lock = threading.Lock()
    active_cancels: dict[Any, threading.Event] = {}
    threads: list[threading.Thread] = []

    def send_json(obj: dict[str, Any]) -> None:
        raw = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with write_lock:
            stdout.write(raw)
            stdout.flush()

    def process_message(msg: dict[str, Any]) -> None:
        method = msg.get("method")
        if method == "notifications/cancelled":
            params = msg.get("params") or {}
            req_id = params.get("requestId")
            with active_lock:
                ev = active_cancels.get(req_id)
                if ev is not None:
                    ev.set()
            return

        req_id = msg.get("id")
        has_id = "id" in msg
        cancel_ev = threading.Event()
        if has_id:
            with active_lock:
                active_cancels[req_id] = cancel_ev

        try:
            resp = handler.handle_jsonrpc(msg, cancel_event=cancel_ev)
            if resp is not None:
                send_json(resp)
        except Exception as exc:  # pragma: no cover - defensive fallback
            if has_id:
                send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32603, "message": f"Unhandled server error: {exc}"},
                    }
                )
        finally:
            if has_id:
                with active_lock:
                    active_cancels.pop(req_id, None)

    try:
        while True:
            raw_line = stdin.readline()
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line:
                continue

            try:
                parsed = json.loads(line)
            except json.JSONDecodeError as exc:
                send_json(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": f"Parse error: {exc}"},
                    }
                )
                continue

            items = parsed if isinstance(parsed, list) else [parsed]
            for item in items:
                if not isinstance(item, dict):
                    send_json(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32600, "message": "Invalid Request"},
                        }
                    )
                    continue
                t = threading.Thread(target=process_message, args=(item,), daemon=True)
                t.start()
                threads.append(t)
                # Periodically prune finished threads to avoid unbounded list growth.
                if len(threads) > 64:
                    threads[:] = [th for th in threads if th.is_alive()]
    finally:
        with active_lock:
            for ev in active_cancels.values():
                ev.set()
        for th in threads:
            if th.is_alive():
                th.join(timeout=0.5)
