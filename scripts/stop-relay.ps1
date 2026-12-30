<#
.SYNOPSIS
    Stop the A.R.C relay running on this machine.
.EXAMPLE
    .\scripts\stop-relay.ps1
    .\scripts\stop-relay.ps1 -Port 8787
#>
[CmdletBinding()]
param([int]$Port = 8787)

$listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $listeners) {
    Write-Host "Nothing is listening on port $Port." -ForegroundColor DarkGray
    exit 0
}
foreach ($connection in $listeners) {
    $processId = $connection.OwningProcess
    try {
        Stop-Process -Id $processId -Force -ErrorAction Stop
        Write-Host "Stopped relay pid $processId on port $Port." -ForegroundColor Green
    } catch {
        Write-Host "Could not stop pid ${processId}: $($_.Exception.Message)" -ForegroundColor Yellow
    }
}
