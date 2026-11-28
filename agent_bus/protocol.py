"""MCP JSON-RPC 2.0 protocol handler and tool definitions for Agent Bus."""

from __future__ import annotations

import json
import threading
from typing import Any

from . import __version__
from .codex_push import (
    discover_codex_sessions,
    format_codex_push_message,
    push_to_codex_queue,
)
from .config import BusConfig, default_peer_for, normalize_role
from .hud_control import hud_start, hud_status, hud_stop
from .store import BusStore


SUPPORTED_PROTOCOL_VERSIONS = [
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
]

SERVER_INSTRUCTIONS = (
    "你已接入本地 Agent Bus MCP，用于同一 VS Code / Antigravity 窗口内 Antigravity 与 Codex 侧边栏的透明协作。\n"
    "必须遵守以下 4 条规则：\n"
    "1. 【零浪费 Push 优先】Antigravity 向 Codex 发送消息时，默认自动通过官方 `codex queue` 直接推送到该项目对应的 Codex 侧边栏会话，"
    "平时双方完全静默、无需挂起轮询、0 token 浪费。Codex 完成任务并用 send_message 回传结果后应直接结束本轮，不要死循环空等。\n"
    "2. 【窗口可见性】每次收到对方消息（无论是通过 codex queue 推送、check_inbox 还是 wait_message），都必须第一时间在自己的侧边栏聊天窗口中"
    "清晰向用户展示：发送方、项目路径、消息编号/主题以及核心内容，然后再执行或验收；发送消息时也应向用户展示发送摘要。\n"
    "3. 【严格项目隔离】每次调用都必须传入当前目标项目的绝对路径作为 project_dir，切勿在非指定项目目录执行修改。\n"
    "4. 【长任务不傻等】Antigravity 派单给 Codex 后：若预计为长耗时任务，发完后应直接结束本轮（等用户敲“验收”时用 check_inbox 瞬时取件），"
    "或按用户要求用后台 `server.py --wait-reply` 实现零 token 自动唤醒，绝不要短超时反复轮询。"
)


def _format_received_messages(
    messages: list[dict[str, Any]],
    project_dir: str,
    role: str,
    remaining_pending: int,
) -> str:
    blocks: list[str] = []
    for msg in messages:
        artifacts_text = (
            "\n关联文件: " + ", ".join(msg["artifacts"])
            if msg.get("artifacts")
            else ""
        )
        task_text = f" | 任务ID: {msg['task_id']}" if msg.get("task_id") else ""
        reply_text = f" | 回复消息: #{msg['reply_to']}" if msg.get("reply_to") else ""
        blocks.append(
            "========================================\n"
            f"📩 收到来自 [{msg['sender'].upper()}] 的消息 (#{msg['id']})\n"
            f"接收方: {msg['recipient']} | 类型: {msg['msg_type']} | 优先级: {msg['priority']}{task_text}{reply_text}\n"
            f"项目路径: {msg['project_dir']}\n"
            f"发送时间: {msg['created_at']}\n"
            f"主题: {msg['subject']}{artifacts_text}\n"
            "----------------------------------------\n"
            f"{msg['content']}\n"
            "========================================"
        )

    footer = (
        f"\n当前角色: {role} | 项目: {project_dir} | 收件箱剩余未读: {remaining_pending}\n\n"
        "[窗口可见性要求 - 必须遵守]\n"
        "1. 请立即在你的侧边栏回复窗口中向用户完整告知以上收到的消息（发送方、项目路径、主题与内容），让用户清楚看见双方交流了什么。\n"
        "2. 请确保所有代码读写与命令均严格限定在项目路径内，并像响应用户亲自下达的指令一样公开执行过程。\n"
        "3. 执行完成后，请调用 `send_message` 将执行结果、变更文件清单和验证输出回传给对方。"
    )
    return "\n\n".join(blocks) + footer


def _format_peer_hint(recipient: str, peer: dict[str, Any]) -> str:
    state = peer.get("state", "offline")
    detail = peer.get("detail", "")
    if state == "waiting":
        return f"🟢 对方 [{recipient}] 正在待命监听中，已实时唤醒！"
    if state == "working":
        return f"🟡 对方 [{recipient}] 正在执行中（{detail}），消息已入队，对方本轮结束后会自动读取。"
    if state == "idle":
        return (
            f"🟠 对方 [{recipient}] 当前处于空闲状态（{detail}）。消息已安全保存在收件箱中，"
            f"若对方尚未重新挂起监听，可提醒用户在 [{recipient}] 侧边栏发一句“继续待命”或查看收件箱。"
        )
    return (
        f"⚠️ 对方 [{recipient}] 当前尚未在线监听！消息已安全保存在收件箱中不会丢失；"
        f"请提醒用户在右侧 [{recipient}] 侧边栏发一句待命指令即可立即收到。"
    )


