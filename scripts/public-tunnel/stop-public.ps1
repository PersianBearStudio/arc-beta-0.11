$running = Get-CimInstance Win32_Process -Filter "Name='node.exe'" | Where-Object { $_.CommandLine -like "*public-tunnel*connector.mjs*" }
if (-not $running) {
    Write-Host "The public tunnel connector is not running." -ForegroundColor Yellow
    exit 0
}
foreach ($process in $running) {
    Stop-Process -Id $process.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Host "Stopped public tunnel connector (pid $($process.ProcessId))." -ForegroundColor Green
}
