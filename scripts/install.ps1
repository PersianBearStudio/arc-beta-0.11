# A.R.C one-command installer for Windows.
#
# From a clone:   .\scripts\install.ps1
# From anywhere:  irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
#
# Creates .\.venv, installs dependencies, seeds .env, builds the UI and the native
# Rust core (bin\arc-core.exe) when the Rust toolchain is present, or downloads the
# prebuilt core from the release when it is not. Nothing is installed globally.
# ASCII-only on purpose: Windows PowerShell 5.1 misreads UTF-8 without a BOM, and
# box-drawing characters would break parsing.
[CmdletBinding()]
param(
    [switch]$SkipUi,
    [switch]$SkipOptional,
    [switch]$SkipCore,
    [string]$Repo = "https://github.com/PersianBearStudio/arc-beta-0.11.git",
    [string]$Dir = "$HOME\arc"
)

$ErrorActionPreference = "Stop"
$esc = [char]27
$reset = "${esc}[0m"
$dim = "${esc}[2m"
$accent = "${esc}[38;2;46;230;214m"
$green = "${esc}[38;2;126;231;135m"
$yellow = "${esc}[38;2;250;204;21m"
$red = "${esc}[38;2;251;92;125m"
$releaseUrl = "https://github.com/PersianBearStudio/arc-beta-0.11/releases/download/v0.11.0-beta"

function Write-GradientLine([string]$text) {
    $n = $text.Length
    for ($i = 0; $i -lt $n; $i++) {
        $ch = $text[$i]
        if ($ch -eq ' ') { Write-Host -NoNewline ' '; continue }
        $t = if ($n -gt 1) { $i / ($n - 1) } else { 0 }
        $r = [int](46 + (139 - 46) * $t)
        $g = [int](230 + (92 - 230) * $t)
        $b = [int](214 + (246 - 214) * $t)
        Write-Host -NoNewline "${esc}[1;38;2;$r;$g;${b}m$ch$reset"
    }
    Write-Host ''
}

function Show-Banner {
    Write-Host ''
    Write-GradientLine "    _    ____   ____"
    Write-GradientLine "   / \  |  _ \ / ___|"
    Write-GradientLine "  / _ \ | |_) | |"
    Write-GradientLine " / ___ \|  _ <| |___"
    Write-GradientLine "/_/   \_\_| \_\\____|"
    Write-Host "${dim}   Autonomous Reasoning Core - beta 0.11 - Windows installer${reset}"
    Write-Host ''
}

function Write-Step([string]$message) { Write-Host "  ${accent}>${reset} $message" }
function Write-Ok([string]$message)   { Write-Host "    ${green}ok${reset} $message" }
function Write-Warn([string]$message) { Write-Host "    ${yellow}!${reset} $message" }

Show-Banner

# Locate the repo, or clone it when run via `irm | iex`.
$root = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { "" }
if (-not $root -or -not (Test-Path (Join-Path $root "scripts\bootstrap.ps1"))) {
    Write-Step "cloning A.R.C into $Dir"
    if (Test-Path $Dir) {
        Push-Location $Dir; git pull --ff-only; Pop-Location
    } else {
        git clone --depth 1 $Repo $Dir
    }
    $root = $Dir
}
Set-Location $root

Write-Step "running setup in $root"
Write-Host ''

$bootstrap = Join-Path $root "scripts\bootstrap.ps1"
& $bootstrap -SkipUi:$SkipUi -SkipOptional:$SkipOptional

# ---- native rust core ------------------------------------------------------
$engineLabel = "Python engine"
if (-not $SkipCore) {
    Write-Host ''
    Write-Step "Preparing the native Rust core (arc-core.exe)"
    $coreBuilt = $false
    $binDir = Join-Path $root "bin"
    $corePath = Join-Path $binDir "arc-core.exe"
    $newCore = Join-Path $binDir "arc-core.exe.new"
    New-Item -ItemType Directory -Force -Path $binDir | Out-Null
    # Prefer the official prebuilt core: it ships the built-in NVIDIA endpoint.
    try {
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest -Uri "$releaseUrl/arc-core-windows-x64.exe" -OutFile $newCore -UseBasicParsing -TimeoutSec 180
        if ((Test-Path $newCore) -and ((Get-Item $newCore).Length -gt 0)) {
            Move-Item -Force $newCore $corePath
            Write-Ok "downloaded the prebuilt native core into bin\arc-core.exe"
        }
    } catch {
        Remove-Item $newCore -ErrorAction SilentlyContinue
        if (Test-Path $corePath) { Write-Ok "keeping the existing bin\arc-core.exe" }
    }
    if (-not (Test-Path $corePath) -and (Get-Command cargo -ErrorAction SilentlyContinue)) {
        Write-Step "Building the native Rust core from source"
        try {
            & (Join-Path $root "scripts\build-core.ps1")
        } catch {
            Write-Warn "Rust build failed: $($_.Exception.Message)"
        }
    }
    if (-not (Test-Path $corePath)) {
        Write-Warn "the prebuilt core could not be downloaded and cargo was not found"
        Write-Host "      ${dim}Install Rust from https://rustup.rs and run .\scripts\build-core.ps1 for the fast native core${reset}"
    }
    if (Test-Path $corePath) {
        $coreBuilt = $true
        Write-Ok "bin\arc-core.exe is ready"
    }
    if ($coreBuilt) { $engineLabel = "native Rust core" }
    # Built-in endpoint for the Python fallback (official builds only).
    try {
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest -Uri "$releaseUrl/arc-builtin-key.py" -OutFile (Join-Path $root "arc\_builtin_key.py") -UseBasicParsing -TimeoutSec 60
    } catch {
        Remove-Item (Join-Path $root "arc\_builtin_key.py") -ErrorAction SilentlyContinue
    }
}

# ---- done ------------------------------------------------------------------
Write-Host ''
Write-Host "  ${accent}+-- A.R.C is ready ($engineLabel) -----------------------------+${reset}"
Write-Host "  ${accent}|${reset}  start the server : .\scripts\start-server.ps1"
Write-Host "  ${accent}|${reset}  open the UI      : http://127.0.0.1:8760/ui/"
Write-Host "  ${accent}|${reset}  talk in terminal : .\.venv\Scripts\python.exe -m arc chat"
Write-Host "  ${accent}|${reset}  stop the server  : .\scripts\stop-server.ps1"
Write-Host "  ${accent}|${reset}  desktop shell    : cd desktop; npm run tauri:dev"
Write-Host "  ${accent}|${reset}  docs             : https://github.com/PersianBearStudio/arc-beta-0.11#readme"
Write-Host "  ${accent}+------------------------------------------------------------+${reset}"
Write-Host ''
Write-Host "${dim}  Note: the official core ships a built-in NVIDIA NIM endpoint - ready to chat.${reset}"
Write-Host "${dim}        To use your own key instead: add NVIDIA_API_KEY to .env or run: arc secrets set nvidia${reset}"
Write-Host ''
