[CmdletBinding()]
param(
    [switch]$Demo,
    [string]$DbPath = 'auto',
    [switch]$Detached,
    [switch]$Stop
)

$ErrorActionPreference = 'Stop'
$AppRoot = Split-Path -Parent $PSScriptRoot
$PidFile = Join-Path $AppRoot 'hud.pid'

if ($Stop) {
    if (-not (Test-Path $PidFile)) {
        Write-Host 'HUD is not running (no hud.pid found).'
        exit 0
    }
    $targetPid = (Get-Content $PidFile -Raw).Trim()
    if ($targetPid -match '^\d+$') {
        $proc = Get-Process -Id ([int]$targetPid) -ErrorAction SilentlyContinue
        if ($proc) {
            Stop-Process -Id $proc.Id -Force
            Write-Host "Stopped Agent Bus HUD (PID: $targetPid)."
        }
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $PidFile
    exit 0
}

if ($DbPath -ne 'auto') {
    $DbPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DbPath)
}

# Prevent duplicate detached HUD instances
if ($Detached -and (Test-Path $PidFile)) {
    $existingPid = (Get-Content $PidFile -Raw).Trim()
    if ($existingPid -match '^\d+$') {
        $existing = Get-Process -Id ([int]$existingPid) -ErrorAction SilentlyContinue
        if ($existing) {
            Write-Host "Agent Bus HUD is already running (PID: $existingPid)."
            exit 0
        }
    }
    Remove-Item -Force -ErrorAction SilentlyContinue $PidFile
}

$probe = @'
import sys
try:
    from PyQt5 import QtCore
except ImportError:
    sys.exit(1)
sys.exit(0 if sys.version_info >= (3, 10) else 1)
'@

$pythonExe = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $resolved = & py -3 -c "import sys; from PyQt5 import QtCore; print(sys.executable)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $resolved) {
        $pythonExe = ($resolved | Select-Object -First 1).Trim()
    }
}
if (-not $pythonExe) {
    foreach ($cmd in @(Get-Command -All python -ErrorAction SilentlyContinue)) {
        & $cmd.Source -c $probe 2>$null
        if ($LASTEXITCODE -eq 0) {
            $pythonExe = $cmd.Source
            break
        }
    }
}
if (-not $pythonExe) {
    throw 'Python 3.10+ with PyQt5 was not found on PATH or via py launcher.'
}

$hudArgs = @('-m', 'hud_prototype.main', '--db', $DbPath)
if ($Demo) { $hudArgs += '--demo' }

if ($Detached) {
    $pyDir = Split-Path -Parent $pythonExe
    $pythonw = Join-Path $pyDir 'pythonw.exe'
    $launchExe = if (Test-Path $pythonw) { $pythonw } else { $pythonExe }
    $proc = Start-Process -FilePath $launchExe -ArgumentList $hudArgs -WorkingDirectory $AppRoot -WindowStyle Hidden -PassThru
    Set-Content -Path $PidFile -Value "$($proc.Id)" -Encoding Ascii -NoNewline
    Write-Host "Agent Bus HUD started in background (PID: $($proc.Id))."
    exit 0
}

Push-Location -LiteralPath $AppRoot
try {
    & $pythonExe @hudArgs
    $exitCode = $LASTEXITCODE
} finally {
    Pop-Location
}
exit $exitCode
