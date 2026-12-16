<#
.SYNOPSIS
    Stop the A.R.C server running on a port.

.EXAMPLE
    .\scripts\stop-server.ps1
    .\scripts\stop-server.ps1 -Port 8761
#>
[CmdletBinding()]
param([int]$Port = 8760)

$listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if (-not $listeners) {
    Write-Host "Nothing is listening on port $Port." -ForegroundColor DarkGray
    exit 0
}

foreach ($connection in $listeners) {
    $pid_ = $connection.OwningProcess
    try {
        Stop-Process -Id $pid_ -Force -ErrorAction Stop
        Write-Host "Stopped pid $pid_ on port $Port." -ForegroundColor Green
    } catch {
        Write-Host "Could not stop pid $pid_. $($_.Exception.Message)" -ForegroundColor Yellow
    }
}