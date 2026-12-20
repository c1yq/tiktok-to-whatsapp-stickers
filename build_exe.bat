@echo off
cd /d "%~dp0"
if not exist "venv\Scripts\python.exe" (
    python -m venv venv
    venv\Scripts\pip install -r requirements.txt
)
venv\Scripts\pip install --quiet pyinstaller
venv\Scripts\pyinstaller --clean --noconfirm TikTokToWhatsAppStickers.spec
echo.
echo Built standalone executable: dist\TikTokToWhatsAppStickers.exe
pause
