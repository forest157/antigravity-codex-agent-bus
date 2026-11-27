---
name: codex-collab
description: >-
  Coordinate tasks with the side-by-side Codex sidebar/CLI via the local `agent-bus` MCP
  (zero-polling `codex queue` push and reply verification). Activate ONLY when the user
  explicitly asks to send/dispatch a task to Codex, check/review Codex results ("验收"/"查收"),
  or inspect/bind Codex sessions for the current workspace.
---

# Antigravity ↔ Codex 透明协同工作流 (`agent-bus` MCP)

> **铁律**：平时用户未提及 Codex 时绝不触发本流程；绝不在 C 盘新建对话或跨项目发送指令。

## 1. 派单给 Codex（`send_message`）

1. 确认目标路径 `project_dir` 为**当前活跃工作区的绝对路径**（绝不使用用户家目录等非项目目录）。
2. 调用 `agent-bus` 的 `send_message`：
   - `project_dir`: 当前工作区绝对路径
   - `to`: `"codex"`
   - `delivery`: `"auto"`（自动通过官方 `codex queue` 推送到同项目最近活跃或已绑定的 Codex 侧边栏会话）
   - `subject`: 简短明确的任务主题
   - `content`: 完整清晰的方案思路、改动文件范围、验收标准与验证命令
3. **在 Antigravity 侧边栏窗口向用户展示**你刚刚发送的任务编号、目标会话 ID 与核心内容摘要。
4. **若未打开 Codex / 未发现同项目会话 / 推送失败**：
   - 立即向用户说明原因（例如“当前项目未检测到打开的 Codex 会话，请先在右侧打开 Codex 侧边栏随便发一句，或告诉我改由 Antigravity 直接执行”）；
   - **绝不盲目启动等待或轮询！**

## 2. 等待与回收结果（绝不无故占住输入框）

- **默认做法（必须优先遵守）**：推送成功后**直接结束本轮回复，不启动 `--wait-reply` 后台任务，也不挂 `wait_message`**！这样当前对话框不会显示后台任务排队提示，用户可以随时继续在这里和 Antigravity 自由对话；等用户在右侧 Codex 侧边栏（或悬浮窗）看到完成后，敲一句“验收/查收”再调用 `check_inbox` 瞬时取件。
- **仅当用户明确要求“挂机/自动等 Codex 做完再叫醒我”时**：
  - 仅在推送成功（拿到消息编号 `<msg_id>`）后，才以后台命令运行（将 `<agent-bus-mcp目录>` 替换为本机实际部署路径）：
    ```powershell
    python "<agent-bus-mcp目录>\server.py" --wait-reply --project "<project_dir>" --role antigravity --after-id <msg_id> --timeout 1800
    ```
    并提前告知用户挂起期间新发言会进入排队。

## 3. 查收与验收（`check_inbox`）

1. 收到 Codex 回执（无论是通过 `check_inbox`、`wait_message` 还是 `--wait-reply`），**必须第一时间在当前 Antigravity 窗口中完整展示**：发送方、消息编号、项目路径、主题、正文与变更文件清单（`artifacts`）。
2. 基于回执检查代码/运行必要验证，给出清晰验收结论或下一轮修改意见。

## 4. 多会话选择与切换

- 当 `send_message` 返回 `NEEDS_SESSION_CHOICE`（说明同目录下存在 ≥2 个 Codex 对话且尚未绑定）时：
  - **立即调用 `ask_question` 向用户弹出可点选列表**，选项中清晰展示每个候选对话的 **标题 + 最近活跃时间 + 短 UUID**（最近活跃的放第一位加 `(Recommended)`）；
  - 用户选好后，立即带上 `codex_thread_id=<所选UUID>` 重新调用 `send_message`（会自动绑定该项目，后续不再重复打扰）。
- 随时也可调用 `list_codex_sessions(project_dir=...)` 查看所有对话、`bind_codex_session` 切换绑定，或 `unbind_codex_session` 解除绑定。
