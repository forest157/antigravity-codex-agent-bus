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

# Prevent duplicate HUD instances
if (Test-Path $PidFile) {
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
    if (Test-Path $pythonw) {
        # pythonw.exe is already a GUI subsystem binary (no console); do NOT pass -WindowStyle Hidden
        # because SW_HIDE can hide the initial Qt GUI window on Windows.
        $proc = Start-Process -FilePath $pythonw -ArgumentList $hudArgs -WorkingDirectory $AppRoot -PassThru
    } else {
        $proc = Start-Process -FilePath $pythonExe -ArgumentList $hudArgs -WorkingDirectory $AppRoot -WindowStyle Hidden -PassThru
    }
    Set-Content -Path $PidFile -Value "$($proc.Id)" -Encoding Ascii -NoNewline
    Write-Host "Agent Bus HUD started in background (PID: $($proc.Id))."
    exit 0
}

$pyDir = Split-Path -Parent $pythonExe
$pythonw = Join-Path $pyDir 'pythonw.exe'
Push-Location -LiteralPath $AppRoot
try {
    if (Test-Path $pythonw) {
        $proc = Start-Process -FilePath $pythonw -ArgumentList $hudArgs -WorkingDirectory $AppRoot -PassThru -Wait
        $exitCode = $proc.ExitCode
    } else {
        & $pythonExe @hudArgs
        $exitCode = $LASTEXITCODE
    }
} finally {
    Pop-Location
}
exit $exitCode
