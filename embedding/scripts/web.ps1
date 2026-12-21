<#
.SYNOPSIS
  Start the embedding web UI (http://127.0.0.1:8765) and open it in the browser.
.EXAMPLE
  .\embedding\scripts\web.ps1
  .\embedding\scripts\web.ps1 -Port 9000 -NoBrowser
#>
param(
    [int]$Port = 8765,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$EmbeddingDir = Split-Path $PSScriptRoot -Parent
$VenvPython = Join-Path $EmbeddingDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

$argsList = @((Join-Path $EmbeddingDir "web\server.py"), "--port", $Port)
if ($NoBrowser) { $argsList += "--no-browser" }
& $Python @argsList
exit $LASTEXITCODE
