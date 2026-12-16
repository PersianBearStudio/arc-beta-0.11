<#
.SYNOPSIS
    Rebuild the desktop UI (and optionally the Tauri installer).

.EXAMPLE
    .\scripts\build-ui.ps1
    .\scripts\build-ui.ps1 -Installer
#>
[CmdletBinding()]
param(
    [switch]$Installer
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $root "desktop")

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "npm is required to build the UI."
}

if (-not (Test-Path "node_modules")) {
    npm install --no-audit --no-fund
}

npm run build
Write-Host "  UI built: desktop\dist" -ForegroundColor Green

if ($Installer) {
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        throw "Rust (cargo) is required to build the Tauri installer. Install it from https://rustup.rs"
    }

    # Tauri links against the MSVC CRT on Windows. Detect the C++ workload up front so
    # the failure is actionable instead of a bare "linker link.exe not found".
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    $vcTools = $null
    if (Test-Path $vswhere) {
        $vcTools = & $vswhere -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath 2>$null
    }
    if (-not $vcTools) {
        Write-Host ""
        Write-Host "  The native shell cannot be built on this machine yet." -ForegroundColor Yellow
        Write-Host "  Rust needs the MSVC linker (link.exe), which comes with:" -ForegroundColor Yellow
        Write-Host ""
        Write-Host "    Visual Studio Build Tools 2022" -ForegroundColor White
        Write-Host "    workload: 'Desktop development with C++'" -ForegroundColor White
        Write-Host "    https://visualstudio.microsoft.com/downloads/#build-tools-for-visual-studio-2022" -ForegroundColor DarkGray
        Write-Host ""
        Write-Host "  The web UI already built into desktop\dist and is served by 'arc serve'." -ForegroundColor DarkGray
        Write-Host "  The desktop shell is optional: the product runs without it." -ForegroundColor DarkGray
        exit 2
    }

    npm run tauri:build
    Write-Host "  Installer built under desktop\src-tauri\target\release\bundle" -ForegroundColor Green
}