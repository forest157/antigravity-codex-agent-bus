"""Deploy clean production copy of Agent Bus MCP to a target tools directory and install configs/skill."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent

COPY_FILES = [
    "server.py",
    "README.md",
    "README.zh-CN.md",
    ".gitignore",
]

COPY_DIRS = [
    "agent_bus",
    "scripts",
    "prompts",
    "tests",
]

SKILL_TEMPLATE = """---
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

1. 确认目标路径 `project_dir` 为**当前活跃工作区的绝对路径**（绝不使用 `C:\\Users\\...` 等非项目目录）。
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

## 2. 等待与回收结果（绝不无故占住输入框！）

- **默认做法（必须优先遵守）**：推送成功后**直接结束本轮回复，不启动 `--wait-reply` 后台任务，也不挂 `wait_message`**！这样当前对话框不会显示 `1 task running`，用户可以随时继续在这里和 Antigravity 自由对话；等用户在右侧 Codex 侧边栏（或悬浮窗）看到完成后，敲一句“验收/查收”再调用 `check_inbox` 瞬时取件。
- **仅当用户明确要求“挂机/自动等 Codex 做完再叫醒我”时**：
  - 仅在推送成功（拿到消息编号 `<msg_id>`）后，才以后台命令运行：
    ```powershell
    python "{server_py}" --wait-reply --project "<project_dir>" --role antigravity --after-id <msg_id> --timeout 1800
    ```
    （`WaitMsBeforeAsync: 500`，`NotificationTimeoutSeconds: 1800`），并提前告知用户挂起期间新发言会进入排队。

## 3. 查收与验收（`check_inbox`）

1. 收到 Codex 回执（无论是通过 `check_inbox`、`wait_message` 还是 `--wait-reply`），**必须第一时间在当前 Antigravity 窗口中完整展示**：发送方、消息编号、项目路径、主题、正文与变更文件清单（`artifacts`）。
2. 基于回执检查代码/运行必要验证，给出清晰验收结论或下一轮修改意见。

## 4. 多会话选择与切换

- 当 `send_message` 返回 `NEEDS_SESSION_CHOICE`（说明同目录下存在 ≥2 个 Codex 对话且尚未绑定）时：
  - **立即调用 `ask_question` 向用户弹出可点选列表**，选项中清晰展示每个候选对话的 **标题 + 最近活跃时间 + 短 UUID**（最近活跃的放第一位加 `(Recommended)`）；
  - 用户选好后，立即带上 `codex_thread_id=<所选UUID>` 重新调用 `send_message`（会自动绑定该项目，后续不再重复打扰）。
- 随时也可调用 `list_codex_sessions(project_dir=...)` 查看所有对话、`bind_codex_session` 切换绑定，或 `unbind_codex_session` 解除绑定。
"""


HUD_SKILL_TEMPLATE = """---
name: agent-bus-hud
description: >-
  Launch or stop the optional desktop floating HUD widget (Gemini ↔ GPT paper-plane
  message visualizer). Activate ONLY when the user explicitly asks to open, launch,
  show, demo, check, or close/stop the Agent Bus floating HUD window. NEVER auto-launch it.
---

# Agent Bus Desktop Floating HUD（按需启停）

> **铁律**：绝不在平时自动启动，仅在用户明确说“打开悬浮窗 / 演示悬浮窗 / 查看悬浮窗状态 / 关闭悬浮窗”时执行。
> 切勿用 `run_command` 拉起桌面 GUI（Windows 下 `run_command` 位于隐藏桌面 `exebox-*`），应直接调用运行在主交互桌面 `WinSta0\\Default` 上的 **`agent-bus` MCP 工具 `hud_control`**！

## 1. 启动悬浮窗（主桌面直接弹出，防重复）

- 普通启动：调用 `agent-bus` 的 `hud_control(action="start")`
- 启动并演示一次双向纸飞机动画：调用 `agent-bus` 的 `hud_control(action="start", demo=true)`

## 2. 查询状态

- 调用 `agent-bus` 的 `hud_control(action="status")`

## 3. 关闭悬浮窗

- 调用 `agent-bus` 的 `hud_control(action="stop")`（或提示用户鼠标悬停悬浮窗顶部中央点 `×` 关闭）

