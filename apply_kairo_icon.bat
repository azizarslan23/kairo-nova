@echo off
cd /d "%~dp0"
python make_kairo_icon.py
powershell -ExecutionPolicy Bypass -File create_kairo_shortcut.ps1
ie4uinit.exe -show >nul 2>&1
echo Masaustu KAIRO ikonu uygulandi!
pause
