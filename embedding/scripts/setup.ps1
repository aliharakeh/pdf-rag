<#
.SYNOPSIS
  Create embedding/.venv and install requirements.txt into it.
#>
$ErrorActionPreference = "Stop"
$EmbeddingDir = Split-Path $PSScriptRoot -Parent
$Venv = Join-Path $EmbeddingDir ".venv"

if (-not (Test-Path $Venv)) {
    Write-Host "Creating virtual environment in $Venv"
    python -m venv $Venv
}
& (Join-Path $Venv "Scripts\python.exe") -m pip install --upgrade pip -q
& (Join-Path $Venv "Scripts\python.exe") -m pip install -r (Join-Path $EmbeddingDir "requirements.txt") -q
Write-Host "Ready. Run: .\embedding\scripts\build.ps1"
