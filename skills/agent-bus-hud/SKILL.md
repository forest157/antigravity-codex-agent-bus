---
name: agent-bus-hud
description: >-
  Launch or stop the optional desktop floating HUD widget (Gemini ↔ GPT paper-plane
  message visualizer). Activate ONLY when the user explicitly asks to open, launch,
  show, demo, check, or close/stop the Agent Bus floating HUD window. NEVER auto-launch it.
---

# Agent Bus Desktop Floating HUD（按需启停）

> **铁律**：绝不在平时自动启动，仅在用户明确说“打开悬浮窗 / 演示悬浮窗 / 查看悬浮窗状态 / 关闭悬浮窗”时执行。
> 切勿用 `run_command` 拉起桌面 GUI（Windows 下 `run_command` 位于隐藏桌面 `exebox-*`），应直接调用运行在主交互桌面 `WinSta0\Default` 上的 **`agent-bus` MCP 工具 `hud_control`**！

## 1. 启动悬浮窗（主桌面直接弹出，防重复）

- 普通启动：调用 `agent-bus` 的 `hud_control(action="start")`
- 启动并演示一次双向纸飞机动画：调用 `agent-bus` 的 `hud_control(action="start", demo=true)`

## 2. 查询状态

- 调用 `agent-bus` 的 `hud_control(action="status")`

## 3. 关闭悬浮窗

- 调用 `agent-bus` 的 `hud_control(action="stop")`（或提示用户鼠标悬停悬浮窗顶部中央点 `×` 关闭）

## 4. 兜底提示

如果当前 `agent-bus` MCP 尚未加载 `hud_control`（需重载 IDE 窗口）或宿主处于非交互桌面（如 Remote SSH），直接提示用户在本地普通 PowerShell 终端运行：

```powershell
powershell -ExecutionPolicy Bypass -File "<agent-bus-hud目录>\hud_prototype\launch_hud.ps1" -Detached
```
