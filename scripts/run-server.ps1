<#
.SYNOPSIS
    Start the A.R.C kernel API, WebSocket and (if built) the desktop UI.

.EXAMPLE
    .\scripts\run-server.ps1
    .\scripts\run-server.ps1 -Port 8761
#>
[CmdletBinding()]
param(
    [string]$HostAddress = "127.0.0.1",
    [int]$Port = 8760,
    [switch]$Open
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$venvPython = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    throw "The virtual environment is missing. Run .\scripts\bootstrap.ps1 first."
}

$env:PYTHONIOENCODING = "utf-8"

if ($Open) {
    Start-Job -ScriptBlock {
        param($url)
        Start-Sleep -Seconds 3
        Start-Process $url
    } -ArgumentList "http://${HostAddress}:${Port}/ui/" | Out-Null
}

Write-Host "A.R.C starting on http://${HostAddress}:${Port}" -ForegroundColor Cyan
Write-Host "  API docs : http://${HostAddress}:${Port}/docs" -ForegroundColor DarkGray
Write-Host "  UI       : http://${HostAddress}:${Port}/ui/" -ForegroundColor DarkGray
Write-Host "  Ctrl+C to stop." -ForegroundColor DarkGray

& $venvPython -m arc serve --host $HostAddress --port $Port