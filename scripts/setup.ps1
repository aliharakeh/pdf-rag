<#
.SYNOPSIS
  Create .venv and install requirements.txt into it.
#>
$ErrorActionPreference = "Stop"
$RootDir = Split-Path $PSScriptRoot -Parent
$Venv = Join-Path $RootDir ".venv"

if (-not (Test-Path $Venv)) {
    Write-Host "Creating virtual environment in $Venv"
    python -m venv $Venv
}
& (Join-Path $Venv "Scripts\python.exe") -m pip install --upgrade pip -q
& (Join-Path $Venv "Scripts\python.exe") -m pip install -r (Join-Path $RootDir "requirements.txt") -q
Write-Host "Ready. Run: .\scripts\build.ps1"
