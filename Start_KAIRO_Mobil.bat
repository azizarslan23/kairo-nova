@echo off
title K.A.I.R.O. / NOVA - Mobil Erisim (LAN)
cd /d "%~dp0"
set KAIRO_HOST=0.0.0.0
set KAIRO_PORT=8765
echo ============================================
echo   K.A.I.R.O. / NOVA - TELEFON / MOBIL MODU
echo ============================================
python -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(('8.8.8.8',80)); ip=s.getsockname()[0]; s.close(); print(f'Telefondan ac: http://{ip}:8765')"
echo (Bilgisayar ve telefon ayni Wi-Fi aginda olmali.)
echo Kapatmak icin: CTRL+C
echo ============================================
python interfaces\api_server.py
pause
