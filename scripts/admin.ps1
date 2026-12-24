<#
.SYNOPSIS
  Start the admin app (books, embedding, settings) at http://127.0.0.1:8766 and open it in the browser.
.EXAMPLE
  .\scripts\admin.ps1
  .\scripts\admin.ps1 -Port 9000 -NoBrowser
#>
param(
    [int]$Port = 8766,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$RootDir = Split-Path $PSScriptRoot -Parent
$VenvPython = Join-Path $RootDir ".venv\Scripts\python.exe"
$Python = if (Test-Path $VenvPython) { $VenvPython } else { "python" }

$argsList = @((Join-Path $RootDir "web\admin.py"), "--port", $Port)
if ($NoBrowser) { $argsList += "--no-browser" }
& $Python @argsList
exit $LASTEXITCODE
