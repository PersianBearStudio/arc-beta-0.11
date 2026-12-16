# A.R.C one-command installer for Windows.
#
# From a clone:   .\scripts\install.ps1
# From anywhere:  irm https://raw.githubusercontent.com/PersianBearStudio/arc-beta-0.11/main/scripts/install.ps1 | iex
#
# Creates .\.venv, installs dependencies, seeds .env and builds the UI. Nothing is
# installed globally. ASCII-only on purpose: Windows PowerShell 5.1 misreads UTF-8
# without a BOM, and box-drawing characters would break parsing.
[CmdletBinding()]
param(
    [switch]$SkipUi,
    [switch]$SkipOptional,
    [string]$Repo = "https://github.com/PersianBearStudio/arc-beta-0.11.git",
    [string]$Dir = "$HOME\arc"
)

$ErrorActionPreference = "Stop"
$esc = [char]27
$reset = "${esc}[0m"
$dim = "${esc}[2m"
$accent = "${esc}[38;2;46;230;214m"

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
    Write-Host "${dim}   Autonomous Reasoning Core${reset}"
    Write-Host ''
}

Show-Banner

# Locate the repo, or clone it when run via `irm | iex`.
$root = if ($PSScriptRoot) { Split-Path -Parent $PSScriptRoot } else { "" }
if (-not $root -or -not (Test-Path (Join-Path $root "scripts\bootstrap.ps1"))) {
    Write-Host "  ${accent}>${reset} cloning A.R.C into $Dir"
    if (Test-Path $Dir) {
        Push-Location $Dir; git pull --ff-only; Pop-Location
    } else {
        git clone --depth 1 $Repo $Dir
    }
    $root = $Dir
}
Set-Location $root

Write-Host "  ${accent}>${reset} running setup in $root"
Write-Host ''

$bootstrap = Join-Path $root "scripts\bootstrap.ps1"
& $bootstrap -SkipUi:$SkipUi -SkipOptional:$SkipOptional

Write-Host ''
Write-Host "  ${accent}+-- Ready -------------------------------------------+${reset}"
Write-Host "  ${accent}|${reset}  start the server : .\scripts\start-server.ps1"
Write-Host "  ${accent}|${reset}  open the UI      : http://127.0.0.1:8760/ui/"
Write-Host "  ${accent}|${reset}  talk in terminal : .\.venv\Scripts\python.exe -m arc chat"
Write-Host "  ${accent}|${reset}  desktop shell    : cd desktop; npm run tauri:dev"
Write-Host "  ${accent}+----------------------------------------------------+${reset}"
Write-Host ''