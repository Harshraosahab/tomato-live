$ErrorActionPreference = "Stop"
$backendDir = Join-Path $PSScriptRoot "..\backend"
$frontendDir = Join-Path $PSScriptRoot "..\frontend"

Write-Host "=== Running Backend Pytest Suite ===" -ForegroundColor Cyan
$venvPython = Join-Path $backendDir "venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    Push-Location $backendDir
    & $venvPython -m pytest
    Pop-Location
} else {
    Push-Location $backendDir
    python -m pytest
    Pop-Location
}

Write-Host "`n=== Running Frontend Production Build ===" -ForegroundColor Cyan
Push-Location $frontendDir
npm run build
Pop-Location
