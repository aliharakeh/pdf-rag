<#
.SYNOPSIS
  Ask a question about the books in content.db (ask.py with the project's virtual environment).
.EXAMPLE
  .\embedding\scripts\ask.ps1 "ما هي شروط الصلاة؟"
  .\embedding\scripts\ask.ps1 "..." --book "كتاب الفقه" --reasoning low
#>
$ErrorActionPreference = "Stop"
$EmbeddingDir = Split-Path $PSScriptRoot -Parent
$VenvPython = Join-Path $EmbeddingDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

& $Python (Join-Path $EmbeddingDir "ask.py") @args
exit $LASTEXITCODE
