param(
    [ValidateSet("stdio", "http")]
    [string]$Mode = "stdio",
    [string]$HostAddr = "127.0.0.1",
    [int]$Port = 8765,
    [string]$ServerName = "agent-bus",
    [switch]$DryRun,
    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$PyCmd = Get-Command python -ErrorAction Stop
$PyExe = $PyCmd.Source

$ArgsList = @(
    (Join-Path $PSScriptRoot "configure_clients.py"),
    "--mode", $Mode,
    "--host", $HostAddr,
    "--port", "$Port",
    "--server-name", $ServerName,
    "--python-exe", $PyExe
)
if ($DryRun) { $ArgsList += "--dry-run" }
if ($Uninstall) { $ArgsList += "--uninstall" }

& $PyExe @ArgsList
