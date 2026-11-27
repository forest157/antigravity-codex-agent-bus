"""MCP Streamable HTTP server (/mcp) + Live Monitor Web UI (/) and SSE API."""

from __future__ import annotations

import json
import sys
import threading
import time
import uuid
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .config import BusConfig, normalize_role
from .protocol import MCPHandler
from .store import BusStore
from .web_ui import HTML_PAGE


ALLOWED_ORIGIN_PREFIXES = (
    "http://127.0.0.1",
    "http://localhost",
    "https://127.0.0.1",
    "https://localhost",
    "vscode-webview://",
)


def _is_origin_allowed(origin: str | None) -> bool:
    if not origin or origin == "null":
        return True
    lower = origin.lower()
    return any(lower.startswith(prefix) for prefix in ALLOWED_ORIGIN_PREFIXES)


class _SessionRegistry:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._sessions: dict[str, dict[str, Any]] = {}

    def create(self, role: str | None = None, protocol_version: str = "2025-03-26") -> str:
        sid = uuid.uuid4().hex
        with self._lock:
            self._sessions[sid] = {
                "role": normalize_role(role),
                "protocol_version": protocol_version,
                "created_at": time.time(),
            }
        return sid

    def get_or_rehydrate(self, sid: str, role: str | None = None) -> dict[str, Any]:
        # Gracefully rehydrate sessions after server restart so IDE clients
        # do not get stuck in stale-session 404 loops.
        with self._lock:
            sess = self._sessions.get(sid)
            if sess is None:
                sess = {
                    "role": normalize_role(role),
                    "protocol_version": "2025-03-26",
                    "created_at": time.time(),
                }
                self._sessions[sid] = sess
            elif role:
                sess["role"] = normalize_role(role)
            return dict(sess)

    def delete(self, sid: str) -> bool:
        with self._lock:
            return self._sessions.pop(sid, None) is not None


class AgentBusHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        handler: MCPHandler,
        store: BusStore,
        config: BusConfig,
        *,
        enable_mcp: bool = True,
    ) -> None:
        self.mcp_handler = handler
        self.bus_store = store
        self.bus_config = config
        self.enable_mcp = enable_mcp
        self.sessions = _SessionRegistry()
        self.shutdown_event = threading.Event()
        super().__init__(server_address, _RequestHandler)

    def server_close(self) -> None:
        self.shutdown_event.set()
        super().server_close()


