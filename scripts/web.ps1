<#
.SYNOPSIS
  Start the web app (ask, search, embedding, settings) at http://127.0.0.1:8765 and open it in the browser.
.EXAMPLE
  .\scripts\web.ps1
  .\scripts\web.ps1 -Port 9000 -NoBrowser
#>
param(
    [int]$Port = 8765,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$RootDir = Split-Path $PSScriptRoot -Parent
$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

$argsList = @((Join-Path $RootDir "web\app.py"), "--port", $Port)
if ($NoBrowser) { $argsList += "--no-browser" }
& $Python @argsList
exit $LASTEXITCODE
