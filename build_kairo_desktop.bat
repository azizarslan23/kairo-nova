@echo off
title K.A.I.R.O. Desktop Builder
cd /d "%~dp0ui-ts"
echo [1/3] npm ve Electron paketleri kuruluyor...
call npm install
if errorlevel 1 (
    echo HATA: npm install basarisiz oldu.
    pause
    exit /b 1
)
echo [2/3] TypeScript + React arayuzu derleniyor...
call npm run build
if errorlevel 1 (
    echo HATA: npm run build basarisiz oldu.
    pause
    exit /b 1
)
echo [3/3] K.A.I.R.O. Electron masaustu uygulamasi baslatiliyor...
call npm run desktop
