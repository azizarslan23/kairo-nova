@echo off
cd /d "%~dp0"

REM 1. Chrome CDP (port 9222) kapaliysa kalici profil ile baslat
powershell -NoProfile -Command "if (-not (Test-NetConnection -ComputerName 127.0.0.1 -Port 9222 -InformationLevel Quiet -WarningAction SilentlyContinue)) { $c = @('C:\Program Files\Google\Chrome\Application\chrome.exe','C:\Program Files (x86)\Google\Chrome\Application\chrome.exe') | Where-Object { Test-Path $_ } | Select-Object -First 1; if ($c) { Start-Process -FilePath $c -ArgumentList @('--remote-debugging-port=9222','--user-data-dir=' + (Join-Path $env:LOCALAPPDATA 'KairoChromeProfile'),'about:blank') } }"

REM 2. K.A.I.R.O. Backend ve Masaustu Penceresini baslat
start "K.A.I.R.O. Backend" /MIN cmd /k "python -m interfaces.api_server"
start "" pythonw interfaces\desktop_window.py
