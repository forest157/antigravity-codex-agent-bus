"""Comprehensive automated tests for Agent Bus MCP (Store, Multi-Process Stdio, Streamable HTTP, Cross-Transport, Web UI, Config Installer)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
import unittest
import urllib.error
import urllib.request
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from agent_bus.config import BusConfig
from agent_bus.http_transport import create_http_server
from agent_bus.protocol import MCPHandler
from agent_bus.store import BusStore
from scripts.configure_clients import (
    build_antigravity_entry,
    build_codex_toml_block,
    update_antigravity_json,
    update_codex_toml,
)


def _rpc_send(proc: subprocess.Popen[bytes], payload: dict) -> None:
    assert proc.stdin is not None
    raw = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
    proc.stdin.write(raw)
    proc.stdin.flush()


def _rpc_recv(proc: subprocess.Popen[bytes], timeout: float = 8.0) -> dict:
    assert proc.stdout is not None
    result: dict = {}
    err: list[BaseException] = []

    def reader() -> None:
        try:
            line = proc.stdout.readline()  # type: ignore[union-attr]
            if not line:
                err.append(EOFError("stdio EOF"))
                return
            result["data"] = json.loads(line.decode("utf-8"))
        except BaseException as exc:
            err.append(exc)

    th = threading.Thread(target=reader, daemon=True)
    th.start()
    th.join(timeout=timeout)
    if th.is_alive():
        raise TimeoutError(f"Timed out waiting for stdio JSON-RPC response after {timeout}s")
    if err:
        raise err[0]
    return result["data"]


class TestBusStoreAndIsolation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.proj_a = self.root / "ProjectAlpha"
        self.proj_b = self.root / "ProjectBeta"
        self.proj_a.mkdir()
        self.proj_b.mkdir()
        self.db_path = self.root / "bus" / "agent_bus.db"
        self.log_dir = self.root / "bus" / "logs"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_store(self, allowed_projects: list[str] | None = None) -> tuple[BusConfig, BusStore]:
        cfg = BusConfig(
            base_dir=self.root,
            db_path=self.db_path,
            log_dir=self.log_dir,
            allowed_projects=allowed_projects or [],
            poll_interval_sec=0.05,
        )
        return cfg, BusStore(cfg)

    def test_project_canonicalization_and_isolation(self) -> None:
        _, store = self._make_store()

        alt_path = str(self.proj_a).replace("\\", "/") + "/"
        if os.name == "nt":
            alt_path = alt_path.lower()

        sent = store.send_message(
            project_dir=alt_path,
            sender="antigravity",
            recipient="codex",
            subject="隔离测试",
            content="只在 Alpha 执行",
        )
        self.assertEqual(sent["message"]["id"], 1)
        self.assertEqual(sent["peer_presence"]["state"], "offline")

        beta = store.fetch_pending(project_dir=str(self.proj_b), role="codex")
        self.assertEqual(beta["messages"], [])

        alpha = store.fetch_pending(project_dir=str(self.proj_a), role="codex")
        self.assertEqual(len(alpha["messages"]), 1)
        self.assertEqual(alpha["messages"][0]["content"], "只在 Alpha 执行")
        self.assertEqual(alpha["messages"][0]["status"], "delivered")

        self.assertEqual(list(self.proj_a.iterdir()), [])
        self.assertEqual(list(self.proj_b.iterdir()), [])

        logs = list(self.log_dir.glob("bus_*.jsonl"))
        self.assertEqual(len(logs), 1)
        self.assertIn("只在 Alpha 执行", logs[0].read_text(encoding="utf-8"))

    def test_allowed_projects_whitelist_and_missing_dir(self) -> None:
        _, store = self._make_store(allowed_projects=[str(self.proj_a)])

        store.send_message(
            project_dir=str(self.proj_a),
            sender="antigravity",
            recipient="codex",
            content="ok",
        )

        with self.assertRaises(PermissionError):
            store.send_message(
                project_dir=str(self.proj_b),
                sender="antigravity",
                recipient="codex",
                content="blocked",
            )

        with self.assertRaises(ValueError):
            store.send_message(
                project_dir=str(self.root / "DoesNotExist"),
                sender="antigravity",
                recipient="codex",
                content="missing",
            )

        with self.assertRaises(ValueError):
            store.send_message(
                project_dir="relative/path",
                sender="antigravity",
                recipient="codex",
                content="bad",
            )


class TestMultiProcessStdioMCP(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.proj = self.root / "中文项目" / "solution"
        self.proj.mkdir(parents=True)
        self.db_path = self.root / "data" / "agent_bus.db"
        self.procs: list[subprocess.Popen[bytes]] = []

    def tearDown(self) -> None:
        for proc in self.procs:
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.wait(timeout=3)
            except Exception:
                proc.kill()
            for st in (proc.stdout, proc.stderr):
                if st:
                    try:
                        st.close()
                    except OSError:
                        pass
        self.tmp.cleanup()

    def _spawn_stdio(self, role: str) -> subprocess.Popen[bytes]:
        cmd = [
            sys.executable,
            str(REPO_ROOT / "server.py"),
            "--stdio",
            "--db",
            str(self.db_path),
            "--default-role",
            role,
        ]
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(REPO_ROOT),
        )
        self.procs.append(proc)
        return proc

    def test_two_stdio_processes_exchange_messages_via_shared_sqlite(self) -> None:
        agy = self._spawn_stdio("antigravity")
        cdx = self._spawn_stdio("codex")

        for idx, (proc, expected_role) in enumerate([(agy, "antigravity"), (cdx, "codex")], start=1):
            _rpc_send(
                proc,
                {
                    "jsonrpc": "2.0",
                    "id": idx,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": f"test-{expected_role}", "version": "1.0"},
                    },
                },
            )
            init_resp = _rpc_recv(proc)
            self.assertEqual(init_resp["result"]["protocolVersion"], "2025-03-26")
            self.assertIn("窗口可见性", init_resp["result"]["instructions"])
            _rpc_send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})

        _rpc_send(agy, {"jsonrpc": "2.0", "id": 10, "method": "tools/list", "params": {}})
        tools_resp = _rpc_recv(agy)
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        self.assertEqual(
            set(tool_names),
            {
                "send_message",
                "list_codex_sessions",
                "bind_codex_session",
                "unbind_codex_session",
                "wait_message",
                "check_inbox",
                "get_history",
                "update_status",
                "bus_status",
                "ack_message",
                "hud_control",
            },
        )

        # Codex enters wait_message in its separate OS process
        _rpc_send(
            cdx,
            {
                "jsonrpc": "2.0",
                "id": 20,
                "method": "tools/call",
                "params": {
                    "name": "wait_message",
                    "arguments": {"project_dir": str(self.proj), "timeout_sec": 10},
                },
            },
        )
        time.sleep(0.45)

        # Antigravity sends a task (omitting sender & to -> auto-inferred!)
        t0 = time.monotonic()
        _rpc_send(
            agy,
            {
                "jsonrpc": "2.0",
                "id": 30,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "subject": "实现灵敏度分析脚本",
                        "content": "请在 src/sensitivity.py 中添加参数扫描并输出 CSV。",
                    },
                },
            },
        )
        send_resp = _rpc_recv(agy)
        send_text = send_resp["result"]["content"][0]["text"]
        self.assertFalse(send_resp["result"]["isError"])
        self.assertIn("antigravity → codex", send_text)
        self.assertIn("实时唤醒", send_text)

        # Codex wakes up across process boundary and gets formatted visible banner
        wait_resp = _rpc_recv(cdx, timeout=5.0)
        self.assertLess(time.monotonic() - t0, 2.0)
        wait_text = wait_resp["result"]["content"][0]["text"]
        self.assertIn("实现灵敏度分析脚本", wait_text)
        self.assertIn("窗口可见性要求", wait_text)

        # Codex replies with artifacts
        _rpc_send(
            cdx,
            {
                "jsonrpc": "2.0",
                "id": 40,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "reply_to": 1,
                        "subject": "灵敏度分析完成",
                        "content": "已实现并运行通过，共生成 20 组结果。",
                        "artifacts": ["src/sensitivity.py"],
                    },
                },
            },
        )
        cdx_send = _rpc_recv(cdx)
        self.assertFalse(cdx_send["result"]["isError"])
        self.assertIn("codex → antigravity", cdx_send["result"]["content"][0]["text"])

        # Antigravity checks inbox non-blocking and sees Codex's reply
        _rpc_send(
            agy,
            {
                "jsonrpc": "2.0",
                "id": 50,
                "method": "tools/call",
                "params": {
                    "name": "check_inbox",
                    "arguments": {"project_dir": str(self.proj)},
                },
            },
        )
        inbox_resp = _rpc_recv(agy)
        inbox_text = inbox_resp["result"]["content"][0]["text"]
        self.assertIn("灵敏度分析完成", inbox_text)
        self.assertIn("src/sensitivity.py", inbox_text)
        self.assertIn("窗口可见性要求", inbox_text)

        # Test notifications/cancelled aborts an active wait_message promptly
        _rpc_send(
            cdx,
            {
                "jsonrpc": "2.0",
                "id": 60,
                "method": "tools/call",
                "params": {
                    "name": "wait_message",
                    "arguments": {"project_dir": str(self.proj), "timeout_sec": 30},
                },
            },
        )
        time.sleep(0.3)
        t_cancel = time.monotonic()
        _rpc_send(
            cdx,
            {
                "jsonrpc": "2.0",
                "method": "notifications/cancelled",
                "params": {"requestId": 60, "reason": "user stopped"},
            },
        )
        _rpc_send(cdx, {"jsonrpc": "2.0", "id": 61, "method": "ping"})
        r1 = _rpc_recv(cdx, timeout=3.0)
        r2 = _rpc_recv(cdx, timeout=3.0)
        self.assertEqual({r1["id"], r2["id"]}, {60, 61})
        self.assertLess(time.monotonic() - t_cancel, 2.0)


class TestStreamableHTTPAndWebUI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.proj = self.root / "demo_proj"
        self.proj.mkdir()
        self.cfg = BusConfig(
            base_dir=self.root,
            host="127.0.0.1",
            port=0,
            db_path=self.root / "data" / "agent_bus.db",
            log_dir=self.root / "data" / "logs",
            poll_interval_sec=0.05,
        )
        self.store = BusStore(self.cfg)
        self.handler = MCPHandler(self.store, self.cfg)
        self.httpd = create_http_server(self.handler, self.store, self.cfg, enable_mcp=True)
        self.port = self.httpd.server_address[1]
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _http_req(
        self,
        path: str,
        *,
        method: str = "GET",
        body: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, method=method)
        req.add_header("Accept", "application/json, text/event-stream")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in (headers or {}).items():
            req.add_header(k, v)
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=8) as resp:
                return resp.status, dict(resp.headers.items()), resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers.items()), exc.read()

    def test_streamable_http_mcp_and_web_ui(self) -> None:
        # 1. Health + Web UI HTML
        code, _, raw_health = self._http_req("/health")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw_health)["status"], "ok")

        code, _, raw_html = self._http_req("/")
        self.assertEqual(code, 200)
        self.assertIn("Agent Bus Live Monitor", raw_html.decode("utf-8"))

        # 2. Initialize Antigravity & Codex Streamable HTTP sessions
        code, hdrs_agy, _ = self._http_req(
            "/mcp?role=antigravity",
            method="POST",
            body={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "agy"}},
            },
        )
        self.assertEqual(code, 200)
        sid_agy = hdrs_agy.get("Mcp-Session-Id")
        self.assertTrue(sid_agy)

        # Notification returns 202 Accepted
        code, _, _ = self._http_req(
            "/mcp?role=antigravity",
            method="POST",
            headers={"Mcp-Session-Id": sid_agy or ""},
            body={"jsonrpc": "2.0", "method": "notifications/initialized"},
        )
        self.assertEqual(code, 202)

        code, hdrs_cdx, _ = self._http_req(
            "/mcp?role=codex",
            method="POST",
            body={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "codex"}},
            },
        )
        self.assertEqual(code, 200)
        sid_cdx = hdrs_cdx.get("Mcp-Session-Id")
        self.assertTrue(sid_cdx)

        # 3. Codex waits in background thread; Antigravity sends over HTTP; Codex wakes in < 1s!
        codex_result: dict = {}

        def codex_wait() -> None:
            c, _, body = self._http_req(
                "/mcp?role=codex",
                method="POST",
                headers={"Mcp-Session-Id": sid_cdx or ""},
                body={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {
                        "name": "wait_message",
                        "arguments": {"project_dir": str(self.proj), "timeout_sec": 10},
                    },
                },
            )
            codex_result["code"] = c
            codex_result["json"] = json.loads(body)

        th = threading.Thread(target=codex_wait, daemon=True)
        th.start()
        time.sleep(0.25)

        t0 = time.monotonic()
        code, _, raw_send = self._http_req(
            "/mcp?role=antigravity",
            method="POST",
            headers={"Mcp-Session-Id": sid_agy or ""},
            body={
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "subject": "HTTP 实时联调",
                        "content": "验证 Streamable HTTP 毫秒级唤醒",
                    },
                },
            },
        )
        self.assertEqual(code, 200)
        self.assertIn("实时唤醒", json.loads(raw_send)["result"]["content"][0]["text"])

        th.join(timeout=4.0)
        self.assertFalse(th.is_alive())
        self.assertLess(time.monotonic() - t0, 1.0)
        self.assertEqual(codex_result["code"], 200)
        self.assertIn("验证 Streamable HTTP 毫秒级唤醒", codex_result["json"]["result"]["content"][0]["text"])

        # 4. Unknown/stale Mcp-Session-Id gracefully rehydrates (never fails with 404)
        code, _, raw_rehydrate = self._http_req(
            "/mcp?role=antigravity",
            method="POST",
            headers={"Mcp-Session-Id": "stale-session-from-before-restart"},
            body={"jsonrpc": "2.0", "id": 99, "method": "ping"},
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw_rehydrate)["result"], {})

        # 5. Foreign Origin is rejected with 403
        code, _, _ = self._http_req(
            "/mcp",
            method="POST",
            headers={"Origin": "https://evil.example.com"},
            body={"jsonrpc": "2.0", "id": 98, "method": "ping"},
        )
        self.assertEqual(code, 403)

        # 6. SSE-only Accept header wraps JSON-RPC response in event: message
        code, hdrs_sse, raw_sse = self._http_req(
            "/mcp?role=antigravity",
            method="POST",
            headers={"Accept": "text/event-stream", "Mcp-Session-Id": sid_agy or ""},
            body={"jsonrpc": "2.0", "id": 100, "method": "ping"},
        )
        self.assertEqual(code, 200)
        self.assertIn("text/event-stream", hdrs_sse.get("Content-Type", ""))
        self.assertIn(b"event: message\ndata: ", raw_sse)

        # 7. GET /mcp -> 405, DELETE /mcp -> 204
        code, _, _ = self._http_req("/mcp", method="GET")
        self.assertEqual(code, 405)
        code, _, _ = self._http_req("/mcp", method="DELETE", headers={"Mcp-Session-Id": sid_agy or ""})
        self.assertEqual(code, 204)

        # 8. Web Monitor API /api/send & /api/state
        code, _, raw_api_send = self._http_req(
            "/api/send",
            method="POST",
            body={
                "project_dir": str(self.proj),
                "sender": "user",
                "to": "codex",
                "subject": "人工插话",
                "content": "加一个边界测试",
            },
        )
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw_api_send)["message"]["sender"], "user")

        code, _, raw_state = self._http_req("/api/state")
        self.assertEqual(code, 200)
        snap = json.loads(raw_state)
        self.assertEqual(len(snap["channels"]), 1)
        self.assertEqual(len(snap["messages"]), 2)


class TestClientConfigInstaller(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_install_update_and_uninstall_preserve_existing(self) -> None:
        agy_cfg = self.root / "mcp_config.json"
        agy_cfg.write_text('{"mcpServers": {"other": {"url": "http://localhost:9999/mcp"}}}\n', encoding="utf-8")

        cdx_cfg = self.root / "config.toml"
        cdx_cfg.write_text('model = "gpt-5"\n\n[mcp_servers.existing]\nurl = "http://example.com/mcp"\n', encoding="utf-8")

        # Install stdio
        entry = build_antigravity_entry(
            mode="stdio",
            python_exe=r"C:\Python313\python.exe",
            server_script=REPO_ROOT / "server.py",
            host="127.0.0.1",
            port=8765,
        )
        _, bak1 = update_antigravity_json(agy_cfg, server_name="agent-bus", entry=entry)
        self.assertIsNotNone(bak1)
        parsed = json.loads(agy_cfg.read_text(encoding="utf-8"))
        self.assertIn("other", parsed["mcpServers"])
        self.assertEqual(parsed["mcpServers"]["agent-bus"]["args"][-1], "antigravity")
        self.assertFalse(agy_cfg.read_bytes().startswith(b"\xef\xbb\xbf"))

        block = build_codex_toml_block(
            server_name="agent-bus",
            mode="stdio",
            python_exe=r"C:\Python313\python.exe",
            server_script=REPO_ROOT / "server.py",
            host="127.0.0.1",
            port=8765,
        )
        _, bak2 = update_codex_toml(cdx_cfg, server_name="agent-bus", block=block)
        self.assertIsNotNone(bak2)
        toml_text = cdx_cfg.read_text(encoding="utf-8")
        parsed_toml = tomllib.loads(toml_text)
        self.assertEqual(parsed_toml["mcp_servers"]["agent-bus"]["tool_timeout_sec"], 1860.0)
        self.assertIn("existing", parsed_toml["mcp_servers"])
        self.assertFalse(cdx_cfg.read_bytes().startswith(b"\xef\xbb\xbf"))

        # Re-install http replaces managed block cleanly without duplicating
        http_block = build_codex_toml_block(
            server_name="agent-bus",
            mode="http",
            python_exe=r"C:\Python313\python.exe",
            server_script=REPO_ROOT / "server.py",
            host="127.0.0.1",
            port=8765,
        )
        update_codex_toml(cdx_cfg, server_name="agent-bus", block=http_block)
        toml_text2 = cdx_cfg.read_text(encoding="utf-8")
        parsed_toml2 = tomllib.loads(toml_text2)
        self.assertEqual(toml_text2.count('[mcp_servers."agent-bus"]'), 1)
        self.assertEqual(parsed_toml2["mcp_servers"]["agent-bus"]["url"], "http://127.0.0.1:8765/mcp?role=codex")

        # Uninstall removes managed block while preserving existing config
        update_antigravity_json(agy_cfg, server_name="agent-bus", entry=None)
        update_codex_toml(cdx_cfg, server_name="agent-bus", block=None)
        self.assertNotIn("agent-bus", json.loads(agy_cfg.read_text(encoding="utf-8"))["mcpServers"])
        self.assertIn("other", json.loads(agy_cfg.read_text(encoding="utf-8"))["mcpServers"])
        final_toml = tomllib.loads(cdx_cfg.read_text(encoding="utf-8"))
        self.assertNotIn("agent-bus", final_toml["mcp_servers"])
        self.assertIn("existing", final_toml["mcp_servers"])


class TestCodexPushAndWaitReply(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.proj = self.root / "中文项目" / "solution"
        self.proj.mkdir(parents=True)
        self.other_proj = self.root / "OtherProj"
        self.other_proj.mkdir()
        self.codex_home = self.root / ".codex"
        self.sessions_dir = self.codex_home / "sessions" / "2026" / "11" / "27"
        self.sessions_dir.mkdir(parents=True)
        self.db_path = self.root / "data" / "bus.db"
        self.capture_file = self.root / "mock_codex_capture.json"

        # Create a real Node.js mock for `codex` CLI (exercising CreateProcessW UTF-8 multiline passing).
        self.mock_codex_js = self.root / "mock_codex.js"
        self.mock_codex_js.write_text(
            "const fs = require('fs');\n"
            f"fs.writeFileSync({json.dumps(str(self.capture_file))}, JSON.stringify(process.argv.slice(2)), 'utf8');\n"
            "console.log('Queued message successfully');\n",
            encoding="utf-8",
        )

        # Write two rollout JSONL files: one for self.proj, one subagent (ignored), one for other_proj.
        self.tid_main = "01a21d4b-9043-7d42-8748-0b5fbfc8f5c1"
        self.tid_sub = "01a21d4b-9043-7d42-8748-0b5fbfc8f5c2"
        self.tid_other = "01a21d4b-9043-7d42-8748-0b5fbfc8f5c3"

        def write_rollout(fname: str, sid: str, cwd: Path, source: str, user_msg: str) -> Path:
            fp = self.sessions_dir / fname
            lines = [
                json.dumps(
                    {
                        "timestamp": "2026-11-27T22:00:00Z",
                        "type": "session_meta",
                        "payload": {"id": sid, "cwd": str(cwd), "source": source},
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "timestamp": "2026-11-27T22:00:01Z",
                        "type": "event_msg",
                        "payload": {"type": "user_message", "message": user_msg},
                    },
                    ensure_ascii=False,
                ),
            ]
            fp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            return fp

        write_rollout(f"rollout-2026-11-27T22-00-00-{self.tid_other}.jsonl", self.tid_other, self.other_proj, "vscode", "其他项目")
        write_rollout(f"rollout-2026-11-27T22-01-00-{self.tid_main}.jsonl", self.tid_main, self.proj, "vscode", "帮我写数学建模脚本")
        write_rollout(f"rollout-2026-11-27T22-02-00-{self.tid_sub}.jsonl", self.tid_sub, self.proj, "subagent", "子代理内部任务")

        self.cfg = BusConfig(
            base_dir=self.root,
            db_path=self.db_path,
            log_dir=self.root / "data" / "logs",
            default_role="antigravity",
            codex_home=str(self.codex_home),
            codex_executable=str(self.mock_codex_js),
            default_codex_delivery="auto",
            poll_interval_sec=0.05,
        )
        self.store = BusStore(self.cfg)
        self.handler = MCPHandler(self.store, self.cfg)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_auto_discovery_bind_and_codex_queue_push(self) -> None:
        # 1. list_codex_sessions filters to self.proj and skips subagent
        list_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "list_codex_sessions", "arguments": {"project_dir": str(self.proj)}},
            }
        )
        assert list_resp is not None
        list_text = list_resp["result"]["content"][0]["text"]
        self.assertIn(self.tid_main, list_text)
        self.assertNotIn(self.tid_sub, list_text)
        self.assertNotIn(self.tid_other, list_text)

        # 2. send_message (delivery="auto") pushes via mock codex queue preserving multiline UTF-8 & quotes
        multiline_content = '第一行：实现 `model.py`\n第二行：检查 "误差 < 1%" & 100% 通过！'
        send_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "subject": "零轮询推送测试",
                        "content": multiline_content,
                    },
                },
            }
        )
        assert send_resp is not None
        self.assertFalse(send_resp["result"]["isError"])
        self.assertIn("codex queue", send_resp["result"]["content"][0]["text"])
        self.assertIn(self.tid_main, send_resp["result"]["content"][0]["text"])

        captured = json.loads(self.capture_file.read_text(encoding="utf-8"))
        self.assertEqual(captured[:3], ["queue", "--thread", self.tid_main])
        self.assertEqual(captured[3], "--message")
        self.assertIn(multiline_content, captured[4])

        # Message must already be marked delivered so Codex doesn't double-process it later
        inbox_after = self.store.fetch_pending(project_dir=str(self.proj), role="codex", mark_read=False)
        self.assertEqual(inbox_after["messages"], [])

        # 3. bind_codex_session pins a custom thread UUID and bus_status displays it
        custom_tid = "11111111-2222-3333-4444-555555555555"
        bind_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "bind_codex_session",
                    "arguments": {"project_dir": str(self.proj), "thread_id": custom_tid, "label": "右侧主窗"},
                },
            }
        )
        assert bind_resp is not None
        self.assertIn(custom_tid, bind_resp["result"]["content"][0]["text"])

        status_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {"name": "bus_status", "arguments": {"project_dir": str(self.proj)}},
            }
        )
        assert status_resp is not None
        self.assertIn(custom_tid, status_resp["result"]["content"][0]["text"])

        # 3b. unbind_codex_session restores automatic discovery
        unbind_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 45,
                "method": "tools/call",
                "params": {"name": "unbind_codex_session", "arguments": {"project_dir": str(self.proj)}},
            }
        )
        assert unbind_resp is not None
        self.assertIn("已解除", unbind_resp["result"]["content"][0]["text"])
        self.assertIsNone(self.store.get_session_binding(str(self.proj), "codex"))

        # 4. delivery="inbox" bypasses push completely
        self.capture_file.unlink()
        inbox_only = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "content": "仅写收件箱",
                        "delivery": "inbox",
                    },
                },
            }
        )
        assert inbox_only is not None
        self.assertFalse(self.capture_file.exists())

    def test_multi_session_asks_with_titles_then_binds(self) -> None:
        # Add a second interactive Codex session in the exact same project directory!
        tid_second = "01a21d4b-9043-7d42-8748-0b5fbfc8f5c9"
        fp2 = self.sessions_dir / f"rollout-2026-11-27T22-05-00-{tid_second}.jsonl"
        lines = [
            json.dumps(
                {
                    "timestamp": "2026-11-27T22:05:00Z",
                    "type": "session_meta",
                    "payload": {"id": tid_second, "cwd": str(self.proj), "source": "vscode"},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "timestamp": "2026-11-27T22:05:01Z",
                    "type": "response_item",
                    "payload": {"role": "user", "content": [{"text": "<environment_context>skip me</environment_context>"}]},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "timestamp": "2026-11-27T22:05:02Z",
                    "type": "event_msg",
                    "payload": {"type": "user_message", "message": "重构前端悬浮窗动画"},
                },
                ensure_ascii=False,
            ),
        ]
        fp2.write_text("\n".join(lines) + "\n", encoding="utf-8")

        # 1. Without a binding, send_message MUST pause with NEEDS_SESSION_CHOICE and show both titles
        ask_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 101,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "subject": "测试多会话防迷路",
                        "content": "不要发错对话",
                    },
                },
            }
        )
        assert ask_resp is not None
        ask_text = ask_resp["result"]["content"][0]["text"]
        self.assertIn("NEEDS_SESSION_CHOICE", ask_text)
        self.assertIn("帮我写数学建模脚本", ask_text)
        self.assertIn("重构前端悬浮窗动画", ask_text)
        self.assertNotIn("skip me", ask_text)
        # Must NOT have pushed or written a junk message to SQLite!
        self.assertFalse(self.capture_file.exists())
        self.assertEqual(self.store.get_history(str(self.proj))["messages"], [])

        # 2. User selects tid_second -> send_message pushes to tid_second AND auto-binds it
        push_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 102,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "subject": "选定第二个对话",
                        "content": "请开始重构",
                        "codex_thread_id": tid_second,
                    },
                },
            }
        )
        assert push_resp is not None
        self.assertIn(tid_second, push_resp["result"]["content"][0]["text"])
        captured = json.loads(self.capture_file.read_text(encoding="utf-8"))
        self.assertEqual(captured[:3], ["queue", "--thread", tid_second])

        # 3. Subsequent send_message without codex_thread_id goes straight to bound tid_second without asking!
        self.capture_file.unlink()
        next_resp = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 103,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {
                        "project_dir": str(self.proj),
                        "content": "继续第二步",
                    },
                },
            }
        )
        assert next_resp is not None
        self.assertNotIn("NEEDS_SESSION_CHOICE", next_resp["result"]["content"][0]["text"])
        captured2 = json.loads(self.capture_file.read_text(encoding="utf-8"))
        self.assertEqual(captured2[:3], ["queue", "--thread", tid_second])

        # 4. Unbinding causes send_message to ask again on the next multi-session send
        self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 104,
                "method": "tools/call",
                "params": {"name": "unbind_codex_session", "arguments": {"project_dir": str(self.proj)}},
            }
        )
        self.capture_file.unlink()
        ask_again = self.handler.handle_jsonrpc(
            {
                "jsonrpc": "2.0",
                "id": 105,
                "method": "tools/call",
                "params": {
                    "name": "send_message",
                    "arguments": {"project_dir": str(self.proj), "content": "解绑后再次发送"},
                },
            }
        )
        assert ask_again is not None
        self.assertIn("NEEDS_SESSION_CHOICE", ask_again["result"]["content"][0]["text"])
        self.assertFalse(self.capture_file.exists())

    def test_cli_wait_reply_wakes_on_codex_result(self) -> None:
        # Start `python server.py --wait-reply` as a real subprocess waiting for Codex reply
        proc = subprocess.Popen(
            [
                sys.executable,
                str(REPO_ROOT / "server.py"),
                "--wait-reply",
                "--db",
                str(self.db_path),
                "--project",
                str(self.proj),
                "--role",
                "antigravity",
                "--after-id",
                "0",
                "--timeout",
                "10",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=str(REPO_ROOT),
        )
        try:
            time.sleep(0.35)
            # Codex sends result back to antigravity
            self.store.send_message(
                project_dir=str(self.proj),
                sender="codex",
                recipient="antigravity",
                msg_type="result",
                subject="长任务完成",
                content="训练脚本运行完成，RMSE=0.042。",
                artifacts=["train.py"],
            )
            out, err = proc.communicate(timeout=5.0)
            self.assertEqual(proc.returncode, 0, msg=err.decode("utf-8", errors="replace"))
            text = out.decode("utf-8", errors="replace")
            self.assertIn("长任务完成", text)
            self.assertIn("RMSE=0.042", text)
            self.assertIn("train.py", text)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=2)

    def test_hud_control_status_and_non_interactive_desktop_guard(self) -> None:
        from unittest.mock import patch

        # Create a fake installed HUD directory in temp root
        hud_root = self.root / "agent-bus-hud"
        (hud_root / "hud_prototype").mkdir(parents=True)
        (hud_root / "hud_prototype" / "main.py").write_text("# stub\n", encoding="utf-8")
        self.cfg.hud_dir = str(hud_root)

        with (
            patch("agent_bus.hud_control.get_current_desktop_name", return_value="exebox-hidden"),
            patch("agent_bus.hud_control.find_hud_window", return_value=(0, False)),
        ):
            st_resp = self.handler.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 201,
                    "method": "tools/call",
                    "params": {"name": "hud_control", "arguments": {"action": "status"}},
                }
            )
            assert st_resp is not None
            self.assertFalse(st_resp["result"]["isError"])
            self.assertIn("exebox-hidden", st_resp["result"]["content"][0]["text"])

            # Start on a non-interactive desktop must refuse gracefully instead of spawning a hidden ghost window!
            start_resp = self.handler.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 202,
                    "method": "tools/call",
                    "params": {"name": "hud_control", "arguments": {"action": "start"}},
                }
            )
            assert start_resp is not None
            self.assertIn("非交互桌面", start_resp["result"]["content"][0]["text"])

            stop_resp = self.handler.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 203,
                    "method": "tools/call",
                    "params": {"name": "hud_control", "arguments": {"action": "stop"}},
                }
            )
            assert stop_resp is not None
            self.assertIn("未运行", stop_resp["result"]["content"][0]["text"])

        # Interactive desktop start prefers explorer_shell detach so IDE/MCP restarts never kill the HUD.
        with (
            patch("agent_bus.hud_control.os.name", "nt"),
            patch("agent_bus.hud_control.get_current_desktop_name", return_value="Default"),
            patch("agent_bus.hud_control.resolve_hud_python", return_value="pythonw.exe"),
            patch("agent_bus.hud_control._spawn_via_explorer_shell", return_value=True) as mock_exp,
            patch("agent_bus.hud_control.find_hud_window", side_effect=[(0, False), (12345, True), (12345, True)]),
            patch("agent_bus.hud_control.get_window_pid", return_value=42420),
            patch("agent_bus.hud_control.is_pid_alive", return_value=True),
        ):
            ok_resp = self.handler.handle_jsonrpc(
                {
                    "jsonrpc": "2.0",
                    "id": 204,
                    "method": "tools/call",
                    "params": {"name": "hud_control", "arguments": {"action": "start"}},
                }
            )
            assert ok_resp is not None
            self.assertFalse(ok_resp["result"]["isError"])
            txt = ok_resp["result"]["content"][0]["text"]
            self.assertIn("explorer_shell", txt)
            self.assertIn("42420", txt)
            mock_exp.assert_called_once()


if __name__ == "__main__":
    unittest.main()
