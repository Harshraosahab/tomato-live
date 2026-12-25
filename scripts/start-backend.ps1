$ErrorActionPreference = "Stop"
$backendDir = Join-Path $PSScriptRoot "..\backend"
Set-Location $backendDir

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created backend\.env from .env.example. Update credentials as needed." -ForegroundColor Yellow
}

$venvPython = Join-Path $backendDir "venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    Write-Host "Virtual environment not found. Creating backend\venv..." -ForegroundColor Cyan
    python -m venv venv
}

Write-Host "Starting Tomato Live FastAPI backend at http://127.0.0.1:8000 ..." -ForegroundColor Green
& $venvPython -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
