@echo off
title K.A.I.R.O. UI Builder
cd /d "%~dp0ui-ts"
echo [1/2] npm paketleri kuruluyor...
call npm install
if errorlevel 1 (
    echo HATA: npm install basarisiz oldu.
    pause
    exit /b 1
)
echo [2/2] TypeScript + React + Vite derleniyor...
call npm run build
if errorlevel 1 (
    echo HATA: npm run build basarisiz oldu.
    pause
    exit /b 1
)
echo.
echo TAMAMLANDI! ui-ts\dist olusturuldu.
echo FastAPI sunucusu bir sonraki acilista otomatik olarak yeni React arayuzunu sunacak.
pause
