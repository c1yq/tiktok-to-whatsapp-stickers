@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    echo Virtual environment not found. Creating venv and installing dependencies...
    python -m venv venv
    venv\Scripts\pip install -r requirements.txt
    venv\Scripts\playwright install chromium
)
venv\Scripts\python.exe run.py
pause
