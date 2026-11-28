# Agent Bus MCP + Desktop Floating HUD

<p align="center">
  <b>English</b> | <a href="README.zh-CN.md">简体中文</a>
</p>

> **Zero-polling, transparent side-by-side collaboration between Antigravity (Gemini) and Codex (GPT) inside the same IDE window, paired with an optional Dynamic-Island-style paper-plane desktop HUD.**

[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP Protocol](https://img.shields.io/badge/MCP-Stdio%20%7C%20Streamable%20HTTP-10A37F)](https://modelcontextprotocol.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

<p align="center">
  <img src="docs/images/hud-preview.png" alt="Agent Bus Desktop Floating HUD Preview — Idle, Gemini ↔ GPT Paper-Plane Flights, and Recent-Message Drawer" width="880" />
</p>

This repository provides two decoupled, on-demand local collaboration tools:

1. **Agent Bus MCP** (`agent_bus/` + `server.py`): A zero-dependency local MCP collaboration bus connecting **Antigravity** and **Codex** (compatible with **VS Code / Antigravity IDE sidebars, desktop apps, and CLI**). Powered by official `codex queue`, it delivers messages in real time with **zero idle polling and zero wasted tokens**.
2. **Agent Bus Desktop HUD** (`hud_prototype/`): An obsidian Dynamic-Island-style floating desktop widget (pure PyQt5 vector rendering, inspired by [agent-hud-open](https://github.com/jazzenchen/agent-hud-open)) that watches SQLite WAL + local transcripts read-only and visualizes **Gemini 4-point star ↔ origami paper plane ↔ OpenAI 6-petal blossom** activity in real time.

---

## Key Features

### 1. Agent Bus MCP (Zero-Polling Dual-Agent Bus)
- **Native Zero-Polling Push**: When Antigravity calls `send_message`, the bus invokes the native `codex queue --thread <UUID> --message ...` binary to push instructions directly into an idle Codex sidebar session — waking it immediately without holding any background loops or wasting tokens when idle.
- **Full Transparency (No Opaque Subprocess Wrappers)**: The receiving agent prints the incoming task visibly inside its native sidebar and runs edits/tests live so you can watch every step or chime in at any time.
- **Multi-Session Title Picker & Persistent Binding**: Automatically parses Codex rollout titles under `~/.codex/sessions/` (skipping system wrapper tags and subagent sessions). When multiple unbound sessions exist for the same workspace, it pauses and returns candidate titles + timestamps (`NEEDS_SESSION_CHOICE`) for interactive selection, then persists the binding (with `unbind_codex_session` to release anytime).
- **Strict Workspace Isolation & Zero Repo Pollution**: Canonicalizes Windows path casing/slashes and supports an explicit `allowed_projects` allowlist in `config.json`. All SQLite WAL state and JSONL audit logs live inside the tool directory (`data/`), never writing temporary files into your business repos or creating sessions on `C:`.
- **Dual Transports (Zero Daemon by Default)**:
  - **Shared SQLite WAL Stdio Mode (Recommended)**: Auto-managed by MCP clients with cross-process SQLite WAL sharing — no persistent background server required.
  - **Streamable HTTP Mode**: Exposes standard `/mcp` plus a built-in dark **Live Monitor** web dashboard (`http://127.0.0.1:8765/`).
- **Zero Third-Party Dependencies**: The MCP server uses only the Python 3.10+ standard library.

### 2. Agent Bus Desktop HUD (Dynamic-Island Paper-Plane Widget)
- **Obsidian Glass Capsule**: `356×48` frameless always-on-top translucent capsule with `10px` soft drop shadow, subtle glass rim highlight, and crisp HiDPI rendering (125% / 150%+ scaling on Windows).
- **Pure Vector Brand Icons**: Left **Google Gemini gradient 4-point sparkle**, right **OpenAI/GPT 6-petal interlaced blossom** drawn with `QPainterPath`.
- **Live Status Micro-Pills**: Floating status pills directly above each icon display `工作中` (amber 1.8s breathing pulse) / `待命` (emerald, preserved during `wait_message`, `--wait-reply`, `ask_question`, or approval prompts) / `空闲` / `离线`. Reads both SQLite WAL and local Antigravity/Codex transcript tails (resilient to Windows NTFS frozen `st_mtime` on long-lived Codex handles and oversized JSONL lines).
- **Quadratic Bézier Paper-Plane Flight**: 60fps vector origami plane auto-aligned to curve tangent, with indigo-violet trail (Gemini → GPT) and emerald trail (GPT → Gemini), sparkle particles, and arrival ripple rings. Displays a clean fixed `Agent Bus` label when idle, switches to the live message subject during flight, and reverts cleanly after 4.5s.
- **Minimal Interactions & On-Demand Launch**: Drag to reposition, click to expand/collapse the recent 8-message drawer, hover to reveal the subtle top-center `×` close button (completely hidden at rest), and launch/stop directly on the Windows interactive desktop (`WinSta0\Default`) via MCP `hud_control` — never auto-started.

---

## Architecture

```text
┌───────────────────────────┐            ┌───────────────────────────┐
│  Antigravity Sidebar/CLI  │            │     Codex Sidebar/CLI     │
│  (~/.gemini/config/...)   │            │   (~/.codex/config.toml)  │
└─────────────┬─────────────┘            └─────────────▲─────────────┘
              │ MCP (stdio / HTTP)                     │ Native `codex queue`
              ▼                                        │ Real-time Push (0 polling)
┌──────────────────────────────────────────────────────┴─────────────┐
│                    Agent Bus MCP (server.py)                       │
│  · send_message / check_inbox / wait_message / get_history         │
│  · list_codex_sessions / bind_codex_session / unbind_codex_session │
│  · hud_control (on-demand WinSta0\Default HUD start / stop / stat) │
│  · SQLite WAL (data/agent_bus.db) + JSONL Audit (data/logs/)       │
└──────────────────────────────┬─────────────────────────────────────┘
                               │ Read-only WAL (?mode=ro) + Transcript Tail
                               ▼
            ┌──────────────────────────────────────┐
            │  Agent Bus Desktop HUD (PyQt5, opt.) │
            │  [空闲]                        [工作中]│
            │  ( ✦ Gemini )  ──✈──▶  ( ✿ GPT )     │
            │              Agent Bus               │
            └──────────────────────────────────────┘
```

---

## Requirements

- **Agent Bus MCP**: Python 3.10+ (3.13 recommended, **zero third-party packages**) + [Codex CLI](https://github.com/openai/codex) with `codex queue` support.
- **Desktop HUD (Optional)**: Python 3.10+ and `PyQt5` (`pip install PyQt5`).

---

## Quick Start

### 1. Clone the Repository

```powershell
git clone https://github.com/forest157/antigravity-codex-agent-bus.git
cd antigravity-codex-agent-bus
```

### 2. Configure Antigravity & Codex MCP (Auto-Backs Up Existing Configs)

```powershell
# Preview config changes without modifying any files
.\scripts\install_config.ps1 -Mode stdio -DryRun

# Apply configuration (default zero-daemon stdio mode over shared SQLite WAL)
.\scripts\install_config.ps1 -Mode stdio
```

> - To deploy to a standalone tools directory and install the companion on-demand Skills (`codex-collab` & `agent-bus-hud`):
>   ```powershell
>   python scripts\deploy_production.py --target D:\AgentData\tools\agent-bus-mcp --hud-target D:\AgentData\tools\agent-bus-hud --with-hud
>   ```
> - To uninstall MCP configuration: `.\scripts\install_config.ps1 -Uninstall` (backups are saved as `*.bak.*`).

### 3. Reload the IDE Window

In VS Code / Antigravity IDE, press `Ctrl+Shift+P` and run **`Developer: Reload Window`**.

### 4. Collaborate Across Sidebars

1. Keep the **Codex sidebar** open in the current project workspace (send any initial message once for a brand-new project to create a session).
2. After designing a plan in the **Antigravity sidebar**, simply tell Antigravity: **"Send this plan to Codex"**:
   - Antigravity calls `send_message` — if multiple unbound Codex sessions exist in the workspace, it prompts you to pick one by title and binds it, then pushes via `codex queue` and finishes its turn immediately (keeping the chat input free).
   - Codex wakes up automatically in the right sidebar, announces the incoming task, implements changes, runs tests, and replies via `send_message`.
   - Back in Antigravity, ask to **"review / check inbox"** (`check_inbox`) to display the full report and verify changes.

### 5. Launch the Desktop Floating HUD On Demand (Optional)

- **Via chat (recommended when `agent-bus-hud` skill is installed)**: Simply say `"Open floating HUD"` / `"Demo floating HUD"` / `"Close floating HUD"` (invokes MCP `hud_control` directly on `WinSta0\Default`).
- **Via PowerShell terminal**:

```powershell
# Launch in foreground with a two-way paper-plane demo
.\hud_prototype\launch_hud.ps1 -Demo

# Launch detached without a console window (single-instance safe)
.\hud_prototype\launch_hud.ps1 -Detached

# Stop the floating HUD (or hover the top-center of the HUD and click ×)
.\hud_prototype\launch_hud.ps1 -Stop
```

### 6. Companion On-Demand Skills (`skills/`)

Two progressively loaded Antigravity Skills are included (never auto-triggered, zero idle context overhead):
- [skills/codex-collab/SKILL.md](skills/codex-collab/SKILL.md): Zero-polling task dispatch to Codex, interactive multi-session binding, and non-blocking review workflow.
- [skills/agent-bus-hud/SKILL.md](skills/agent-bus-hud/SKILL.md): On-demand start, demo, status check, and stop for the floating HUD via `hud_control`.

Running `python scripts\deploy_production.py --with-hud` automatically installs both Skills (configured with your local paths) into `~/.gemini/config/skills/`.

---

## MCP Tools (11 Total)

| Tool | Description |
| :--- | :--- |
| `send_message` | Send a message to a `project_dir` channel; messages to `codex` default to real-time `codex queue` push (with `on_multiple_sessions="ask"` protection) |
| `list_codex_sessions` | Scan `~/.codex/sessions/` and list matching Codex conversation titles, timestamps, and UUIDs for a `project_dir` |
| `bind_codex_session` | Bind a specific Codex sidebar session UUID to a project directory |
| `unbind_codex_session` | Remove a project's pinned session binding to restore interactive selection / auto-follow |
| `check_inbox` | Non-blocking instant check & fetch of unread messages (ideal for reviewing results) |
| `wait_message` | Optional blocking wait (0 LLM tokens while waiting, up to 1800s, live `waiting` heartbeat) |
| `get_history` | Inspect bidirectional message history for a project channel |
| `update_status` | Publish current agent state and progress detail |
| `bus_status` | Inspect active channels, peer presence, session bindings, and allowlist configuration |
| `ack_message` | Explicitly acknowledge a message by ID |
| `hud_control` | On-demand `start` / `stop` / `status` controller for the desktop HUD on `WinSta0\Default` |

---

## Repository Layout

```text
├── server.py                    # MCP entrypoint (--stdio | --http | --ui-only | --wait-reply)
├── config.json                  # Default config (allowlist, multi-session policy, HUD path, timeouts)
├── agent_bus/
│   ├── config.py                # Config loader, path canonicalization, and allowlist enforcement
│   ├── store.py                 # SQLite WAL shared bus, session bindings, presence, JSONL audit logs
│   ├── codex_push.py            # Native codex.exe resolver, session title discovery, codex queue push
│   ├── hud_control.py           # Interactive desktop (WinSta0\Default) HUD lifecycle controller
│   ├── protocol.py              # MCP JSON-RPC 2.0 handler and 11 collaboration tools
│   ├── stdio_transport.py       # Windows-safe UTF-8 Stdio transport with concurrent cancellation
│   ├── http_transport.py        # MCP Streamable HTTP (/mcp) + SSE (/api/events)
│   └── web_ui.py                # Built-in dark Live Monitor dashboard
├── hud_prototype/               # Standalone optional PyQt5 Dynamic-Island desktop HUD
│   ├── main.py                  # HUD CLI entrypoint (--db | --demo | --self-test)
│   ├── hud_window.py            # Obsidian capsule, hover-reveal close button, collapsible history drawer
│   ├── brand_icons.py           # Vector Gemini 4-point star & OpenAI 6-petal blossom renderer
│   ├── paper_plane.py           # Quadratic Bézier paper plane, trails, arrival ripples, fixed idle label
│   ├── status_tag.py            # Floating status micro-pills with working-state breathing pulse
│   ├── bus_watcher.py           # Read-only WAL + Antigravity/Codex live transcript state watcher
│   ├── launch_hud.ps1           # PowerShell launcher (-Detached / -Demo / -Stop)
│   └── test_hud.py              # 22 headless automated unit & widget tests
├── scripts/
│   ├── install_config.ps1       # One-click Antigravity & Codex MCP configuration installer
│   ├── configure_clients.py     # Safe JSON/TOML merger, automatic backups, and uninstaller
│   ├── deploy_production.py     # Clean standalone deployment + on-demand Skill installer
│   ├── start_http_bus.ps1       # Start Streamable HTTP server
│   ├── start_monitor.ps1        # Start Live Monitor web UI only
│   └── stop_bus.ps1             # Stop background HTTP server
├── skills/                      # Companion on-demand Antigravity Skills
│   ├── codex-collab/SKILL.md    # Zero-polling dispatch, session binding, and review workflow
│   └── agent-bus-hud/SKILL.md   # On-demand desktop HUD start/demo/stop workflow
├── prompts/                     # Collaboration prompt & optional persistent rule templates
├── tests/
│   └── test_agent_bus.py        # MCP unit, multi-process Stdio, Streamable HTTP, and installer tests
├── README.md                    # English documentation
├── README.zh-CN.md              # Simplified Chinese documentation
└── LICENSE                      # MIT License
```

---

## Security & Privacy

- **Strictly Local**: Streamable HTTP mode and Live Monitor bind only to `127.0.0.1` with `Origin` validation; no messages leave your machine.
- **Directory Allowlist**: Set `"allowed_projects": ["D:/path/to/your/project"]` in `config.json` to block cross-project reads, writes, or pushes.
- **Clean Workspaces**: SQLite databases and JSONL audit logs stay inside the tool's `data/` directory (ignored by `.gitignore`), keeping your business repositories spotless.

---

## Running Automated Tests

```powershell
# Run Agent Bus MCP test suite
python -m unittest discover -s tests -v

# Run Desktop HUD headless test suite and self-test
python -m unittest discover -s hud_prototype -v
$env:QT_QPA_PLATFORM='offscreen'; python -m hud_prototype.main --self-test
```

## License

[MIT](LICENSE)
