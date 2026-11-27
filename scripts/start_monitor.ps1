param(
    [string]$HostAddr = "127.0.0.1",
    [int]$Port = 8765,
    [switch]$OpenBrowser
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ServerPy = Join-Path $RepoRoot "server.py"
$PidFile = Join-Path $RepoRoot "data\agent_bus.pid"
$PyExe = (Get-Command python -ErrorAction Stop).Source

if ($OpenBrowser) {
    Start-Process "http://${HostAddr}:${Port}/"
}

Write-Host "🖥️ 启动 Agent Bus 实时监控面板 (共享 SQLite 数据库，兼容 Stdio 模式): http://${HostAddr}:${Port}/"
& $PyExe $ServerPy --ui-only --host $HostAddr --port $Port --pid-file $PidFile
