<#
.SYNOPSIS
    Rebuild the desktop UI (and optionally the native Tauri shell / installer).

.DESCRIPTION
    The web UI is a Vite build in desktop\dist, served by "arc serve" at /ui/ and
    embedded into the Rust desktop shell (desktop\src-tauri). The native shell needs
    the MSVC linker, the Windows SDK import libraries and rc.exe; this script locates
    them (system install first, then the SDK extracted under %USERPROFILE%\.arc\winsdk)
    and exports PATH/LIB/INCLUDE/RC so cargo picks them up.

.EXAMPLE
    .\scripts\build-ui.ps1
    .\scripts\build-ui.ps1 -Shell
    .\scripts\build-ui.ps1 -Installer
#>
[CmdletBinding()]
param(
    [switch]$Shell,
    [switch]$Installer
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location (Join-Path $root "desktop")

function Resolve-VcTools {
    $roots = @("${env:ProgramFiles(x86)}\Microsoft Visual Studio", "$env:ProgramFiles\Microsoft Visual Studio")
    $found = @()
    foreach ($base in $roots) {
        if (-not (Test-Path $base)) { continue }
        # Layouts: <base>\<year>\<edition>\VC\Tools\MSVC\<version> and <base>\<edition>\VC\Tools\MSVC\<version>.
        $products = @()
        foreach ($first in Get-ChildItem $base -Directory -ErrorAction SilentlyContinue) {
            $products += $first.FullName
            foreach ($second in Get-ChildItem $first.FullName -Directory -ErrorAction SilentlyContinue) {
                $products += $second.FullName
            }
        }
        foreach ($product in $products) {
            $tools = Join-Path $product "VC\Tools\MSVC"
            if (-not (Test-Path $tools)) { continue }
            foreach ($version in Get-ChildItem $tools -Directory -ErrorAction SilentlyContinue) {
                if (Test-Path (Join-Path $version.FullName "bin\Hostx64\x64\link.exe")) { $found += $version.FullName }
            }
        }
    }
    return $found | Sort-Object -Descending | Select-Object -First 1
}

function Resolve-WindowsSdk {
    $result = @{ Include = @(); Lib = @(); Rc = $null }

    # 1. A regular Windows 10/11 SDK install registers its root under Installed Roots.
    $kits = @("HKLM:\SOFTWARE\Microsoft\Windows Kits\Installed Roots", "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows Kits\Installed Roots") |
        ForEach-Object { Get-ItemProperty $_ -ErrorAction SilentlyContinue } |
        Where-Object { $_.KitsRoot10 } | Select-Object -First 1
    if ($kits) {
        $sdkRoot = $kits.KitsRoot10
        $libDir = Join-Path $sdkRoot "Lib"
        if (Test-Path $libDir) {
            foreach ($version in Get-ChildItem $libDir -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending) {
                if (-not (Test-Path (Join-Path $version.FullName "um\x64\kernel32.lib"))) { continue }
                $result.Lib = @((Join-Path $version.FullName "um\x64"), (Join-Path $version.FullName "ucrt\x64"))
                $inc = Join-Path $sdkRoot "Include\$($version.Name)"
                $result.Include = @((Join-Path $inc "um"), (Join-Path $inc "shared"), (Join-Path $inc "ucrt"))
                $rc = Join-Path $sdkRoot "bin\$($version.Name)\x64\rc.exe"
                if (Test-Path $rc) { $result.Rc = $rc }
                break
            }
        }
    }
    if ($result.Lib.Count -gt 0 -and $result.Rc) { return $result }

    # 2. SDK extracted from the Microsoft.Windows.SDK.* NuGet packages (no admin needed).
    $cache = Join-Path $env:USERPROFILE ".arc\winsdk"
    if (Test-Path $cache) {
        $headers = Get-ChildItem $cache -Directory -Filter "microsoft.windows.sdk.cpp.*" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -notlike "*.x64.*" } | Select-Object -First 1
        $libs = Get-ChildItem $cache -Directory -Filter "microsoft.windows.sdk.cpp.x64.*" -ErrorAction SilentlyContinue | Select-Object -First 1
        $tools = Get-ChildItem $cache -Directory -Filter "microsoft.windows.sdk.buildtools.*" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($libs) {
            $libRoot = Join-Path $libs.FullName "c"
            if (Test-Path (Join-Path $libRoot "um\x64\kernel32.lib")) {
                $result.Lib = @((Join-Path $libRoot "um\x64"), (Join-Path $libRoot "ucrt\x64"))
            }
        }
        if ($headers -and $result.Lib.Count -gt 0) {
            $incRoot = Get-ChildItem (Join-Path $headers.FullName "c\Include") -Directory -ErrorAction SilentlyContinue | Select-Object -First 1
            if ($incRoot) {
                $result.Include = @((Join-Path $incRoot.FullName "um"), (Join-Path $incRoot.FullName "shared"), (Join-Path $incRoot.FullName "ucrt"))
            }
        }
        if ($tools -and -not $result.Rc) {
            $rc = Get-ChildItem (Join-Path $tools.FullName "bin") -Recurse -Filter "rc.exe" -ErrorAction SilentlyContinue |
                Where-Object { $_.DirectoryName -like "*\x64" } | Select-Object -First 1
            if ($rc) { $result.Rc = $rc.FullName }
        }
    }
    return $result
}

function Enable-RustToolchain {
    $vc = Resolve-VcTools
    if (-not $vc) {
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
        return $false
    }

    $sdk = Resolve-WindowsSdk
    $vcBin = Join-Path $vc "bin\Hostx64\x64"
    $pathPrefix = @($vcBin)
    if ($sdk.Rc) { $pathPrefix += (Split-Path -Parent $sdk.Rc) }
    $env:PATH = ($pathPrefix -join ";") + ";" + $env:PATH
    $env:LIB = (@($sdk.Lib) + @((Join-Path $vc "lib\x64")) | Where-Object { $_ } | Select-Object -Unique) -join ";"
    $env:INCLUDE = (@($sdk.Include) + @((Join-Path $vc "include")) | Where-Object { $_ } | Select-Object -Unique) -join ";"
    if ($sdk.Rc) { $env:RC = $sdk.Rc }

    if (-not $sdk.Rc -or $sdk.Lib.Count -eq 0) {
        Write-Host "  Windows SDK libraries or rc.exe were not found; cargo may fail to link." -ForegroundColor Yellow
        Write-Host "  Install the Windows SDK, or extract the NuGet packages into $env:USERPROFILE\.arc\winsdk." -ForegroundColor DarkGray
    }
    return $true
}

if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "npm is required to build the UI."
}

if (-not (Test-Path "node_modules")) {
    npm install --no-audit --no-fund
}

npm run build
Write-Host "  UI built: desktop\dist" -ForegroundColor Green

if ($Shell -or $Installer) {
    if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
        throw "Rust (cargo) is required to build the Tauri shell. Install it from https://rustup.rs"
    }
    if (-not (Enable-RustToolchain)) { exit 2 }

    if ($Installer) {
        npm run tauri:build
        Write-Host "  Installer built under desktop\src-tauri\target\release\bundle" -ForegroundColor Green
    } else {
        npm run tauri build -- --no-bundle
        Write-Host "  Desktop shell built: desktop\src-tauri\target\release\arc-desktop.exe" -ForegroundColor Green
    }
}