## 4. 兜底提示

如果当前 `agent-bus` MCP 尚未加载 `hud_control`（请先执行 `Developer: Reload Window`）或宿主处于非交互桌面，提示用户在本地普通 PowerShell 终端运行：

```powershell
powershell -ExecutionPolicy Bypass -File "{hud_launcher}" -Detached
```
"""


def _ignore_junk(_src: str, names: list[str]) -> set[str]:
    return {n for n in names if n == "__pycache__" or n.endswith((".pyc", ".pyo"))}


def deploy_hud(hud_target_dir: Path, *, install_skill: bool = True) -> None:
    hud_target_dir = hud_target_dir.resolve()
    hud_target_dir.mkdir(parents=True, exist_ok=True)
    src_pkg = REPO_ROOT / "hud_prototype"
    dst_pkg = hud_target_dir / "hud_prototype"
    if dst_pkg.exists():
        shutil.rmtree(dst_pkg)
    shutil.copytree(src_pkg, dst_pkg, ignore=_ignore_junk)
    print(f"✅ 已将桌面纸飞机悬浮窗部署到: {hud_target_dir}")

    if install_skill:
        skill_dir = Path.home() / ".gemini" / "config" / "skills" / "agent-bus-hud"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_file = skill_dir / "SKILL.md"
        launcher = str(dst_pkg / "launch_hud.ps1")
        skill_file.write_text(HUD_SKILL_TEMPLATE.format(hud_launcher=launcher), encoding="utf-8")
        print(f"✅ 已安装悬浮窗按需 Skill: {skill_file}")


def deploy(target_dir: Path, *, mode: str = "stdio", install_skill: bool = True) -> None:
    target_dir = target_dir.resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    for rel in COPY_FILES:
        src = REPO_ROOT / rel
        if src.exists():
            shutil.copy2(src, target_dir / rel)

    # Preserve existing production config.json if already customized; copy default if missing.
    cfg_dst = target_dir / "config.json"
    if not cfg_dst.exists():
        shutil.copy2(REPO_ROOT / "config.json", cfg_dst)

    for rel_dir in COPY_DIRS:
        src_dir = REPO_ROOT / rel_dir
        dst_dir = target_dir / rel_dir
        if dst_dir.exists():
            shutil.rmtree(dst_dir)
        shutil.copytree(src_dir, dst_dir, ignore=_ignore_junk)

    print(f"✅ 已将干净源码部署到正式目录: {target_dir}")

    # Run the target directory's configure_clients.py so MCP configs point to the formal path!
    cfg_script = target_dir / "scripts" / "configure_clients.py"
    proc = subprocess.run(
        [sys.executable, str(cfg_script), "--mode", mode, "--python-exe", sys.executable],
        check=True,
    )
    _ = proc

    if install_skill:
        skill_dir = Path.home() / ".gemini" / "config" / "skills" / "codex-collab"
        skill_dir.mkdir(parents=True, exist_ok=True)
        skill_file = skill_dir / "SKILL.md"
        server_py = str(target_dir / "server.py")
        skill_file.write_text(SKILL_TEMPLATE.format(server_py=server_py), encoding="utf-8")
        print(f"✅ 已安装 Antigravity 按需 Skill: {skill_file}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deploy production Agent Bus MCP and optional Desktop HUD.")
    parser.add_argument("--target", default=r"D:\AgentData\tools\agent-bus-mcp")
    parser.add_argument("--hud-target", default=r"D:\AgentData\tools\agent-bus-hud")
    parser.add_argument("--with-hud", action="store_true", help="Also deploy the PyQt5 floating HUD and its on-demand Skill.")
    parser.add_argument("--hud-only", action="store_true", help="Deploy only the floating HUD and its on-demand Skill.")
    parser.add_argument("--mode", choices=["stdio", "http"], default="stdio")
    parser.add_argument("--no-skill", action="store_true")
    args = parser.parse_args(argv)
    if not args.hud_only:
        deploy(Path(args.target), mode=args.mode, install_skill=not args.no_skill)
    if args.with_hud or args.hud_only:
        deploy_hud(Path(args.hud_target), install_skill=not args.no_skill)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
