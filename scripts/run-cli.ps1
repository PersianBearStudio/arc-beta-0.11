<#
.SYNOPSIS
    Talk to A.R.C from the terminal. Risky actions prompt you here.

.EXAMPLE
    .\scripts\run-cli.ps1
    .\scripts\run-cli.ps1 "list the 10 largest files in my Downloads folder"
#>
[CmdletBinding()]
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$Message
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$venvPython = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    throw "The virtual environment is missing. Run .\scripts\bootstrap.ps1 first."
}

$env:PYTHONIOENCODING = "utf-8"
& $venvPython -m arc chat @Message