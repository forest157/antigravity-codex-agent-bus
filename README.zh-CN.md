# Agent Bus MCP + Desktop Floating HUD

<p align="center">
  <a href="README.md">English</a> | <b>简体中文</b>
</p>

> **让 Antigravity（Gemini）与 Codex（GPT）在同一个 IDE 窗口里零轮询、可视化透明协作，并附带灵动岛风格桌面纸飞机悬浮窗。**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP Protocol](https://img.shields.io/badge/MCP-Stdio%20%7C%20Streamable%20HTTP-10A37F)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

<p align="center">
  <img src="docs/images/hud-preview.png" alt="Agent Bus 桌面纸飞机悬浮窗预览 — 空闲悬停、Gemini ↔ GPT 双向纸飞机动画与历史消息抽屉" width="880" />
</p>

本仓库包含两款相互解耦、可独立按需使用的本地开发协作工具：

1. **Agent Bus MCP**（`agent_bus/` + `server.py`）：零第三方依赖的本地 MCP 协作总线，打通 **Antigravity** 与 **Codex**（同时兼容 **VS Code / Antigravity IDE 侧边栏、桌面端与 CLI**），通过官方 `codex queue` 实现**平时 0 轮询、0 token 浪费**的实时推送。
2. **Agent Bus Desktop HUD**（`hud_prototype/`）：参考 [agent-hud-open](https://github.com/jazzenchen/agent-hud-open) 设计的暗黑黑曜石灵动岛悬浮窗（纯 PyQt5 矢量绘制），只读监听总线 SQLite WAL 与本地对话日志尾流，用 **Gemini 四角星 ↔ 折纸纸飞机 ↔ OpenAI 六瓣花** 直观呈现双方消息传递与实时状态。

---

## 核心特性

### 1. Agent Bus MCP（双 Agent 零轮询协作总线）
- **零轮询原生 Push（平时 0 浪费）**：Antigravity 调用 `send_message` 时，底层自动调用官方原生 `codex queue --thread <UUID> --message ...` 直接把指令推进右侧空闲的 Codex 侧边栏——就像你亲手敲回车一样立即响应；平时双方完全静默，**0 挂起、0 token 消耗**。
- **窗口透明可见，拒绝黑盒调用**：接收方在原装侧边栏中完整展示收到的指令并现场执行改码/测试，你切标签即可全程围观、随时插话。
- **多会话标题点选防迷路**：自动解析 `~/.codex/sessions/` 中同项目的 Codex 会话标题（过滤系统包装标签与 subagent）。若同项目存在多个未绑定对话，默认暂停推送并返回所有候选标题与活跃时间让你点选；选定后自动持久化绑定，随时可用 `unbind_codex_session` 解绑。
- **严格按项目目录隔离 & 零项目污染**：自动规范化路径大小写与斜杠，支持 `config.json` 白名单（`allowed_projects`）；SQLite WAL 数据库与 JSONL 审计日志全部保存在工具目录内，**绝不向业务项目写入任何临时文档**，也绝不会在 C 盘新建业务对话。
- **双传输模式互通 & 免手动启动**：
  - **Stdio 共享数据库模式（默认推荐）**：客户端打开即自动运行，跨进程共享同一份 SQLite WAL 数据库，无需维护常驻守护进程；
  - **Streamable HTTP 模式**：支持标准 `/mcp` 端点及内置暗色系 **Live Monitor** 网页监控面板（`http://127.0.0.1:8765/`）。
- **零第三方依赖**：MCP 服务端仅使用 Python 标准库，开箱即用。

### 2. Agent Bus Desktop HUD（灵动岛纸飞机悬浮窗）
- **黑曜石玻璃胶囊**：`356×48` 无边框半透明置顶胶囊，带 `10px` 柔和外阴影、细玻璃高光与 Windows 高分屏（125%/150%+）锐利渲染。
- **原生矢量品牌图标**：左侧 **Google Gemini 渐变四角星**，右侧 **OpenAI/GPT 六瓣交错花结**（纯 `QPainterPath` 绘制）。
- **图标正上方实时状态微胶囊**：实时展示 `工作中`（琥珀金 1.8s 呼吸光晕）/ `待命`（翠绿，精准保留 `wait_message`、`--wait-reply`、`ask_question` 及审批挂起态）/ `空闲` / `离线`。同时融合总线 SQLite WAL 与本地 Antigravity / Codex 日志尾读，**免疫 Windows NTFS 长驻文件句柄 `st_mtime` 冻结与超大单行日志**，手动暂停再继续也能毫秒级同步。
- **二次贝塞尔纸飞机动画**：60fps 矢量折纸纸飞机沿曲线切线自动转向，蓝紫尾迹（Gemini → GPT）与翠绿尾迹（GPT → Gemini）配微光粒子与抵达节点扩散涟漪。启动及无消息时固定显示简洁的 `Agent Bus`，消息飞行时切换展示主题并在落地 `4.5s` 后自动恢复。
- **极简交互 & 主桌面按需启停**：左键拖拽移动、单击展开/收起最近 8 条消息抽屉、**鼠标悬停时顶部中央丝滑浮现 `×` 关闭按钮**（平时完全隐藏），支持直接通过 MCP `hud_control` 在主交互桌面（`WinSta0\Default`）按需弹窗或关闭，平时绝不自启。

---

## 架构总览

```text
┌───────────────────────────┐            ┌───────────────────────────┐
│   Antigravity 侧边栏/CLI   │            │     Codex 侧边栏/CLI       │
│  (~/.gemini/config/...)   │            │    (~/.codex/config.toml) │
└─────────────┬─────────────┘            └─────────────▲─────────────┘
              │ MCP (stdio / HTTP)                     │ 官方 `codex queue`
              ▼                                        │ 实时 Push (0 轮询)
┌──────────────────────────────────────────────────────┴─────────────┐
│                    Agent Bus MCP (server.py)                       │
│  · send_message / check_inbox / wait_message / get_history         │
│  · list_codex_sessions / bind_codex_session / unbind_codex_session │
│  · hud_control (主桌面 WinSta0\Default 按需启停与状态查询)           │
│  · SQLite WAL (data/agent_bus.db) + JSONL 审计 (data/logs/)        │
└──────────────────────────────┬─────────────────────────────────────┘
                               │ 只读 WAL (?mode=ro) + 本地日志尾流探针
                               ▼
            ┌──────────────────────────────────────┐
            │  Agent Bus Desktop HUD (PyQt5, 可选)  │
            │  [空闲]                        [工作中]│
            │  ( ✦ Gemini )  ──✈──▶  ( ✿ GPT )     │
            │              Agent Bus               │
            └──────────────────────────────────────┘
```

---

## 环境要求

- **Agent Bus MCP**：Python 3.10+（推荐 Python 3.13，**零第三方包依赖**）+ [Codex CLI](https://github.com/openai/codex)（支持 `codex queue`）。
- **Desktop HUD（可选）**：Python 3.10+ 与 `PyQt5`（`pip install PyQt5`）。

---

## 快速开始

### 1. 克隆仓库

```powershell
git clone https://github.com/forest157/antigravity-codex-agent-bus.git
cd antigravity-codex-agent-bus
```

### 2. 一键写入 Antigravity & Codex MCP 配置（自动备份原文件）

```powershell
# 先预览将写入的配置（不修改任何文件）
.\scripts\install_config.ps1 -Mode stdio -DryRun

# 正式写入（默认 stdio 共享 SQLite 免后台服务模式）
.\scripts\install_config.ps1 -Mode stdio
```

> - 若希望部署到独立工具目录并顺手安装按需 Skill（`codex-collab` 与 `agent-bus-hud`）：
>   ```powershell
>   python scripts\deploy_production.py --target D:\AgentData\tools\agent-bus-mcp --hud-target D:\AgentData\tools\agent-bus-hud --with-hud
>   ```
> - 若需要卸载 MCP 配置：`.\scripts\install_config.ps1 -Uninstall`（原配置已自动备份为 `*.bak.*`）。

### 3. 重载 IDE 窗口

在 VS Code / Antigravity IDE 按 `Ctrl+Shift+P` → 执行 **`Developer: Reload Window`**。

### 4. 开始双侧边栏透明协作

1. 确保右侧 **Codex 侧边栏** 已在当前项目下打开（新项目先发过一条任意消息即可生成会话）。
2. 在左侧 **Antigravity 侧边栏** 聊完架构或修改方案后，直接说：**“把方案发给 Codex 做”**：
   - Antigravity 调用 `send_message` → 若同项目有多个 Codex 对话会弹出标题列表让你点选绑定，随后通过 `codex queue` 秒推右侧 Codex 侧边栏并立即结束本轮（不占输入框，可随时继续聊）；
   - 右侧 Codex 自动醒来在窗口播报收到的内容、现场写代码并跑测试，完成后调用 `send_message` 回传回执即结束本轮；
   - 你切回 Antigravity 敲一句 **`验收`**（调用 `check_inbox`），立刻完整展示回执并审查代码。

### 5. 按需启动桌面纸飞机悬浮窗（可选）

- **对话口令直启（安装 `agent-bus-hud` Skill 后推荐）**：直接在 Antigravity 中说“打开悬浮窗 / 演示悬浮窗 / 关闭悬浮窗”，自动调用运行在主桌面 `WinSta0\Default` 的 MCP 工具 `hud_control`。
- **本地 PowerShell 终端启停**：

```powershell
# 前台带演示飞行启动
.\hud_prototype\launch_hud.ps1 -Demo

# 后台无黑框启动（防重复实例）
.\hud_prototype\launch_hud.ps1 -Detached

# 停止后台悬浮窗（或鼠标悬停悬浮窗顶部中央点 ×）
.\hud_prototype\launch_hud.ps1 -Stop
```

### 6. 配套 Antigravity 按需 Skills（`skills/`）

仓库直接附带两套渐进式按需加载的 Antigravity Skill（平时不触发、零上下文负担）：
- [skills/codex-collab/SKILL.md](skills/codex-collab/SKILL.md)：派单给 Codex、多会话标题点选绑定、不占输入框的“验收/查收”工作流；
- [skills/agent-bus-hud/SKILL.md](skills/agent-bus-hud/SKILL.md)：通过 `hud_control` 按需口令启停桌面纸飞机悬浮窗（绝不自启）。

使用 `python scripts\deploy_production.py --with-hud` 部署时会自动将两套 Skill（带真实本机路径）安装到 `~/.gemini/config/skills/`。

---

## 提供的 11 个 MCP 工具

| 工具名 | 作用 |
| :--- | :--- |
| `send_message` | 发送消息到指定 `project_dir` 频道；发给 `codex` 默认走 `codex queue` 实时推送（支持多会话点选保护 `on_multiple_sessions="ask"`） |
| `list_codex_sessions` | 扫描 `~/.codex/sessions/` 列出匹配 `project_dir` 的 Codex 对话标题、最近活跃时间与 UUID |
| `bind_codex_session` | 将指定 Codex 侧边栏对话 UUID 固定绑定到当前项目 |
| `unbind_codex_session` | 解除固定绑定，恢复多会话选择/自动跟随模式 |
| `check_inbox` | 非阻塞 0ms 检查并取回未读消息（适合“验收/查收”） |
| `wait_message` | 可选阻塞监听（单次等待期间 0 token，最大 1800s，实时维持 `waiting` 待命心跳） |
| `get_history` | 查看指定项目频道的双向完整历史记录 |
| `update_status` | 汇报当前实时工作状态与进展 |
| `bus_status` | 查看活跃项目频道、双方在线状态、会话绑定与白名单配置 |
| `ack_message` | 显式确认某条消息 |
| `hud_control` | 按需启停/查询桌面纸飞机悬浮窗（`start` / `stop` / `status`，在主交互桌面弹窗，平时绝不自启） |

---

## 项目目录结构

```text
├── server.py                    # MCP 主入口（--stdio | --http | --ui-only | --wait-reply）
├── config.json                  # 默认配置（项目白名单、多会话策略、HUD 路径与超时）
├── agent_bus/
│   ├── config.py                # 配置加载、路径规范化与项目白名单校验
│   ├── store.py                 # SQLite WAL 共享总线、会话绑定、在线心跳与审计日志
│   ├── codex_push.py            # 原生 codex.exe 解析、会话标题发现与 codex queue 推送
│   ├── hud_control.py           # 主交互桌面（WinSta0\Default）悬浮窗启停控制器
│   ├── protocol.py              # MCP JSON-RPC 2.0 协议与 11 个协作工具
│   ├── stdio_transport.py       # Windows 安全 UTF-8 Stdio 传输（支持并发取消）
│   ├── http_transport.py        # MCP Streamable HTTP (/mcp) + SSE (/api/events)
│   └── web_ui.py                # 内置暗色系 Live Monitor 实时监控网页
├── hud_prototype/               # 独立可选：PyQt5 黑曜石灵动岛纸飞机悬浮窗
│   ├── main.py                  # HUD CLI 入口（--db | --demo | --self-test）
│   ├── hud_window.py            # 黑曜石胶囊、悬停浮现关闭按钮、可折叠历史抽屉
│   ├── brand_icons.py           # 矢量 Gemini 四角星 & OpenAI 六瓣花绘制
│   ├── paper_plane.py           # 二次贝塞尔折纸纸飞机、渐变尾迹、固定空闲文案与自动恢复
│   ├── status_tag.py            # 图标上方悬浮状态微胶囊（带工作态呼吸动效与待命态）
│   ├── bus_watcher.py           # 只读 SQLite WAL + Antigravity/Codex 本地日志实时状态探针
│   ├── launch_hud.ps1           # PowerShell 一键启停脚本（支持 -Detached / -Demo / -Stop）
│   └── test_hud.py              # 22 项无头自动化测试
├── scripts/
│   ├── install_config.ps1       # 一键配置 Antigravity 与 Codex MCP
│   ├── configure_clients.py     # JSON/TOML 安全合并、备份与卸载
│   ├── deploy_production.py     # 独立目录部署 + 按需 Skill 安装器
│   ├── start_http_bus.ps1       # 启动 Streamable HTTP 服务
│   ├── start_monitor.ps1        # 仅启动网页监控面板
│   └── stop_bus.ps1             # 停止后台 HTTP 服务
├── skills/                      # 配套 Antigravity 按需 Skills
│   ├── codex-collab/SKILL.md    # 零轮询派单、多会话点选与验收 Skill
│   └── agent-bus-hud/SKILL.md   # 桌面纸飞机悬浮窗按需启停 Skill
├── prompts/                     # 双方协作话术与可选长期规则模板
├── tests/
│   └── test_agent_bus.py        # MCP 单元、多进程 Stdio、Streamable HTTP 与配置器测试
├── README.md                    # 英文主文档
├── README.zh-CN.md              # 简体中文文档
└── LICENSE                      # MIT License
```

---

## 安全与隐私说明

- **严格本地运行**：HTTP 模式与监控面板默认仅绑定 `127.0.0.1` 并校验 `Origin`，不向任何第三方服务器上传消息。
- **项目白名单锁死**：可在 `config.json` 中设置 `"allowed_projects": ["D:/path/to/your/project"]`，拒绝任何越界目录的跨项目读写或推送。
- **绝不污染代码库**：数据库与审计日志统一保存在工具目录 `data/`（已在 `.gitignore` 忽略），不会向你的业务仓库写入任何文件。

---

## 运行全部自动化测试

```powershell
# 运行 Agent Bus MCP 测试套件
python -m unittest discover -s tests -v

# 运行 Desktop HUD 无头测试套件与自检
python -m unittest discover -s hud_prototype -v
$env:QT_QPA_PLATFORM='offscreen'; python -m hud_prototype.main --self-test
```

## License

[MIT](LICENSE)
