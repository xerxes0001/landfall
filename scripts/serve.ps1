<#
.SYNOPSIS
  Start the landfall web app on this laptop.

.DESCRIPTION
  Creates .venv and installs landfall on first run, copies .env.example to .env
  when missing, then serves the app. The server listens on 127.0.0.1 by default
  so only this device can reach it.

.EXAMPLE
  .\scripts\serve.ps1

.EXAMPLE
  .\scripts\serve.ps1 -Port 8123 -Open

.EXAMPLE
  .\scripts\serve.ps1 -BindHost 0.0.0.0

  Opens the server to phones and other devices on the same Wi-Fi. Anyone on
  that network can use the page (and your token through the Analyse button)
  while the server runs; stop it when finished.
#>
param(
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1",
    [switch]$Open
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root

$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "Creating .venv and installing landfall..."
    python -m venv .venv
    & $python -m pip install --quiet --upgrade pip
    & $python -m pip install --quiet -e .
}

if (-not (Test-Path (Join-Path $root ".env"))) {
    Copy-Item (Join-Path $root ".env.example") (Join-Path $root ".env")
    Write-Host "Created .env - add GITHUB_TOKEN, or tick Anonymous in the web form."
}

$serveArgs = @("-m", "landfall", "serve", "--host", $BindHost, "--port", $Port)
if ($Open) {
    $serveArgs += "--open"
}
& $python @serveArgs
exit $LASTEXITCODE
