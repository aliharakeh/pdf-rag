<#
.SYNOPSIS
  Run build_db.py with the project's virtual environment (falls back to system python).
.EXAMPLE
  .\scripts\build.ps1
  .\scripts\build.ps1 --input D:\pdfs
#>
$ErrorActionPreference = "Stop"
$RootDir = Split-Path $PSScriptRoot -Parent
$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

& $Python (Join-Path $RootDir "build_db.py") @args
exit $LASTEXITCODE
