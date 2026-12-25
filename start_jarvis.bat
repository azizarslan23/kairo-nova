@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import customtkinter, openai" 2>nul
    if %errorlevel%==0 (
        start "" ".venv\Scripts\pythonw.exe" "jarvis_app.pyw"
        exit /b 0
    )
)
start "" pythonw "jarvis_app.pyw"