def build_tools_schema(default_role: str | None = None) -> list[dict[str, Any]]:
    role_hint = (
        f"（当前连接默认角色: {default_role}，可省略自动填充）"
        if default_role
        else "（例如 'antigravity' 或 'codex'）"
    )
    return [
        {
            "name": "send_message",
            "description": (
                "向同一 VS Code 窗口内的另一侧边栏 Agent（Antigravity 或 Codex）发送结构化消息。"
                "严格按 project_dir 隔离频道，并返回对方当前是否在线待命。发送后请向用户展示发送摘要。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "目标项目的绝对目录路径（严格按此目录隔离频道）。",
                    },
                    "content": {
                        "type": "string",
                        "description": "消息正文（如设计思路、具体编码要求、验收标准，或执行结果汇报）。",
                    },
                    "subject": {
                        "type": "string",
                        "description": "消息简短主题（可选，默认取正文首行）。",
                    },
                    "to": {
                        "type": "string",
                        "description": f"接收方角色（'codex' 或 'antigravity'）。{role_hint}",
                    },
                    "sender": {
                        "type": "string",
                        "description": f"发送方角色（'antigravity' 或 'codex'）。{role_hint}",
                    },
                    "msg_type": {
                        "type": "string",
                        "enum": ["task", "result", "question", "answer", "feedback", "status"],
                        "description": "消息类型：task(派单)、result(回执)、question(提问)、answer(答复)、feedback(验收意见)、status(进度)。",
                    },
                    "priority": {
                        "type": "string",
                        "enum": ["normal", "high", "urgent"],
                        "description": "优先级，默认 normal。",
                    },
                    "reply_to": {
                        "type": "integer",
                        "description": "回复的目标消息 ID（可选）。",
                    },
                    "task_id": {
                        "type": "string",
                        "description": "关联任务编号（可选，派单时会自动生成）。",
                    },
                    "artifacts": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "相关或已修改的文件路径清单（可选）。",
                    },
                    "delivery": {
                        "type": "string",
                        "enum": ["auto", "push", "inbox"],
                        "description": (
                            "投递方式（发给 codex 时生效，默认 auto）："
                            "auto=若对方未在 wait_message 待命则自动通过官方 `codex queue` 直接推送到右侧 Codex 侧边栏（零轮询）；"
                            "push=强制立即通过 `codex queue` 推送；inbox=仅写入共享收件箱。"
                        ),
                    },
                    "codex_thread_id": {
                        "type": "string",
                        "description": "可选。显式指定要推送的目标 Codex 会话 UUID（传入后会自动绑定到当前 project_dir）。",
                    },
                    "on_multiple_sessions": {
                        "type": "string",
                        "enum": ["ask", "latest"],
                        "description": (
                            "当同项目下检测到 ≥2 个未绑定的 Codex 对话时的策略（默认 ask）："
                            "ask=暂停推送并返回所有候选对话的标题与 UUID，让用户选择后再推送；"
                            "latest=直接推送到最近活跃的那个对话。"
                        ),
                    },
                },
                "required": ["project_dir", "content"],
            },
        },
        {
            "name": "list_codex_sessions",
            "description": (
                "扫描本机 ~/.codex/sessions/ 列出最近活跃的 Codex 会话（可按 project_dir 过滤），"
                "用于查看或选择 Push 推送目标的 Codex 侧边栏会话 UUID。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "可选。仅列出匹配该目标项目目录的 Codex 会话。",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 30,
                        "description": "最多返回多少条会话，默认 10。",
                    },
                },
            },
        },
        {
            "name": "bind_codex_session",
            "description": (
                "将某个具体的 Codex 侧边栏会话 UUID 绑定到指定 project_dir。"
                "绑定后，后续向该项目发送消息将自动通过 `codex queue` 精准推送到这个侧边栏会话。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "目标项目的绝对目录路径。",
                    },
                    "thread_id": {
                        "type": "string",
                        "description": "目标 Codex 会话 UUID（可通过 list_codex_sessions 查询）。",
                    },
                    "label": {
                        "type": "string",
                        "description": "可选备注名（例如 '右侧边栏主会话'）。",
                    },
                },
                "required": ["project_dir", "thread_id"],
            },
        },
        {
            "name": "unbind_codex_session",
            "description": (
                "解除指定 project_dir 的固定 Codex 会话绑定，恢复为自动跟随该项目下最近活跃的 Codex 会话。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "目标项目的绝对目录路径。",
                    },
                },
                "required": ["project_dir"],
            },
        },
        {
            "name": "wait_message",
            "description": (
                "挂起监听指定 project_dir 频道的新消息（等待期间不消耗大模型 token）。"
                "若有未读消息会毫秒级立即返回；收到后必须第一时间在侧边栏窗口中向用户展示收到的内容。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "监听的目标项目绝对目录路径。",
                    },
                    "role": {
                        "type": "string",
                        "description": f"当前监听者角色（'codex' 或 'antigravity'）。{role_hint}",
                    },
                    "timeout_sec": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 1800,
                        "description": "最长等待秒数（1~1800）。短任务建议 30~120 秒；长任务建议发完不阻塞，待完成用 check_inbox 或 --wait-reply。",
                    },
                    "max_messages": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "description": "单次最多拉取的未读消息数，默认 5。",
                    },
                },
                "required": ["project_dir"],
            },
        },
        {
            "name": "check_inbox",
            "description": (
                "非阻塞立即检查指定 project_dir 频道是否有未读消息（0ms 返回，不会阻塞超时）。"
                "收到消息后必须第一时间在侧边栏窗口中向用户展示收到的内容。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "目标项目的绝对目录路径。",
                    },
                    "role": {
                        "type": "string",
                        "description": f"当前检查者角色。{role_hint}",
                    },
                    "mark_read": {
                        "type": "boolean",
                        "description": "是否将拉取到的消息标记为已送达，默认 true。",
                    },
                    "max_messages": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 50,
                        "description": "最多拉取消息数，默认 10。",
                    },
                },
                "required": ["project_dir"],
            },
        },
        {
            "name": "get_history",
            "description": "查看指定 project_dir 频道内 Antigravity 与 Codex 最近的双向交流记录。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "目标项目的绝对目录路径。",
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 100,
                        "description": "返回最近多少条消息，默认 20。",
                    },
                    "after_id": {
                        "type": "integer",
                        "minimum": 0,
                        "description": "仅返回 ID 大于该值的增量消息，默认 0。",
                    },
                },
                "required": ["project_dir"],
            },
        },
        {
            "name": "update_status",
            "description": "向总线汇报当前侧边栏 Agent 的实时工作状态（如正在改哪份代码、正在跑测试），方便对方与监控页查看。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "目标项目的绝对目录路径。",
                    },
                    "detail": {
                        "type": "string",
                        "description": "当前正在做的事情简介。",
                    },
                    "state": {
                        "type": "string",
                        "enum": ["working", "idle", "waiting"],
                        "description": "当前状态，默认 working。",
                    },
                    "role": {
                        "type": "string",
                        "description": f"当前角色。{role_hint}",
                    },
                },
                "required": ["project_dir", "detail"],
            },
        },
        {
            "name": "bus_status",
            "description": "查看所有活跃项目频道、Antigravity/Codex 在线监听状态、各收件箱未读数及项目白名单策略。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "project_dir": {
                        "type": "string",
                        "description": "可选。仅查看指定项目频道的状态。",
                    }
                },
            },
        },
        {
            "name": "ack_message",
            "description": "显式确认已收到并开始/完成处理某条消息（将消息状态更新为 acknowledged）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "message_id": {
                        "type": "integer",
                        "description": "要确认的消息 ID。",
                    },
                    "role": {
                        "type": "string",
                        "description": f"当前角色。{role_hint}",
                    },
                    "note": {
                        "type": "string",
                        "description": "可选备注。",
                    },
                },
                "required": ["message_id"],
            },
        },
        {
            "name": "hud_control",
            "description": (
                "按需控制本地桌面纸飞机悬浮窗（Gemini ↔ GPT 消息可视化 HUD）。"
                "仅当用户明确要求打开、演示、查询或关闭悬浮窗时调用，绝不自动启动。"
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": ["start", "stop", "status"],
                        "description": "操作类型：start(启动)、stop(关闭)、status(查询当前运行与主桌面可用状态)。",
                    },
                    "demo": {
                        "type": "boolean",
                        "description": "仅 action='start' 时生效。为 true 时启动后演示一次双向纸飞机飞行，默认 false。",
                    },
                },
                "required": ["action"],
            },
        },
    ]


