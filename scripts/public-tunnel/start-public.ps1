<#
.SYNOPSIS
    Publish the A.R.C UI on a public HTTPS link through the Cloudflare Worker tunnel.

.DESCRIPTION
    Starts the local connector that dials out to the arc-remote Worker
    (scripts\public-tunnel\worker.js + Durable Object), so the UI is reachable from
    anywhere without port forwarding or admin rights. The Worker URL and its secret
    live in data\tunnel.env (git-ignored); the A.R.C access token from .env stays
    enforced for every non-loopback request, so the printed link carries ?token=...

.EXAMPLE
    .\scripts\public-tunnel\start-public.ps1
    .\scripts\public-tunnel\start-public.ps1 -Port 8760 -Restart
#>
[CmdletBinding()]
param(
    [int]$Port = 8760,
    [switch]$Restart
)

$ErrorActionPreference = "Stop"
$dir = $PSScriptRoot
$root = Split-Path -Parent (Split-Path -Parent $dir)
Set-Location $root

$envFile = Join-Path $root "data\tunnel.env"
if (-not (Test-Path $envFile)) {
    throw "data\tunnel.env was not found. Create it with ARC_TUNNEL_URL=wss://<worker-host>/__tunnel/connect and ARC_TUNNEL_KEY=<secret> (see scripts\public-tunnel\README.md)."
}
$vars = @{}
foreach ($line in Get-Content $envFile) {
    $trimmed = $line.Trim()
    if (-not $trimmed -or $trimmed.StartsWith("#") -or -not $trimmed.Contains("=")) { continue }
    $key, $value = $trimmed.Split("=", 2)
    $vars[$key.Trim()] = $value.Trim()
}
if (-not $vars.ContainsKey("ARC_TUNNEL_URL") -or -not $vars.ContainsKey("ARC_TUNNEL_KEY")) {
    throw "data\tunnel.env must define ARC_TUNNEL_URL and ARC_TUNNEL_KEY."
}

$connector = Join-Path $dir "connector.mjs"
$running = Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like "*public-tunnel*connector.mjs*" }
if ($running -and -not $Restart) {
    Write-Host "The public tunnel connector is already running (pid $($running[0].ProcessId))." -ForegroundColor Yellow
} else {
    if ($running) {
        $running | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Milliseconds 500
    }
    if (-not (Test-Path (Join-Path $dir "node_modules\ws"))) {
        Write-Host "Installing the connector dependency (ws) ..." -ForegroundColor DarkGray
        & npm install --prefix $dir --no-audit --no-fund | Out-Null
    }
    $nodeCmd = Get-Command node -ErrorAction SilentlyContinue
    if (-not $nodeCmd) { throw "Node.js 20+ is required for the tunnel connector." }
    $env:ARC_TUNNEL_URL = $vars["ARC_TUNNEL_URL"]
    $env:ARC_TUNNEL_KEY = $vars["ARC_TUNNEL_KEY"]
    $env:ARC_LOCAL_PORT = "$Port"
    $logDir = Join-Path $root "data\logs"
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $outLog = Join-Path $logDir "tunnel.out.log"
    $errLog = Join-Path $logDir "tunnel.err.log"
    $arg = '"' + $connector + '"'
    $process = Start-Process -FilePath $nodeCmd.Source -ArgumentList $arg -WorkingDirectory $dir -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru
    Write-Host "Public tunnel connector starting (pid $($process.Id)) ..." -ForegroundColor Cyan
    Start-Sleep -Seconds 3
    if ($process.HasExited) {
        Write-Host "The connector exited immediately. Last lines of the error log:" -ForegroundColor Red
        Get-Content $errLog -Tail 15 -ErrorAction SilentlyContinue
        exit 1
    }
    Write-Host "logs: $outLog" -ForegroundColor DarkGray
}

function Get-ArcHealth {
    try {
        return Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 3
    } catch {
        return $null
    }
}
$health = Get-ArcHealth
if (-not $health) {
    Write-Host "A.R.C is not answering on port $Port - starting it ..." -ForegroundColor Yellow
    $startServer = Join-Path $root "scripts\start-server.ps1"
    if (Test-Path $startServer) { & $startServer -Port $Port | Out-Host }
    $health = Get-ArcHealth
}
if ($health) {
    Write-Host "A.R.C is up on port $Port (tools: $($health.tools))" -ForegroundColor Green
} else {
    Write-Host "A.R.C did not come up on port $Port - check data\logs\server.err.log." -ForegroundColor Red
}

$token = ""
$dotenv = Join-Path $root ".env"
if (Test-Path $dotenv) {
    foreach ($line in Get-Content $dotenv) {
        if ($line -match '^\s*ARC_ACCESS_TOKEN\s*=\s*(.+)$') { $token = $Matches[1].Trim().Trim('"').Trim("'") }
    }
}
$base = ($vars["ARC_TUNNEL_URL"] -replace '^wss://', 'https://' -replace '^ws://', 'http://') -replace '/__tunnel/connect/?$', ''
if ($token) {
    Write-Host "Public link: $base/ui/?token=$token" -ForegroundColor Cyan
} else {
    Write-Host "Public link: $base/ui/  (set ARC_ACCESS_TOKEN in .env so non-local traffic can authenticate)" -ForegroundColor Yellow
}
