param(
    [string]$HostAddr = "127.0.0.1",
    [int]$Port = 8765,
    [switch]$Background
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$ServerPy = Join-Path $RepoRoot "server.py"
$PidFile = Join-Path $RepoRoot "data\agent_bus.pid"
$LogOut = Join-Path $RepoRoot "data\http_server.out.log"
$LogErr = Join-Path $RepoRoot "data\http_server.err.log"
$PyExe = (Get-Command python -ErrorAction Stop).Source

New-Item -ItemType Directory -Force -Path (Join-Path $RepoRoot "data") | Out-Null

$ArgsList = @($ServerPy, "--http", "--host", $HostAddr, "--port", "$Port", "--pid-file", $PidFile)

if ($Background) {
    $proc = Start-Process -FilePath $PyExe -ArgumentList $ArgsList -WindowStyle Hidden -RedirectStandardOutput $LogOut -RedirectStandardError $LogErr -PassThru
    Write-Host "✅ Agent Bus HTTP MCP 服务已在后台启动 (PID: $($proc.Id))"
    Write-Host "   实时监控面板 : http://${HostAddr}:${Port}/"
    Write-Host "   MCP (AGY)    : http://${HostAddr}:${Port}/mcp?role=antigravity"
    Write-Host "   MCP (Codex)  : http://${HostAddr}:${Port}/mcp?role=codex"
    Write-Host "   停止命令     : .\scripts\stop_bus.ps1"
} else {
    & $PyExe @ArgsList
}
