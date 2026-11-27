---
name: agent-bus-hud
description: >-
  Launch or stop the optional desktop floating HUD widget (Gemini ↔ GPT paper-plane
  message visualizer). Activate ONLY when the user explicitly asks to open, launch,
  show, demo, or close/stop the Agent Bus floating HUD window. NEVER auto-launch it.
---

# Agent Bus Desktop Floating HUD（按需启动）

> **原则**：绝不在平时自动启动，仅在用户明确说“打开悬浮窗 / 启动 HUD / 关掉悬浮窗”时执行。
>
> *使用说明：运行 `scripts/deploy_production.py --with-hud` 安装时会自动将下面 `<agent-bus-hud目录>` 替换为你的本机实际路径；手动复制使用时请自行替换。*

## 启动悬浮窗（桌面独立显示，防重复启动）

- 从 Antigravity 通过 `run_command` 启动时，必须设置 **`IsDaemon: true`**、**`BypassSandbox: true`**、**`WaitMsBeforeAsync: 500`**（不要加 `-Detached`，否则命令退出时 Windows 作业对象会回收子进程），执行：

```powershell
powershell -ExecutionPolicy Bypass -File "<agent-bus-hud目录>\hud_prototype\launch_hud.ps1"
```

如果用户要求演示一次纸飞机动画，追加 `-Demo`：

```powershell
powershell -ExecutionPolicy Bypass -File "<agent-bus-hud目录>\hud_prototype\launch_hud.ps1" -Demo
```

*(如果用户在自己的普通 PowerShell 终端里手动启动，则可使用 `-Detached` 参数后台脱离终端运行。)*

## 关闭悬浮窗

用户也可以直接将鼠标移到悬浮窗上，点击顶部中央浮现的 `×` 按钮关闭；或通过命令关闭：

```powershell
powershell -ExecutionPolicy Bypass -File "<agent-bus-hud目录>\hud_prototype\launch_hud.ps1" -Stop
```
