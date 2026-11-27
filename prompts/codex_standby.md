# Codex 侧边栏说明（V2 零轮询 Push 模式）

## 正常用法：平时完全不用发任何待命指令！

- 在 **V2 Push 模式** 下，右侧 **Codex 侧边栏平时保持完全空闲（0 挂起、0 轮询、0 token）**。
- 只要你已经在当前项目下打开了右侧 Codex 侧边栏（如果是全新项目，随便发过一条任意消息以生成会话即可），Antigravity 调用 `send_message` 时就会通过官方 `codex queue` **直接把消息推送到 Codex 侧边栏**，就像你亲自输入回车一样立刻开始干活！
- 推送消息里自带回传提示：Codex 执行完成后会主动调用 `agent-bus` 的 `send_message` 把结果和变更文件清单写回总线，然后**直接结束本轮，不再死循环待命**。

---

## 备用：手动拉取模式（仅当你需要离线收件箱拉取时）

如果某次没有触发自动推送，可以直接在 Codex 侧边栏发一句：

```text
请调用 agent-bus 的 check_inbox（project_dir 为当前工作区绝对路径）查看 Antigravity 发来的任务。先在窗口把收到的内容完整展示给我，再严格在本项目目录内执行，完成后用 send_message 回传结果给 antigravity 后结束本轮。
```
