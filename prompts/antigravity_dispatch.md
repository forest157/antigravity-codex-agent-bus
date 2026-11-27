# Antigravity 侧边栏派单模板（V2 零轮询 Push 模式）

> **无需提前唤醒右侧 Codex！** 平时双方完全静默、0 token 消耗。你在 Antigravity 侧边栏聊完方案后，直接发下面任意一句，底层就会通过官方 `codex queue` 实时推送到右侧 Codex 侧边栏。

## 1. 日常派单（推荐：发完即停，0 浪费）

```text
把刚才确定的方案通过 agent-bus 的 send_message 推送给 codex 执行（project_dir 传当前工作区绝对路径），并在窗口里给我看你发出的摘要。发完直接结束本轮，等我在右侧看到 codex 完成后再叫你验收。
```

## 2. 长任务无人值守（发完后后台零 token 自动唤醒当前对话验收）

```text
把刚才确定的方案通过 agent-bus 的 send_message 推送给 codex 执行（project_dir 传当前工作区绝对路径）；随后启动后台命令 `python server.py --wait-reply --project "<当前工作区绝对路径>" --after-id <刚发送的消息ID> --timeout 1800` 等待回执（不轮询、不消耗 token），收到回执自动唤醒后，先把 codex 的回执完整展示给我再验收。
```

## 3. 查收 Codex 回执（随时 0ms 瞬时取件）

```text
验收：调用 agent-bus 的 check_inbox（project_dir 传当前工作区绝对路径）查看 codex 发回的回执，先在本窗口完整展示给我，再给出验收结论。
```

## 4. 查看或绑定右侧 Codex 侧边栏会话（多标签时用）

```text
调用 agent-bus 的 list_codex_sessions（project_dir 传当前工作区绝对路径）列出本项目的 Codex 会话；如果有多个，帮我绑定到我指定的那个 UUID。
```
