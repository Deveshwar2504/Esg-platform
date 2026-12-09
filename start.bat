@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment and installing dependencies...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install -r requirements.txt
    .venv\Scripts\python.exe -m playwright install chromium
)
if not exist "eval\dataset\questionnaire.csv" (
    .venv\Scripts\python.exe eval\make_dataset.py
)
echo Starting ESG Sustainability Intelligence Platform at http://127.0.0.1:8000
start "" ://127.0.0.1:8000http
.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
