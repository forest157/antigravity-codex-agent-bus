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

function Resolve-PyQtPython {
    param(
        [string]$ExePath,
        [string[]]$PrefixArgs = @()
    )
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $probeCode = 'import sys; from PyQt5 import QtCore; assert sys.version_info >= (3, 10); print(sys.executable)'
        $out = & $ExePath @PrefixArgs -c $probeCode 2>$null
        if ($LASTEXITCODE -eq 0 -and $out) {
            return ($out | Select-Object -First 1).Trim()
        }
    } catch {
        return $null
    } finally {
        $ErrorActionPreference = $prev
    }
    return $null
}

$pythonExe = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    $pythonExe = Resolve-PyQtPython -ExePath 'py' -PrefixArgs @('-3')
}
if (-not $pythonExe) {
    foreach ($cmd in @(Get-Command -All python -ErrorAction SilentlyContinue)) {
        $pythonExe = Resolve-PyQtPython -ExePath $cmd.Source
        if ($pythonExe) { break }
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
