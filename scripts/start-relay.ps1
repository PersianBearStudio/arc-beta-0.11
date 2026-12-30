<#
.SYNOPSIS
    Start the A.R.C relay on this machine so the app can use your model key without exposing it.

.DESCRIPTION
    The relay (relay\server.py) holds NVIDIA_API_KEY server-side and only exposes an
    OpenAI-compatible endpoint guarded by a public client token plus rate limits.
    Secrets and limits live in data\relay\relay.env (git-ignored). The process runs
    hidden on 127.0.0.1:<port>; publish it with Tailscale Funnel (see relay\README.md)
    or any tunnel/reverse proxy.

.EXAMPLE
    .\scripts\start-relay.ps1
    .\scripts\start-relay.ps1 -Port 8787 -Restart
#>
[CmdletBinding()]
param(
    [int]$Port = 8787,
    [switch]$Restart
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
$relayScript = Join-Path $root "relay\server.py"
$relayDir = Join-Path $root "data\relay"
$envFile = Join-Path $relayDir "relay.env"
if (-not (Test-Path $python)) { throw "The virtual environment is missing. Run .\scripts\install.ps1 first." }
if (-not (Test-Path $relayScript)) { throw "relay\server.py was not found at $relayScript" }
if (-not (Test-Path $envFile)) {
    throw "relay.env was not found at $envFile. Create it with NVIDIA_API_KEY=... and ARC_CLIENT_TOKEN=... (see relay\README.md)."
}

$vars = @{}
foreach ($line in Get-Content $envFile) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith("#") -or -not $trimmed.Contains("=")) { continue }
    $key, $value = $trimmed.Split("=", 2)
    $vars[$key.Trim()] = $value.Trim()
}
if (-not $vars.ContainsKey("ARC_PORT")) { $vars["ARC_PORT"] = "$Port" }
$listenPort = [int]$vars["ARC_PORT"]

$existing = Get-NetTCPConnection -LocalPort $listenPort -State Listen -ErrorAction SilentlyContinue
if ($existing) {
    if (-not $Restart) {
        Write-Host "The relay is already listening on port $listenPort (pid $($existing[0].OwningProcess)). Use -Restart to replace it." -ForegroundColor Yellow
        exit 0
    }
    foreach ($connection in $existing) { Stop-Process -Id $connection.OwningProcess -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 1
}

foreach ($key in $vars.Keys) { Set-Item -Path "Env:$key" -Value $vars[$key] }

$logDir = Join-Path $root "data\logs"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$outLog = Join-Path $logDir "relay.out.log"
$errLog = Join-Path $logDir "relay.err.log"

$process = Start-Process -FilePath $python `
    -ArgumentList @($relayScript) `
    -WorkingDirectory $root `
    -WindowStyle Hidden `
    -RedirectStandardOutput $outLog `
    -RedirectStandardError $errLog `
    -PassThru
Write-Host "A.R.C relay starting (pid $($process.Id)) ..." -ForegroundColor Cyan

$deadline = (Get-Date).AddSeconds(30)
while ((Get-Date) -lt $deadline) {
    try {
        $health = Invoke-RestMethod -Uri "http://127.0.0.1:$listenPort/health" -TimeoutSec 2
        Write-Host "A.R.C relay is up: http://127.0.0.1:$listenPort  (configured: $($health.configured))" -ForegroundColor Green
        $token = $vars["ARC_CLIENT_TOKEN"]
        Write-Host "client token: $token" -ForegroundColor DarkGray
        Write-Host "publish it publicly with Tailscale Funnel:  tailscale funnel --bg $listenPort" -ForegroundColor Yellow
        Write-Host "logs: $outLog" -ForegroundColor DarkGray
        exit 0
    } catch {
        if ($process.HasExited) {
            Write-Host "The relay exited immediately. Last lines of the error log:" -ForegroundColor Red
            Get-Content $errLog -Tail 20 -ErrorAction SilentlyContinue
            exit 1
        }
        Start-Sleep -Milliseconds 500
    }
}
Write-Host "The relay did not become healthy within 30s. Check $outLog" -ForegroundColor Red
exit 1
