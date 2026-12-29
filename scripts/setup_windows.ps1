# AutoTune AI Studio - Windows 10/11 Setup Script
$ErrorActionPreference = "Stop"

Write-Host "=== AutoTune AI Studio Setup (Windows) ===" -ForegroundColor Cyan

# 1. Check Python & Node
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.11+ is required. Install from https://www.python.org/"
}
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw "Node.js 20+ is required. Install from https://nodejs.org/"
}
Write-Host ("Python: " + (python --version))
Write-Host ("Node:   " + (node --version))

# 2. Check Docker & FFmpeg
if (Get-Command docker -ErrorAction SilentlyContinue) {
    Write-Host ("Docker: " + (docker --version))
} else {
    Write-Host "Docker: Not installed (optional, used for self-hosted n8n)." -ForegroundColor Yellow
}

if (Get-Command ffmpeg -ErrorAction SilentlyContinue) {
    Write-Host "FFmpeg: Found on PATH"
} else {
    Write-Host "FFmpeg not found. Install via: winget install Gyan.FFmpeg" -ForegroundColor Yellow
}

# 3. Copy .env if missing
if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example — fill in GEMINI_API_KEY and optional YouTube credentials." -ForegroundColor Green
}

# 4. Install backend dependencies in virtualenv
Push-Location "backend"
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
Pop-Location

# 5. Install frontend dependencies
Push-Location "frontend"
npm install
Pop-Location

Write-Host ""
Write-Host "Hardware detection:" -ForegroundColor Cyan
.\backend\.venv\Scripts\python.exe -c "import sys; sys.path.insert(0, 'backend'); from app.config import detect_hardware; import json; print(json.dumps(detect_hardware(), indent=2))"

Write-Host ""
Write-Host "NOTE: Large open-source AI models (ACE-Step 1.5, FLUX.1-schnell) are NOT downloaded automatically." -ForegroundColor Yellow
Write-Host "Run .\scripts\start.ps1 to start AutoTune AI Studio." -ForegroundColor Green
