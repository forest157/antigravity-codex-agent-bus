"""Zero-dependency Dark-Mode Live Monitor HTML page for Agent Bus."""

HTML_PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Agent Bus Live Monitor — Antigravity ↔ Codex</title>
<style>
  :root {
    --bg: #1e1e1e;
    --panel: #252526;
    --panel-2: #2d2d30;
    --border: #3c3c3c;
    --text: #e4e4e7;
    --muted: #9ca3af;
    --agy: #4f9cf9;
    --agy-bg: rgba(79, 156, 249, 0.12);
    --codex: #34d399;
    --codex-bg: rgba(52, 211, 153, 0.12);
    --user: #f59e0b;
    --user-bg: rgba(245, 158, 11, 0.12);
    --warn: #f87171;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif;
    background: var(--bg);
    color: var(--text);
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 16px;
    background: var(--panel);
    border-bottom: 1px solid var(--border);
    gap: 12px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 600;
    font-size: 14px;
  }
  .badge {
    font-size: 11px;
    padding: 2px 8px;
    border-radius: 999px;
    border: 1px solid var(--border);
    color: var(--muted);
  }
  .badge.live { color: var(--codex); border-color: rgba(52,211,153,.4); }
  .badge.err { color: var(--warn); border-color: rgba(248,113,113,.4); }
  main {
    display: flex;
    flex: 1;
    min-height: 0;
  }
  aside {
    width: 280px;
    background: var(--panel);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .aside-head {
    padding: 10px 12px;
    font-size: 12px;
    color: var(--muted);
    border-bottom: 1px solid var(--border);
    display: flex;
    justify-content: space-between;
  }
  .channel-list {
    flex: 1;
    overflow-y: auto;
    padding: 6px;
  }
  .channel-item {
    padding: 10px;
    border-radius: 6px;
    cursor: pointer;
    margin-bottom: 4px;
    border: 1px solid transparent;
  }
  .channel-item:hover { background: var(--panel-2); }
  .channel-item.active {
    background: var(--panel-2);
    border-color: var(--agy);
  }
  .ch-name { font-size: 13px; font-weight: 600; word-break: break-all; }
  .ch-path { font-size: 11px; color: var(--muted); margin-top: 2px; word-break: break-all; }
  .ch-meta { display: flex; gap: 6px; margin-top: 6px; flex-wrap: wrap; font-size: 11px; }
  .pill {
    padding: 1px 6px;
    border-radius: 4px;
    background: #333;
    color: var(--muted);
  }
  .pill.waiting { color: #34d399; background: rgba(52,211,153,.15); }
  .pill.working { color: #fbbf24; background: rgba(251,191,36,.15); }
  .pill.unread { color: #f87171; background: rgba(248,113,113,.15); }

  .content {
    flex: 1;
    display: flex;
    flex-direction: column;
    min-width: 0;
    min-height: 0;
  }
  .statusbar {
    padding: 10px 16px;
    background: #222224;
    border-bottom: 1px solid var(--border);
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    font-size: 12px;
  }
  .peers { display: flex; gap: 10px; flex-wrap: wrap; }
  .peer-box {
    padding: 4px 10px;
    border-radius: 6px;
    background: var(--panel-2);
    border: 1px solid var(--border);
  }
  .messages {
    flex: 1;
    overflow-y: auto;
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .empty {
    margin: auto;
    text-align: center;
    color: var(--muted);
    max-width: 480px;
    line-height: 1.7;
    font-size: 13px;
  }
  .msg {
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 12px 14px;
    background: var(--panel);
  }
  .msg.from-antigravity { border-left: 3px solid var(--agy); background: linear-gradient(90deg, var(--agy-bg), var(--panel) 28%); }
  .msg.from-codex { border-left: 3px solid var(--codex); background: linear-gradient(90deg, var(--codex-bg), var(--panel) 28%); }
  .msg.from-user { border-left: 3px solid var(--user); background: linear-gradient(90deg, var(--user-bg), var(--panel) 28%); }
  .msg-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    font-size: 12px;
    color: var(--muted);
    margin-bottom: 6px;
  }
  .route { font-weight: 700; color: var(--text); }
  .subject { font-size: 14px; font-weight: 600; margin-bottom: 6px; }
  .body {
    white-space: pre-wrap;
    word-break: break-word;
    font-family: Consolas, "Cascadia Code", "Microsoft YaHei", monospace;
    font-size: 12.5px;
    line-height: 1.55;
    background: rgba(0, 0, 0, 0.25);
    padding: 10px;
    border-radius: 6px;
    margin: 0;
  }
  .artifacts {
    margin-top: 8px;
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
  }
  .artifact {
    font-size: 11px;
    background: #333;
    padding: 2px 7px;
    border-radius: 4px;
    color: #93c5fd;
  }
  .composer {
    border-top: 1px solid var(--border);
    background: var(--panel);
    padding: 10px 16px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .composer-row {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
  }
  select, input, textarea, button {
    background: var(--bg);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 5px;
    padding: 6px 8px;
    font-size: 12.5px;
    font-family: inherit;
  }
  input.path-input { flex: 1; min-width: 220px; }
  textarea {
    width: 100%;
    min-height: 54px;
    resize: vertical;
  }
  button {
    background: #2563eb;
    border-color: #2563eb;
    color: white;
    cursor: pointer;
    font-weight: 600;
    padding: 6px 14px;
  }
  button:hover { background: #1d4ed8; }
  .hint { font-size: 11px; color: var(--muted); }
</style>
</head>
<body>
<header>
  <div class="brand">
    <span>🔗 Agent Bus Live Monitor</span>
    <span class="badge">Antigravity ↔ Codex</span>
  </div>
  <div style="display:flex;align-items:center;gap:8px;">
    <span id="dbPath" class="hint"></span>
    <span id="connBadge" class="badge">连接中...</span>
  </div>
</header>

<main>
  <aside>
    <div class="aside-head">
      <span>项目频道（严格按目录隔离）</span>
      <span id="chCount">0</span>
    </div>
    <div id="channelList" class="channel-list"></div>
  </aside>

  <section class="content">
    <div class="statusbar">
      <div id="activeProject" style="font-weight:600;">未选择项目频道</div>
      <div id="peerStatus" class="peers"></div>
    </div>

    <div id="messages" class="messages">
      <div class="empty">
        暂无消息。<br />
        当 Antigravity 与 Codex 通过 MCP 收发指令时，所有对话会实时显示在这里（支持 Stdio 与 Streamable HTTP 双模式共享数据库）。
      </div>
    </div>

    <form id="composer" class="composer">
      <div class="composer-row">
        <label class="hint">从</label>
        <select id="senderSel">
          <option value="antigravity">antigravity</option>
          <option value="codex">codex</option>
          <option value="user" selected>user (人工插话)</option>
        </select>
        <label class="hint">发给</label>
        <select id="toSel">
          <option value="codex" selected>codex</option>
          <option value="antigravity">antigravity</option>
        </select>
        <input id="projectInput" class="path-input" placeholder="目标项目绝对路径 (如 d:\Projects\...)" />
        <input id="subjectInput" style="width:180px;" placeholder="主题（可选）" />
        <button type="submit">发送消息</button>
      </div>
      <textarea id="contentInput" placeholder="输入消息内容，点击发送可直接唤醒正在 wait_message 待命的侧边栏 Agent..."></textarea>
      <div id="sendFeedback" class="hint"></div>
    </form>
  </section>
</main>

<script>
let state = { channels: [], messages: [] };
let selectedChannelKey = null;
let lastMsgCount = 0;

function esc(s) {
  return String(s ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

function basename(p) {
  const parts = String(p || '').replace(/\\/g, '/').split('/').filter(Boolean);
  return parts[parts.length - 1] || p;
}

function render() {
  document.getElementById('dbPath').textContent = state.db_path ? `DB: ${state.db_path}` : '';
  document.getElementById('chCount').textContent = state.channels.length;

  if (!selectedChannelKey && state.channels.length > 0) {
    selectedChannelKey = state.channels[0].channel_key;
    const inp = document.getElementById('projectInput');
    if (!inp.value) inp.value = state.channels[0].project_dir;
  }

  const listEl = document.getElementById('channelList');
  if (state.channels.length === 0) {
    listEl.innerHTML = '<div style="padding:12px;color:#9ca3af;font-size:12px;">暂无活跃频道</div>';
  } else {
    listEl.innerHTML = state.channels.map(ch => {
      const active = ch.channel_key === selectedChannelKey ? 'active' : '';
      const agy = ch.presence.antigravity?.state || 'offline';
      const cdx = ch.presence.codex?.state || 'offline';
      const unreadTotal = Object.values(ch.pending_by_recipient || {}).reduce((a, b) => a + b, 0);
      return `
        <div class="channel-item ${active}" onclick="selectChannel('${esc(ch.channel_key)}')">
          <div class="ch-name">📁 ${esc(basename(ch.project_dir))}</div>
          <div class="ch-path">${esc(ch.project_dir)}</div>
          <div class="ch-meta">
            <span class="pill ${agy}">AGY: ${esc(agy)}</span>
            <span class="pill ${cdx}">Codex: ${esc(cdx)}</span>
            <span class="pill">共 ${ch.total_messages} 条</span>
            ${unreadTotal > 0 ? `<span class="pill unread">未读 ${unreadTotal}</span>` : ''}
          </div>
        </div>
      `;
    }).join('');
  }

  const activeCh = state.channels.find(c => c.channel_key === selectedChannelKey);
  document.getElementById('activeProject').textContent = activeCh
    ? `当前频道：${activeCh.project_dir}`
    : '未选择项目频道';

  const peerEl = document.getElementById('peerStatus');
  if (activeCh) {
    const roles = ['antigravity', 'codex'];
    peerEl.innerHTML = roles.map(r => {
      const p = activeCh.presence[r] || { state: 'offline', detail: '未上线' };
      const dot = p.state === 'waiting' ? '🟢' : (p.state === 'working' ? '🟡' : '⚪');
      return `<div class="peer-box">${dot} <b>${r}</b>: ${esc(p.state)} <span style="color:#9ca3af;">(${esc(p.detail || '')})</span></div>`;
    }).join('');
  } else {
    peerEl.innerHTML = '';
  }

  const filtered = selectedChannelKey
    ? state.messages.filter(m => m.channel_key === selectedChannelKey)
    : state.messages;

  const msgEl = document.getElementById('messages');
  const nearBottom = msgEl.scrollHeight - msgEl.scrollTop - msgEl.clientHeight < 80;

  if (filtered.length === 0) {
    msgEl.innerHTML = `<div class="empty">当前频道暂无消息。<br/>Antigravity 与 Codex 互发消息后将自动实时出现在此处。</div>`;
  } else {
    msgEl.innerHTML = filtered.map(m => {
      const cls = `from-${m.sender}`;
      const statusTag = m.status === 'pending' ? '⏳ 待读取' : (m.status === 'acknowledged' ? '✅ 已确认' : '📬 已送达');
      const arts = (m.artifacts || []).length
        ? `<div class="artifacts">${m.artifacts.map(a => `<span class="artifact">📄 ${esc(a)}</span>`).join('')}</div>`
        : '';
      return `
        <div class="msg ${cls}">
          <div class="msg-head">
            <span class="route">#${m.id} ${esc(m.sender)} → ${esc(m.recipient)} · ${esc(m.msg_type)}</span>
            <span>${m.task_id ? `任务 ${esc(m.task_id)} · ` : ''}${statusTag} · ${esc(m.created_at)}</span>
          </div>
          <div class="subject">${esc(m.subject)}</div>
          <pre class="body">${esc(m.content)}</pre>
          ${arts}
        </div>
      `;
    }).join('');
    if (nearBottom || filtered.length !== lastMsgCount) {
      msgEl.scrollTop = msgEl.scrollHeight;
    }
    lastMsgCount = filtered.length;
  }
}

window.selectChannel = function(key) {
  selectedChannelKey = key;
  const ch = state.channels.find(c => c.channel_key === key);
  if (ch) document.getElementById('projectInput').value = ch.project_dir;
  render();
};

async function loadState() {
  const resp = await fetch('/api/state');
  state = await resp.json();
  render();
}

function connectSSE() {
  const badge = document.getElementById('connBadge');
  const es = new EventSource('/api/events');
  es.onopen = () => {
    badge.textContent = '实时连接中';
    badge.className = 'badge live';
  };
  es.onmessage = (ev) => {
    try {
      state = JSON.parse(ev.data);
      render();
    } catch {}
  };
  es.onerror = () => {
    badge.textContent = '重连中...';
    badge.className = 'badge err';
  };
}

document.getElementById('composer').addEventListener('submit', async (e) => {
  e.preventDefault();
  const fb = document.getElementById('sendFeedback');
  const project_dir = document.getElementById('projectInput').value.trim();
  const content = document.getElementById('contentInput').value.trim();
  const subject = document.getElementById('subjectInput').value.trim();
  const sender = document.getElementById('senderSel').value;
  const to = document.getElementById('toSel').value;
  if (!project_dir || !content) {
    fb.textContent = '请填写目标项目绝对路径与消息内容。';
    return;
  }
  fb.textContent = '发送中...';
  try {
    const resp = await fetch('/api/send', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ project_dir, sender, to, subject, content, msg_type: 'task' })
    });
    const data = await resp.json();
    if (!resp.ok) {
      fb.textContent = '❌ ' + (data.error || resp.statusText);
    } else {
      fb.textContent = `✅ 已发送 #${data.message.id}（对方状态: ${data.peer_presence.state}）`;
      document.getElementById('contentInput').value = '';
      document.getElementById('subjectInput').value = '';
      selectedChannelKey = data.message.channel_key;
      await loadState();
    }
  } catch (err) {
    fb.textContent = '❌ 发送失败: ' + err;
  }
});

loadState();
connectSSE();
</script>
</body>
</html>
"""
