# K.A.I.R.O. / NOVA AI — Tek Tıkla Başlatıcı (Chrome CDP + FastAPI Sunucusu)
$ErrorActionPreference = "Continue"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

# 1. Chrome CDP (9222) zaten açık değilse kalıcı profil ile başlat
$CdpListening = Test-NetConnection -ComputerName 127.0.0.1 -Port 9222 -InformationLevel Quiet -WarningAction SilentlyContinue
if (-not $CdpListening) {
    $ChromePaths = @(
        "C:\Program Files\Google\Chrome\Application\chrome.exe",
        "C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
    )
    $ChromeExe = $ChromePaths | Where-Object { Test-Path $_ } | Select-Object -First 1
    if ($ChromeExe) {
        $ProfileDir = Join-Path $env:LOCALAPPDATA "KairoChromeProfile"
        Write-Host "Chrome CDP (port 9222) başlatılıyor..." -ForegroundColor Cyan
        Start-Process -FilePath $ChromeExe -ArgumentList @(
            "--remote-debugging-port=9222",
            "--user-data-dir=$ProfileDir",
            "about:blank"
        )
        Start-Sleep -Seconds 1
    } else {
        Write-Host "Chrome bulunamadı; CDP olmadan devam ediliyor." -ForegroundColor Yellow
    }
} else {
    Write-Host "Chrome CDP (port 9222) zaten aktif." -ForegroundColor Green
}

# 2. K.A.I.R.O. arayüzünü arka planda kısa gecikmeyle aç
$Scheme = "http"
$HostAddr = "127.0.0.1"
$Port = 8765
$Url = "${Scheme}://${HostAddr}:${Port}"
Start-Job -ScriptBlock {
    param($TargetUrl)
    Start-Sleep -Seconds 3
    Start-Process $TargetUrl
} -ArgumentList $Url | Out-Null

# 3. FastAPI sunucusunu başlat
Write-Host "K.A.I.R.O. sunucusu başlatılıyor ($Url)..." -ForegroundColor Green
python -m uvicorn interfaces.api_server:app --host $HostAddr --port $Port
