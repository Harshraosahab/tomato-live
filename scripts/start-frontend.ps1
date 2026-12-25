$ErrorActionPreference = "Stop"
$frontendDir = Join-Path $PSScriptRoot "..\frontend"
Set-Location $frontendDir

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created frontend\.env from .env.example." -ForegroundColor Yellow
}

if (-not (Test-Path "node_modules")) {
    Write-Host "Installing frontend dependencies..." -ForegroundColor Cyan
    npm install
}

Write-Host "Starting Tomato Live Vite frontend at http://localhost:5173 ..." -ForegroundColor Green
npm run dev
