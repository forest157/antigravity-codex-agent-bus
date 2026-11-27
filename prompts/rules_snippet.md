# 可选：写入长期规则（以后只需敲 3~4 个字即可协作）

## 1. 给 Antigravity（追加到 `~/.gemini/GEMINI.md` 或全局 Rule）

```markdown
## Agent Bus 协作协议（agent-bus MCP · V2 零轮询 Push）
- 当用户说“发给 Codex 做”或让你派单给 Codex 时，调用 `agent-bus` 的 `send_message(project_dir=<当前工作区绝对路径>, subject=..., content=...)`（默认 `delivery="auto"` 会自动通过官方 `codex queue` 实时推送到右侧 Codex 侧边栏），并在窗口向用户展示发送摘要与推送目标会话 ID。
- 若为长耗时任务且用户未要求自动等待，发完即结束本轮（0 token 浪费）；若用户要求“自动等它做完验收”，则短任务可用 `wait_message`，长任务可用后台任务运行 `python <agent-bus目录>/server.py --wait-reply --project "<项目路径>" --after-id <msg_id> --timeout 1800`，收到后自动唤醒当前对话。
- 当用户说“验收”或“查收”时，调用 `check_inbox(project_dir=<当前工作区绝对路径>)`，**必须先在本窗口完整展示 Codex 发回的内容与变更文件清单**，再给出验收结论或下一轮修改意见。
```

## 2. 给 Codex（追加到 `~/.codex/AGENTS.md`）

```markdown
## Agent Bus 协作协议（agent-bus MCP · V2 零轮询 Push）
- 收到 `[来自 ANTIGRAVITY 的协作指令]` 时，**必须先在本窗口简明告知用户收到的主题与核心要求**，再严格在指定的 `project_dir` 目录内执行代码读写与命令。
- 完成后调用 `agent-bus` 的 `send_message(project_dir=..., to="antigravity", msg_type="result", reply_to=..., task_id=..., content=..., artifacts=[...])` 将结果摘要、变更文件与验证输出写回总线，然后**直接结束本轮，不要挂起空等**。
```
