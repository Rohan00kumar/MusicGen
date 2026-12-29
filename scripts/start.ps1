# Start AutoTune AI Studio (Backend + Frontend) on Windows
$ErrorActionPreference = "Stop"

$Py = if (Test-Path "backend\.venv\Scripts\python.exe") { (Resolve-Path "backend\.venv\Scripts\python.exe").Path } else { "python" }

Write-Host "Starting FastAPI backend on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$PWD\backend'; & '$Py' -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload"

Write-Host "Starting React dashboard on http://localhost:5173 ..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$PWD\frontend'; npm run dev"

Write-Host "Optional: run 'docker compose up -d n8n' to launch self-hosted n8n on http://localhost:5678" -ForegroundColor Yellow
