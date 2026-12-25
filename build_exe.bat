@echo off
cd /d "%~dp0"
echo [1/2] PyInstaller kuruluyor...
pip install pyinstaller
echo [2/2] Jarvis.exe derleniyor (konsolsuz masaustu uygulamasi)...
pyinstaller --noconfirm --onefile --windowed --name "Jarvis" ^
  --icon "assets\jarvis.ico" ^
  --add-data "assets;assets" ^
  --add-data ".env.example;." ^
  --collect-all customtkinter ^
  jarvis_app.pyw
echo.
echo Tamamlandi! Uygulama: dist\Jarvis.exe
pause
