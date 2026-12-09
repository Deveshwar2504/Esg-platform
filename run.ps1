$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (-not (Test-Path ".\.venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment and installing dependencies..."
    python -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    .\.venv\Scripts\python.exe -m playwright install chromium
}

if (-not (Test-Path ".\eval\dataset\questionnaire.csv")) {
    Write-Host "Generating sample dataset in eval\dataset..."
    .\.venv\Scripts\python.exe eval\make_dataset.py
}

Write-Host "Starting ESG Sustainability Intelligence Platform at http://127.0.0.1:8000"
Start-Process "http://127.0.0.1:8000"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
