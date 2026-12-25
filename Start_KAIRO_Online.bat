@echo off
title K.A.I.R.O. / NOVA - Online HTTPS Erisim (Cloudflare Tunnel)
cd /d "%~dp0"
set KAIRO_HOST=127.0.0.1
set KAIRO_PORT=8765
set SCHEME=http:
set SLASH=//
set TARGET=%SCHEME%%SLASH%127.0.0.1:%KAIRO_PORT%

echo ==================================================
echo   K.A.I.R.O. / NOVA - CANLI HTTPS TUNEL BASLIYOR
echo ==================================================
echo 1) API sunucusu arka pencerede baslatiliyor...
start "KAIRO API Server" cmd /c "cd /d \"%~dp0\" && set KAIRO_HOST=127.0.0.1 && set KAIRO_PORT=8765 && python interfaces\api_server.py"

timeout /t 4 /nobreak > nul

echo 2) Guvenli HTTPS linki uretiliyor...
echo    Asagida cikan "trycloudflare.com" linkini telefonunda acabilirsin.
echo    NOT: Bu linki kimseyle paylasma! Kapatmak icin pencereyi kapat.
echo ==================================================

where cloudflared > nul 2>&1
if %errorlevel%==0 (
    cloudflared tunnel --url %TARGET%
) else if exist "%ProgramFiles(x86)%\cloudflared\cloudflared.exe" (
    "%ProgramFiles(x86)%\cloudflared\cloudflared.exe" tunnel --url %TARGET%
) else if exist "%ProgramFiles%\cloudflared\cloudflared.exe" (
    "%ProgramFiles%\cloudflared\cloudflared.exe" tunnel --url %TARGET%
) else (
    echo [HATA] cloudflared bulunamadi!
    echo Kurmak icin PowerShell'de calistir:
    echo   winget install --id Cloudflare.cloudflared -e
)
pause