class _RequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: AgentBusHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Write concise server logs to stderr so stdout stays clean.
        sys.stderr.write(f"[agent-bus-http] {self.address_string()} - {format % args}\n")
        sys.stderr.flush()

    def _send_cors_headers(self) -> None:
        origin = self.headers.get("Origin")
        if origin and _is_origin_allowed(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        else:
            self.send_header("Access-Control-Allow-Origin", "http://127.0.0.1")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
        self.send_header(
            "Access-Control-Allow-Headers",
            "Content-Type, Accept, Mcp-Session-Id, MCP-Protocol-Version, X-Agent-Role",
        )
        self.send_header("Access-Control-Expose-Headers", "Mcp-Session-Id, MCP-Protocol-Version")

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _send_json(
        self,
        status: int,
        obj: Any,
        extra_headers: dict[str, str] | None = None,
    ) -> None:
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, data, "application/json; charset=utf-8", extra_headers)

    def _read_body(self) -> bytes:
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if "chunked" in te:
            chunks: list[bytes] = []
            while True:
                size_line = self.rfile.readline()
                if not size_line:
                    break
                size_str = size_line.split(b";", 1)[0].strip()
                size = int(size_str, 16)
                if size == 0:
                    # Consume trailing CRLF after 0-length chunk
                    self.rfile.readline()
                    break
                chunks.append(self.rfile.read(size))
                self.rfile.read(2)  # trailing CRLF
            return b"".join(chunks)

        length_str = self.headers.get("Content-Length")
        if not length_str:
            return b""
        try:
            length = int(length_str)
        except ValueError:
            return b""
        if length <= 0:
            return b""
        return self.rfile.read(length)

    def _extract_role_hint(self, parsed_url: Any) -> str | None:
        qs = parse_qs(parsed_url.query)
        q_role = qs.get("role", [None])[0]
        h_role = self.headers.get("X-Agent-Role")
        return normalize_role(q_role or h_role)

    def do_OPTIONS(self) -> None:  # noqa: N802
        self._send_bytes(HTTPStatus.NO_CONTENT, b"", "text/plain; charset=utf-8")

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if path in ("/", "/index.html"):
            self._send_bytes(HTTPStatus.OK, HTML_PAGE.encode("utf-8"), "text/html; charset=utf-8")
            return

        if path == "/health":
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "version": __version__,
                    "mcp_enabled": self.server.enable_mcp,
                    "db_path": str(self.server.bus_config.db_path),
                },
            )
            return

        if path == "/api/state":
            self._send_json(HTTPStatus.OK, self.server.bus_store.snapshot_all())
            return

        if path == "/api/events":
            self._handle_ui_sse()
            return

        if path in ("/mcp", "/mcp/"):
            if not self.server.enable_mcp:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "MCP endpoint disabled in ui-only mode"})
                return
            # Per MCP Streamable HTTP spec, returning 405 indicates server uses POST
            # request/response rather than an unsolicited GET SSE stream.
            self._send_json(
                HTTPStatus.METHOD_NOT_ALLOWED,
                {"error": "GET SSE stream is not offered on /mcp; send JSON-RPC over POST /mcp."},
                extra_headers={"Allow": "POST, DELETE, OPTIONS"},
            )
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {path}"})

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in ("/mcp", "/mcp/") and self.server.enable_mcp:
            sid = self.headers.get("Mcp-Session-Id")
            if sid:
                self.server.sessions.delete(sid)
            self._send_bytes(HTTPStatus.NO_CONTENT, b"", "text/plain; charset=utf-8")
            return
        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {parsed.path}"})

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path

        if not _is_origin_allowed(self.headers.get("Origin")):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "Origin not allowed"})
            return

        if path == "/api/send":
            self._handle_ui_send()
            return

        if path in ("/mcp", "/mcp/"):
            if not self.server.enable_mcp:
                self._send_json(HTTPStatus.NOT_FOUND, {"error": "MCP endpoint disabled in ui-only mode"})
                return
            self._handle_mcp_post(parsed)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": f"Not found: {path}"})

    def _handle_ui_send(self) -> None:
        raw = self._read_body()
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": f"Invalid JSON: {exc}"})
            return

        try:
            res = self.server.bus_store.send_message(
                project_dir=str(body.get("project_dir") or ""),
                sender=str(body.get("sender") or "user"),
                recipient=str(body.get("to") or "codex"),
                content=str(body.get("content") or ""),
                subject=str(body.get("subject") or ""),
                msg_type=str(body.get("msg_type") or "task"),
                priority=str(body.get("priority") or "normal"),
            )
            self._send_json(HTTPStatus.OK, res)
        except (ValueError, PermissionError) as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    def _handle_mcp_post(self, parsed_url: Any) -> None:
        raw = self._read_body()
        try:
            payload = json.loads(raw.decode("utf-8"))
        except Exception as exc:
            self._send_json(
                HTTPStatus.BAD_REQUEST,
                {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                },
            )
            return

        role_hint = self._extract_role_hint(parsed_url)
        incoming_sid = self.headers.get("Mcp-Session-Id")
        extra_headers: dict[str, str] = {}

        is_batch = isinstance(payload, list)
        items = payload if is_batch else [payload]

        session_role = role_hint
        if incoming_sid:
            sess = self.server.sessions.get_or_rehydrate(incoming_sid, role=role_hint)
            session_role = role_hint or sess.get("role")
            extra_headers["Mcp-Session-Id"] = incoming_sid

        responses: list[dict[str, Any]] = []
        negotiated_version = self.headers.get("MCP-Protocol-Version") or "2025-03-26"

        for item in items:
            if not isinstance(item, dict):
                responses.append(
                    {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32600, "message": "Invalid Request"},
                    }
                )
                continue

            resp = self.server.mcp_handler.handle_jsonrpc(
                item,
                role_override=session_role,
                cancel_event=self.server.shutdown_event,
            )
            if resp is not None:
                if item.get("method") == "initialize" and "result" in resp:
                    negotiated_version = str(resp["result"].get("protocolVersion") or negotiated_version)
                    sid = incoming_sid or self.server.sessions.create(
                        role=session_role,
                        protocol_version=negotiated_version,
                    )
                    extra_headers["Mcp-Session-Id"] = sid
                responses.append(resp)

        extra_headers["MCP-Protocol-Version"] = negotiated_version

        # Notification-only requests return 202 Accepted with empty body per MCP Streamable HTTP spec.
        if not responses:
            self._send_bytes(
                HTTPStatus.ACCEPTED,
                b"",
                "text/plain; charset=utf-8",
                extra_headers=extra_headers,
            )
            return

        out_payload: Any = responses if is_batch else responses[0]
        accept = (self.headers.get("Accept") or "").lower()
        wants_only_sse = "text/event-stream" in accept and "application/json" not in accept and "*/*" not in accept

        if wants_only_sse:
            sse_data = f"event: message\ndata: {json.dumps(out_payload, ensure_ascii=False)}\n\n".encode("utf-8")
            self._send_bytes(
                HTTPStatus.OK,
                sse_data,
                "text/event-stream; charset=utf-8",
                extra_headers=extra_headers,
            )
            return

        self._send_json(HTTPStatus.OK, out_payload, extra_headers=extra_headers)

    def _handle_ui_sse(self) -> None:
        self.close_connection = True
        self.send_response(HTTPStatus.OK)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()

        last_marker: tuple[int, float] | None = None
        last_ping = time.monotonic()

        try:
            while not self.server.shutdown_event.is_set():
                marker = self.server.bus_store.get_change_marker()
                if marker != last_marker:
                    snap = self.server.bus_store.snapshot_all()
                    payload = f"data: {json.dumps(snap, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(payload)
                    self.wfile.flush()
                    last_marker = marker
                    last_ping = time.monotonic()
                elif time.monotonic() - last_ping >= 15.0:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    last_ping = time.monotonic()

                with self.server.bus_store._cond:
                    self.server.bus_store._cond.wait(timeout=0.3)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            return


def create_http_server(
    handler: MCPHandler,
    store: BusStore,
    config: BusConfig,
    *,
    enable_mcp: bool = True,
) -> AgentBusHTTPServer:
    return AgentBusHTTPServer(
        (config.host, config.port),
        handler=handler,
        store=store,
        config=config,
        enable_mcp=enable_mcp,
    )
