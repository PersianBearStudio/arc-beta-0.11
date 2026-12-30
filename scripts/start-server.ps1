<#
.SYNOPSIS
    Start the A.R.C server detached, so it keeps running independently.

.DESCRIPTION
    A server attached to another process's console dies when that process ends.
    This starts it as its own hidden process, waits for /api/health, and reports the
    URL and pid. Output is appended to data\logs\server.out.log.

    By default the native Rust core (arc-core.exe) is used when it has been built
    (arc-rs\target\release\arc-core.exe or bin\arc-core.exe); otherwise the Python
    core is started. Pass -Engine python or -Engine rust to force one.

.EXAMPLE
    .\scripts\start-server.ps1
    .\scripts\start-server.ps1 -Port 8761 -Restart
    .\scripts\start-server.ps1 -Engine python
#>
[CmdletBinding()]
param(
    [int]$Port = 8760,
    [string]$HostAddress = "127.0.0.1",
    [switch]$Restart,
    [ValidateSet("auto", "rust", "python")]
    [string]$Engine = "auto"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
$rustCandidates = @(
    (Join-Path $root "bin\arc-core.exe"),
    (Join-Path $root "arc-rs\target\release\arc-core.exe")
)
$rust = $rustCandidates | Where-Object { Test-Path $_ } | Select-Object -First 1

if ($Engine -eq "auto") {
    $Engine = if ($rust) { "rust" } else { "python" }
}
if ($Engine -eq "rust" -and -not $rust) {
    throw "The Rust core is not built. Run .\scripts\build-core.ps1 first (or pass -Engine python)."
}
if ($Engine -eq "python" -and -not (Test-Path $python)) {
    throw "The virtual environment is missing. Run .\scripts\bootstrap.ps1 first."
}

function Get-Listener([int]$port) {
    Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
}

$existing = Get-Listener $Port
if ($existing) {
    if (-not $Restart) {
        Write-Host "A.R.C is already listening on port $Port (pid $($existing.OwningProcess))." -ForegroundColor Yellow
        Write-Host "Use -Restart to replace it." -ForegroundColor DarkGray
        exit 0
    }
    foreach ($connection in $existing) {
        Stop-Process -Id $connection.OwningProcess -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
}

$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir "server.out.log"
$errLog = Join-Path $logDir "server.err.log"

$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

if ($Engine -eq "rust") {
    $process = Start-Process -FilePath $rust `
        -ArgumentList @("serve", "--host", $HostAddress, "--port", $Port) `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog `
        -PassThru
    Write-Host "A.R.C native core (Rust) starting (pid $($process.Id)) …" -ForegroundColor Cyan
} else {
    $process = Start-Process -FilePath $python `
        -ArgumentList @("-m", "arc", "serve", "--host", $HostAddress, "--port", $Port) `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput $outLog `
        -RedirectStandardError $errLog `
        -PassThru
    Write-Host "A.R.C starting (pid $($process.Id)) …" -ForegroundColor Cyan
}

$deadline = (Get-Date).AddSeconds(60)
while ((Get-Date) -lt $deadline) {
    try {
        $response = Invoke-RestMethod -Uri "http://${HostAddress}:${Port}/api/health" -TimeoutSec 3
        Write-Host "A.R.C is up: http://${HostAddress}:${Port}/ui/  (tools: $($response.tools), engine: $($response.engine))" -ForegroundColor Green
        Write-Host "logs: $outLog" -ForegroundColor DarkGray
        exit 0
    } catch {
        if ($process.HasExited) {
            Write-Host "The server exited immediately. Last lines of the error log:" -ForegroundColor Red
            Get-Content $errLog -Tail 20 -ErrorAction SilentlyContinue
            exit 1
        }
        Start-Sleep -Milliseconds 700
    }
}

Write-Host "The server did not become healthy within 60s. Check $outLog" -ForegroundColor Red
exit 1
