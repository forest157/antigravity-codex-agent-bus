$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PidFile = Join-Path $RepoRoot "data\agent_bus.pid"

if (-not (Test-Path $PidFile)) {
    Write-Host "ℹ️ 未找到运行中的 PID 文件 ($PidFile)。"
    exit 0
}

$TargetPid = (Get-Content $PidFile -Raw).Trim()
if ($TargetPid -match '^\d+$') {
    $proc = Get-Process -Id ([int]$TargetPid) -ErrorAction SilentlyContinue
    if ($proc) {
        Stop-Process -Id $proc.Id -Force
        Write-Host "✅ 已停止 Agent Bus 服务 (PID: $TargetPid)。"
    } else {
        Write-Host "ℹ️ 进程 PID $TargetPid 已不存在，清理残留 PID 文件。"
    }
}
Remove-Item -Force -ErrorAction SilentlyContinue $PidFile
