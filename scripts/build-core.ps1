<#
.SYNOPSIS
    Build the native A.R.C core (Rust) and place it in bin\arc-core.exe.

.DESCRIPTION
    The agent runtime is a Rust binary (arc-rs). This compiles it in release mode
    and copies the result to bin\arc-core.exe, which is what start-server.ps1 and
    the desktop shell launch. The MSVC linker and the Windows SDK are located
    automatically (system install first, then the SDK extracted under
    %USERPROFILE%\.arc\winsdk).

.EXAMPLE
    .\scripts\build-core.ps1
#>
[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$crate = Join-Path $root "arc-rs"
if (-not (Test-Path (Join-Path $crate "Cargo.toml"))) {
    throw "The Rust core crate was not found at $crate"
}
if (-not (Get-Command cargo -ErrorAction SilentlyContinue)) {
    throw "Rust (cargo) is required. Install it from https://rustup.rs"
}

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


$vc = Resolve-VcTools
if (-not $vc) { throw "MSVC Build Tools were not found (install 'Desktop development with C++')." }
$sdk = Resolve-WindowsSdk
$vcBin = Join-Path $vc "bin\Hostx64\x64"
$pathPrefix = @($vcBin)
if ($sdk.Rc) { $pathPrefix += (Split-Path -Parent $sdk.Rc) }
$env:PATH = ($pathPrefix -join ";") + ";" + $env:PATH
$env:LIB = (@($sdk.Lib) + @((Join-Path $vc "lib\x64")) | Where-Object { $_ } | Select-Object -Unique) -join ";"
$env:INCLUDE = (@($sdk.Include) + @((Join-Path $vc "include")) | Where-Object { $_ } | Select-Object -Unique) -join ";"
if ($sdk.Rc) { $env:RC = $sdk.Rc }

Push-Location $crate
try {
    cargo build --release
    if ($LASTEXITCODE -ne 0) { throw "cargo build failed" }
} finally {
    Pop-Location
}

$binDir = Join-Path $root "bin"
New-Item -ItemType Directory -Force -Path $binDir | Out-Null
$target = Join-Path $binDir "arc-core.exe"
Copy-Item (Join-Path $crate "target\release\arc-core.exe") $target -Force
Write-Host "  Native core built: $target" -ForegroundColor Green
