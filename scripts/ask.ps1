<#
.SYNOPSIS
  Ask a question about the books in content.db (ask.py with the project's virtual environment).
.EXAMPLE
  .\scripts\ask.ps1 "ما هي شروط الصلاة؟"
  .\scripts\ask.ps1 "..." --book "كتاب الفقه" --reasoning low
#>
$ErrorActionPreference = "Stop"
$RootDir = Split-Path $PSScriptRoot -Parent
$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

& $Python (Join-Path $RootDir "ask.py") @args
exit $LASTEXITCODE
