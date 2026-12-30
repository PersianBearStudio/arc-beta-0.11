<#
.SYNOPSIS
    A.R.C one-time setup: virtualenv, Python dependencies, .env, icons, UI build.

.DESCRIPTION
    Idempotent. Safe to re-run after pulling changes. Does not touch your global
    Python installation — everything lands in .\.venv.

.EXAMPLE
    .\scripts\bootstrap.ps1
    .\scripts\bootstrap.ps1 -SkipUi -SkipOptional
#>
[CmdletBinding()]
param(
    [switch]$SkipUi,
    [switch]$SkipOptional,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

function Write-Step($message) {
    Write-Host "`n  ▸ $message" -ForegroundColor Cyan
}

function Write-Ok($message) {
    Write-Host "    ✓ $message" -ForegroundColor Green
}

function Write-Warn($message) {
    Write-Host "    ! $message" -ForegroundColor Yellow
}

Write-Host @"

    _    ____   ____
   / \  |  _ \ / ___|   Autonomous Reasoning Core
  / _ \ | |_) | |       setup
 / ___ \|  _ <| |___
/_/   \_\_| \_\\____|

"@ -ForegroundColor DarkCyan

# --------------------------------------------------------------------------
Write-Step "Checking the machine"
$python = $null
foreach ($candidate in @("python", "py")) {
    try {
        $version = & $candidate --version 2>&1
        if ($LASTEXITCODE -eq 0 -and $version -match "3\.(1[1-9]|[2-9]\d)") {
            $python = $candidate
            break
        }
    } catch { }
}
if (-not $python) {
    throw "Python 3.11+ was not found on PATH. Install it from python.org and re-run."
}
Write-Ok "$(& $python --version 2>&1)"

# --------------------------------------------------------------------------
Write-Step "Creating the virtual environment"
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    & $python -m venv .venv
    Write-Ok "created .venv"
} else {
    Write-Ok ".venv already exists"
}
$venvPython = Join-Path $root ".venv\Scripts\python.exe"

# --------------------------------------------------------------------------
Write-Step "Installing core dependencies"
& $venvPython -m pip install --upgrade pip setuptools wheel --quiet
& $venvPython -m pip install -r requirements-core.txt --quiet
Write-Ok "core dependencies installed"

if (-not $SkipOptional) {
    Write-Step "Installing optional capability packs (browser)"
    & $venvPython -m pip install playwright --quiet
    & $venvPython -m playwright install chromium
    Write-Ok "playwright + chromium ready"
}

# --------------------------------------------------------------------------
Write-Step "Installing the package in editable mode"
& $venvPython -m pip install -e . --quiet
Write-Ok "arc is importable"

# --------------------------------------------------------------------------
Write-Step "Seeding configuration"
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Ok "created .env from .env.example"
    Write-Warn "edit .env and point ARC_PROVIDER__BASE_URL at your model endpoint"
} else {
    Write-Ok ".env already exists (left untouched)"
}

# --------------------------------------------------------------------------
Write-Step "Generating icons"
& $venvPython "scripts\make_icons.py" | Out-Null
Write-Ok "desktop icons generated"

# --------------------------------------------------------------------------
if (-not $SkipUi) {
    Write-Step "Building the desktop UI"
    if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
        Write-Warn "npm not found — skipping the UI build (the API works without it)"
    } else {
        Push-Location "desktop"
        try {
            if (-not (Test-Path "node_modules\.bin\tsc.cmd") -or -not (Test-Path "node_modules\.bin\vite.cmd")) {
                npm install --include=dev --no-audit --no-fund --loglevel=error
            }
            npm run build
            Write-Ok "UI built into desktop\dist"
        } finally {
            Pop-Location
        }
    }
}

# --------------------------------------------------------------------------
Write-Step "Running the doctor"
& $venvPython -m arc doctor --offline

Write-Host @"

  Setup complete.

    start the server : .\scripts\run-server.ps1
    talk in terminal : .\scripts\run-cli.ps1 "what can you do?"
    desktop shell    : cd desktop; npm run tauri:dev
    verify the stack : .\.venv\Scripts\python.exe -m pytest -q

"@ -ForegroundColor DarkGray