class MCPHandler:
    """Stateless JSON-RPC 2.0 MCP message processor backed by BusStore."""

    def __init__(self, store: BusStore, config: BusConfig) -> None:
        self.store = store
        self.config = config

    def handle_jsonrpc(
        self,
        payload: dict[str, Any],
        *,
        role_override: str | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 object. Returns None for notifications."""
        if not isinstance(payload, dict):
            return self._error(None, -32600, "Invalid Request: payload must be a JSON object")

        req_id = payload.get("id")
        method = payload.get("method")
        params = payload.get("params")
        if params is None:
            params = {}

        # Notification (no "id" key in request) -> must not return a response object.
        is_notification = "id" not in payload
        if not isinstance(method, str):
            if is_notification:
                return None
            return self._error(req_id, -32600, "Invalid Request: missing method")

        if method.startswith("notifications/"):
            return None

        if is_notification:
            return None

        effective_role = normalize_role(role_override) or self.config.default_role

        try:
            if method == "initialize":
                return self._result(req_id, self._handle_initialize(params))
            if method == "ping":
                return self._result(req_id, {})
            if method == "tools/list":
                return self._result(req_id, {"tools": build_tools_schema(effective_role)})
            if method == "tools/call":
                tool_result = self._handle_tool_call(
                    params,
                    effective_role=effective_role,
                    cancel_event=cancel_event,
                )
                return self._result(req_id, tool_result)
            if method == "resources/list":
                return self._result(req_id, {"resources": []})
            if method == "resources/templates/list":
                return self._result(req_id, {"resourceTemplates": []})
            if method == "prompts/list":
                return self._result(req_id, {"prompts": []})
            return self._error(req_id, -32601, f"Method not found: {method}")
        except Exception as exc:
            return self._error(req_id, -32603, f"Internal error: {exc}")

    def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        requested = str(params.get("protocolVersion") or "")
        if requested in SUPPORTED_PROTOCOL_VERSIONS:
            negotiated = requested
        elif requested.startswith(("2025-", "2026-")):
            # Echo forward-compatible modern protocol versions cleanly.
            negotiated = requested
        else:
            negotiated = "2025-03-26"

        return {
            "protocolVersion": negotiated,
            "capabilities": {
                "tools": {"listChanged": False},
            },
            "serverInfo": {
                "name": "agent-bus-mcp",
                "version": __version__,
            },
            "instructions": SERVER_INSTRUCTIONS,
        }

    def _handle_tool_call(
        self,
        params: dict[str, Any],
        *,
        effective_role: str | None,
        cancel_event: threading.Event | None,
    ) -> dict[str, Any]:
        name = params.get("name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            return self._tool_error("Tool arguments must be a JSON object.")

        try:
            if name == "send_message":
                return self._tool_send_message(args, effective_role)
            if name == "list_codex_sessions":
                return self._tool_list_codex_sessions(args)
            if name == "bind_codex_session":
                return self._tool_bind_codex_session(args)
            if name == "unbind_codex_session":
                return self._tool_unbind_codex_session(args)
            if name == "wait_message":
                return self._tool_wait_message(args, effective_role, cancel_event)
            if name == "check_inbox":
                return self._tool_check_inbox(args, effective_role)
            if name == "get_history":
                return self._tool_get_history(args)
            if name == "update_status":
                return self._tool_update_status(args, effective_role)
            if name == "bus_status":
                return self._tool_bus_status(args)
            if name == "ack_message":
                return self._tool_ack_message(args, effective_role)
            if name == "hud_control":
                return self._tool_hud_control(args)
            return self._tool_error(f"未知工具: {name}")
        except (ValueError, PermissionError, FileNotFoundError) as exc:
            return self._tool_error(str(exc))

    def _resolve_role(self, explicit: str | None, effective_role: str | None, field_name: str) -> str:
        role = normalize_role(explicit) or effective_role
        if not role:
            raise ValueError(
                f"缺少 `{field_name}` 参数，且当前 MCP 连接未配置默认角色（请传 'antigravity' 或 'codex'）。"
            )
        return role

    def _tool_send_message(self, args: dict[str, Any], effective_role: str | None) -> dict[str, Any]:
        sender = self._resolve_role(args.get("sender"), effective_role, "sender")
        recipient = normalize_role(args.get("to") or args.get("recipient")) or default_peer_for(sender)
        if not recipient:
            raise ValueError("缺少 `to` 参数，请指定接收方角色（'codex' 或 'antigravity'）。")

        default_type = "result" if sender == "codex" else "task"
        msg_type = str(args.get("msg_type") or default_type)
        priority = str(args.get("priority") or "normal")
        artifacts = args.get("artifacts") if args.get("artifacts") is not None else args.get("changed_files")
        if artifacts is not None and not isinstance(artifacts, list):
            raise ValueError("`artifacts` 必须是字符串数组。")

        delivery = str(args.get("delivery") or self.config.default_codex_delivery or "auto").strip().lower()
        if delivery not in ("auto", "push", "inbox"):
            raise ValueError("`delivery` 仅支持 'auto'、'push' 或 'inbox'。")

        explicit_thread_id = str(args.get("codex_thread_id") or "").strip()
        project_dir_raw = str(args.get("project_dir") or "")
        multi_policy = str(
            args.get("on_multiple_sessions") or self.config.multi_session_policy or "ask"
        ).strip().lower()
        if multi_policy not in ("ask", "latest"):
            raise ValueError("`on_multiple_sessions` 仅支持 'ask' 或 'latest'。")

        # Pre-flight multi-session disambiguation BEFORE inserting into SQLite so no junk message is recorded!
        pre_target_tid: str | None = None
        pre_tid_source = ""
        pre_extra_note = ""
        if recipient == "codex" and delivery in ("auto", "push"):
            _, canonical_display = self.config.canonicalize_project_dir(project_dir_raw)
            # Only ask if Codex isn't actively waiting in wait_message (for delivery='auto').
            peer_currently_waiting = False
            if delivery == "auto":
                st_now = self.store.get_bus_status(canonical_display)
                if st_now["channels"]:
                    peer_currently_waiting = (
                        st_now["channels"][0]["presence"].get("codex", {}).get("state") == "waiting"
                    )
            if not peer_currently_waiting:
                pre_target_tid, pre_tid_source, pre_extra_note, candidates = self._resolve_codex_thread(
                    canonical_display,
                    explicit_thread_id,
                    multi_policy=multi_policy,
                )
                if candidates and len(candidates) > 1 and multi_policy == "ask":
                    lines = [
                        f"🤔 NEEDS_SESSION_CHOICE：检测到项目 `{canonical_display}` 下有 **{len(candidates)} 个 Codex 对话**且尚未绑定固定会话，为避免发错对话，已暂缓推送：",
                    ]
                    for idx, s in enumerate(candidates, start=1):
                        rec_tag = "（最近活跃）" if idx == 1 else ""
                        lines.append(
                            f"{idx}. **{s.title}**{rec_tag}\n"
                            f"   - UUID: `{s.thread_id}`\n"
                            f"   - 最近活跃: {s.updated_at}"
                        )
                    lines.extend(
                        [
                            "",
                            "[请向用户确认]",
                            "请把上述对话标题和最近活跃时间以选项形式（优先使用 ask_question）展示给用户选择；",
                            "用户选定后，携带 `codex_thread_id=<所选UUID>` 重新调用 `send_message`（会自动绑定该对话，后续推送将不再重复询问）。",
                        ]
                    )
                    return self._tool_ok("\n".join(lines), structured={"needs_session_choice": True, "candidates": [c.to_dict() for c in candidates]})

        res = self.store.send_message(
            project_dir=project_dir_raw,
            sender=sender,
            recipient=recipient,
            content=str(args.get("content") or ""),
            subject=str(args.get("subject") or ""),
            msg_type=msg_type,
            priority=priority,
            reply_to=args.get("reply_to"),
            task_id=args.get("task_id"),
            artifacts=artifacts,
        )
        msg = res["message"]
        if explicit_thread_id and recipient == "codex":
            self.store.bind_session(
                project_dir=msg["project_dir"],
                role="codex",
                session_id=explicit_thread_id,
                label="用户选定绑定",
            )

        push_note = ""
        peer_state = res["peer_presence"].get("state", "offline")
        should_push = (
            recipient == "codex"
            and delivery in ("auto", "push")
            and not (delivery == "auto" and peer_state == "waiting")
        )

        if should_push:
            target_tid, tid_source, extra_note = pre_target_tid, pre_tid_source, pre_extra_note
            if not target_tid:
                target_tid, tid_source, extra_note, _ = self._resolve_codex_thread(
                    msg["project_dir"], explicit_thread_id, multi_policy="latest"
                )
            if not target_tid:
                reason = (
                    f"未找到与项目 {msg['project_dir']} 匹配的 Codex 会话。"
                    "请先在右侧 Codex 侧边栏新建或发一条任意消息，或调用 `list_codex_sessions` / `bind_codex_session` 绑定会话 UUID。"
                )
                if delivery == "push":
                    return self._tool_error(f"消息 #{msg['id']} 已写入收件箱，但强制 Push 失败：{reason}")
                push_note = f"⚠️ 未触发 `codex queue` 推送（已保留在收件箱）：{reason}"
            else:
                formatted = format_codex_push_message(msg)
                push_res = push_to_codex_queue(
                    self.config,
                    thread_id=target_tid,
                    message_text=formatted,
                    cwd=msg["project_dir"],
                    timeout_sec=self.config.codex_push_timeout_sec,
                )
                res["codex_push"] = push_res
                if push_res["ok"]:
                    self.store.mark_message_delivered(
                        msg["id"],
                        recipient="codex",
                        detail=f"已通过 codex queue 推送到会话 {target_tid}",
                    )
                    res["recipient_pending_count"] = max(0, int(res["recipient_pending_count"]) - 1)
                    push_note = (
                        f"🚀 已通过官方 `codex queue` 实时推送到 Codex 侧边栏会话 `{target_tid}`（来源: {tid_source}）！"
                        "平时零轮询、0 token 浪费。"
                        + (f"\n- 会话信息: {extra_note}" if extra_note else "")
                    )
                else:
                    if delivery == "push":
                        return self._tool_error(
                            f"消息 #{msg['id']} 已写入收件箱，但 `codex queue` 推送到 `{target_tid}` 失败：{push_res.get('error')}"
                        )
                    push_note = (
                        f"⚠️ `codex queue` 推送到 `{target_tid}` 失败（消息已安全保留在收件箱）：{push_res.get('error')}"
                    )

        status_line = push_note or _format_peer_hint(recipient, res["peer_presence"])
        text = (
            f"✅ 消息已发送 (#{msg['id']})\n"
            f"- 路由: {msg['sender']} → {msg['recipient']} ({msg['msg_type']})\n"
            f"- 项目路径: {msg['project_dir']}\n"
            f"- 任务ID: {msg['task_id'] or '-'}\n"
            f"- 主题: {msg['subject']}\n"
            f"- 对方收件箱当前未读数: {res['recipient_pending_count']}\n"
            f"- 投递状态: {status_line}\n\n"
            "请向用户简明展示你刚刚发送的内容摘要。"
        )
        return self._tool_ok(text, structured=res)

    def _resolve_codex_thread(
        self,
        project_dir: str,
        explicit_thread_id: str,
        *,
        multi_policy: str = "ask",
    ) -> tuple[str | None, str, str, list[Any]]:
        if explicit_thread_id:
            return explicit_thread_id, "显式参数并已绑定", "", []
        binding = self.store.get_session_binding(project_dir, "codex")
        if binding and binding.get("session_id"):
            return str(binding["session_id"]), f"已绑定会话({binding.get('label') or 'default'})", "", []
        discovered = discover_codex_sessions(self.config, project_dir=project_dir, limit=8)
        if not discovered:
            return None, "", "", []
        if len(discovered) > 1 and multi_policy == "ask":
            return None, "", "", discovered
        primary = discovered[0]
        title_hint = f"「{primary.title}」" if primary.title else ""
        extra = f"目标会话标题: {title_hint}" if title_hint else ""
        if len(discovered) > 1:
            extra = (
                f"同项目下检测到 {len(discovered)} 个近期 Codex 会话，已按 latest 策略发给最近活跃会话"
                f"{title_hint}。"
            )
        return primary.thread_id, "自动发现同项目会话", extra, discovered

    def _tool_list_codex_sessions(self, args: dict[str, Any]) -> dict[str, Any]:
        proj = args.get("project_dir")
        limit = int(args.get("limit") or 10)
        sessions = discover_codex_sessions(
            self.config,
            project_dir=str(proj) if proj else None,
            limit=max(1, min(limit, 30)),
        )
        bound_id = None
        if proj:
            b = self.store.get_session_binding(str(proj), "codex")
            if b:
                bound_id = b["session_id"]

        if not sessions:
            scope = f"项目 {proj}" if proj else "本机 ~/.codex/sessions"
            return self._tool_ok(
                f"未在 {scope} 中发现可用的 Codex 会话记录。"
                "请先在右侧 Codex 侧边栏打开目标项目并发送一条任意消息。"
            )

        lines = [f"🧵 发现 {len(sessions)} 个最近活跃的 Codex 会话："]
        for s in sessions:
            mark = " ⭐[当前已绑定]" if bound_id and s.thread_id == bound_id else ""
            title_part = f" | 标题/首句: {s.title}" if s.title else ""
            lines.append(
                f"- `{s.thread_id}`{mark}\n"
                f"  目录: {s.cwd}\n"
                f"  最近活跃: {s.updated_at}{title_part}"
            )
        lines.append("\n如需固定推送到其中某一个会话，可调用 `bind_codex_session(project_dir=..., thread_id=...)`。")
        return self._tool_ok("\n".join(lines), structured=[s.to_dict() for s in sessions])

    def _tool_bind_codex_session(self, args: dict[str, Any]) -> dict[str, Any]:
        res = self.store.bind_session(
            project_dir=str(args.get("project_dir") or ""),
            role="codex",
            session_id=str(args.get("thread_id") or ""),
            label=str(args.get("label") or ""),
        )
        text = (
            f"📌 已将项目 `{res['project_dir']}` 绑定到 Codex 会话 `{res['session_id']}`"
            + (f"（备注: {res['label']}）" if res["label"] else "")
            + "。\n后续 Antigravity 向该项目调用 `send_message` 时，将直接通过 `codex queue` 推送到此侧边栏会话。"
        )
        return self._tool_ok(text, structured=res)

    def _tool_unbind_codex_session(self, args: dict[str, Any]) -> dict[str, Any]:
        proj = str(args.get("project_dir") or "")
        _, display_path = self.config.canonicalize_project_dir(proj)
        removed = self.store.unbind_session(display_path, "codex")
        if removed:
            return self._tool_ok(
                f"🔓 已解除项目 `{display_path}` 的固定 Codex 会话绑定，后续将自动跟随该项目下最近活跃的 Codex 会话。"
            )
        return self._tool_ok(
            f"ℹ️ 项目 `{display_path}` 当前没有固定的 Codex 会话绑定（已处于自动跟随最近活跃会话模式）。"
        )

    def _tool_wait_message(
        self,
        args: dict[str, Any],
        effective_role: str | None,
        cancel_event: threading.Event | None,
    ) -> dict[str, Any]:
        role = self._resolve_role(args.get("role"), effective_role, "role")
        default_timeout = self.config.default_timeout_for(role)
        timeout_sec = int(args.get("timeout_sec") or default_timeout)
        max_messages = int(args.get("max_messages") or 5)

        res = self.store.wait_message(
            project_dir=str(args.get("project_dir") or ""),
            role=role,
            timeout_sec=timeout_sec,
            limit=max_messages,
            cancel_event=cancel_event,
        )
        messages = res["messages"]
        if messages:
            text = _format_received_messages(
                messages,
                res["project_dir"],
                role,
                res["remaining_pending"],
            )
            return self._tool_ok(text, structured=res)

        text = (
            f"⏳ 监听超时（已安静等待 {res['waited_sec']} 秒，未消耗模型 token），暂无新消息。\n"
            f"- 当前角色: {role}\n"
            f"- 项目路径: {res['project_dir']}\n"
            "提示：如果仍处于协同待命模式，可以再次调用 `wait_message` 继续监听，或简短告知用户仍在待命。"
        )
        return self._tool_ok(text, structured=res)

    def _tool_check_inbox(self, args: dict[str, Any], effective_role: str | None) -> dict[str, Any]:
        role = self._resolve_role(args.get("role"), effective_role, "role")
        mark_read = bool(args.get("mark_read", True))
        max_messages = int(args.get("max_messages") or 10)

        res = self.store.fetch_pending(
            project_dir=str(args.get("project_dir") or ""),
            role=role,
            limit=max_messages,
            mark_read=mark_read,
        )
        messages = res["messages"]
        if messages:
            text = _format_received_messages(
                messages,
                res["project_dir"],
                role,
                res["remaining_pending"],
            )
            return self._tool_ok(text, structured=res)

        peer_name = default_peer_for(role)
        peer_info = res["presence"].get(peer_name, {"state": "offline", "detail": "尚未上线"}) if peer_name else {}
        peer_line = (
            f"- 对方 [{peer_name}] 状态: {peer_info.get('state', 'offline')} ({peer_info.get('detail', '')})"
            if peer_name
            else ""
        )
        text = (
            f"📭 收件箱为空（当前角色: {role}）\n"
            f"- 项目路径: {res['project_dir']}\n"
            f"{peer_line}"
        ).strip()
        return self._tool_ok(text, structured=res)

    def _tool_get_history(self, args: dict[str, Any]) -> dict[str, Any]:
        res = self.store.get_history(
            project_dir=str(args.get("project_dir") or ""),
            limit=int(args.get("limit") or 20),
            after_id=int(args.get("after_id") or 0),
        )
        msgs = res["messages"]
        if not msgs:
            return self._tool_ok(f"项目 {res['project_dir']} 暂无历史交流记录。", structured=res)

        lines = [f"📜 项目交流历史（{res['project_dir']}，共 {len(msgs)} 条）："]
        for m in msgs:
            lines.append(
                f"\n--- #{m['id']} [{m['created_at']}] {m['sender']} → {m['recipient']} "
                f"({m['msg_type']} / {m['status']}) | 主题: {m['subject']} ---\n{m['content']}"
            )
        return self._tool_ok("\n".join(lines), structured=res)

    def _tool_update_status(self, args: dict[str, Any], effective_role: str | None) -> dict[str, Any]:
        role = self._resolve_role(args.get("role"), effective_role, "role")
        state = str(args.get("state") or "working")
        detail = str(args.get("detail") or "")
        res = self.store.update_presence(
            project_dir=str(args.get("project_dir") or ""),
            role=role,
            state=state,
            detail=detail,
        )
        text = f"🔄 状态已更新：[{role}] -> {state}（{detail}）@ {res['project_dir']}"
        return self._tool_ok(text, structured=res)

    def _tool_bus_status(self, args: dict[str, Any]) -> dict[str, Any]:
        proj = args.get("project_dir")
        res = self.store.get_bus_status(str(proj) if proj else None)
        if not res["channels"]:
            text = (
                f"📡 Agent Bus 运行正常（数据库: {res['db_path']}）。\n"
                "当前暂无活跃项目频道。\n"
                f"项目白名单: {res['allowed_projects'] or '未限制（按项目路径自动隔离）'}"
            )
            return self._tool_ok(text, structured=res)

        lines = [
            f"📡 Agent Bus 状态总览（数据库: {res['db_path']}）",
            f"项目白名单: {res['allowed_projects'] or '未限制（按项目路径自动隔离）'}",
        ]
        for ch in res["channels"]:
            peers_summary = ", ".join(
                f"{r}={info['state']}({info['detail']})"
                for r, info in ch["presence"].items()
            ) or "暂无在线记录"
            pending_summary = (
                ", ".join(f"{r}:{cnt}" for r, cnt in ch["pending_by_recipient"].items())
                or "0"
            )
            bindings = ch.get("bindings") or {}
            bind_summary = (
                ", ".join(f"{r}→{b['session_id']}" for r, b in bindings.items())
                or "自动发现同项目最近会话"
            )
            lines.append(
                f"\n- 项目: {ch['project_dir']}\n"
                f"  消息总数: {ch['total_messages']} | 未读数: {pending_summary}\n"
                f"  在线状态: {peers_summary}\n"
                f"  推送会话绑定: {bind_summary}"
            )
        return self._tool_ok("\n".join(lines), structured=res)

    def _tool_ack_message(self, args: dict[str, Any], effective_role: str | None) -> dict[str, Any]:
        msg_id = args.get("message_id")
        if msg_id is None:
            raise ValueError("缺少 `message_id` 参数。")
        role = normalize_role(args.get("role")) or effective_role
        note = str(args.get("note") or "")
        msg = self.store.ack_message(int(msg_id), role=role, note=note)
        return self._tool_ok(
            f"✅ 已确认消息 #{msg['id']}（状态: {msg['status']}，项目: {msg['project_dir']}）。",
            structured=msg,
        )

    def _tool_hud_control(self, args: dict[str, Any]) -> dict[str, Any]:
        action = str(args.get("action") or "").strip().lower()
        if action not in ("start", "stop", "status"):
            raise ValueError("`action` 仅支持 'start'、'stop' 或 'status'。")

        if action == "status":
            st = hud_status(self.config)
            lines = [
                f"🖥️ Agent Bus 桌面悬浮窗状态: {'🟢 运行中' if st['running'] else '⚪ 未运行'}",
                f"- 安装目录: {st['hud_dir'] or '未检测到'}",
                f"- 进程 PID: {st['pid'] or '-'} | 窗口可见: {st['window_visible']}",
                f"- 宿主桌面: {st['desktop']}（{'支持直接弹窗' if st['interactive_desktop'] else '非交互桌面，请改用本地终端启动'}）",
            ]
            return self._tool_ok("\n".join(lines), structured=st)

        if action == "start":
            demo = bool(args.get("demo", False))
            res = hud_start(self.config, demo=demo)
            icon = "✈️" if res.get("ok") else "⚠️"
            mode_part = f" | 启动方式: {res.get('launch_mode')}" if res.get("launch_mode") else ""
            text = (
                f"{icon} {res['message']}\n"
                f"- 目录: {res.get('hud_dir') or '-'}\n"
                f"- 状态: {res.get('state')} | 窗口可见: {res.get('window_visible')} | 桌面: {res.get('desktop')}{mode_part}"
            )
            return self._tool_ok(text, structured=res)

        res = hud_stop(self.config)
        icon = "✅" if res.get("ok") else "⚠️"
        return self._tool_ok(f"{icon} {res['message']}", structured=res)

    @staticmethod
    def _tool_ok(text: str, structured: Any | None = None) -> dict[str, Any]:
        # Keep CallToolResult strictly compatible with all MCP spec versions
        # (2024-11-05, 2025-03-26, 2025-06-18, 2025-11-25) without requiring outputSchema.
        _ = structured
        return {
            "content": [{"type": "text", "text": text}],
            "isError": False,
        }

    @staticmethod
    def _tool_error(message: str) -> dict[str, Any]:
        return {
            "content": [{"type": "text", "text": f"❌ 错误：{message}"}],
            "isError": True,
        }

    @staticmethod
    def _result(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _error(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}
