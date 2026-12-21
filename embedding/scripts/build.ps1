<#
.SYNOPSIS
  Run build_db.py with the project's virtual environment (falls back to system python).
.EXAMPLE
  .\embedding\scripts\build.ps1
  .\embedding\scripts\build.ps1 --input D:\pdfs
#>
$ErrorActionPreference = "Stop"
$EmbeddingDir = Split-Path $PSScriptRoot -Parent
$VenvPython = Join-Path $EmbeddingDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

& $Python (Join-Path $EmbeddingDir "build_db.py") @args
exit $LASTEXITCODE
