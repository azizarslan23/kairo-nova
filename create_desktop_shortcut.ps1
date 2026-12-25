# Creates Desktop and Start Menu shortcuts for J.A.R.V.I.S. on Windows 11
$ProjectDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppScript = Join-Path $ProjectDir "jarvis_app.pyw"
$IconPath = Join-Path $ProjectDir "assets\jarvis.ico"

$Target = $null
$VenvPy = Join-Path $ProjectDir ".venv\Scripts\python.exe"
$VenvPyw = Join-Path $ProjectDir ".venv\Scripts\pythonw.exe"
if ((Test-Path $VenvPy) -and (Test-Path $VenvPyw)) {
    & $VenvPy -c "import customtkinter, pystray, openai" 2>$null
    if ($LASTEXITCODE -eq 0) {
        $Target = $VenvPyw
    }
}

if (-not $Target) {
    $PyCmd = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
    if (-not $PyCmd) { $PyCmd = (Get-Command python.exe).Source }
    $Target = $PyCmd
}

$Shell = New-Object -ComObject WScript.Shell
$DesktopLink = Join-Path ([Environment]::GetFolderPath("Desktop")) "Jarvis.lnk"
$StartMenuDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
$StartMenuLink = Join-Path $StartMenuDir "Jarvis.lnk"

foreach ($LinkPath in @($DesktopLink, $StartMenuLink)) {
    $Shortcut = $Shell.CreateShortcut($LinkPath)
    $Shortcut.TargetPath = $Target
    $Shortcut.Arguments = "`"$AppScript`""
    $Shortcut.WorkingDirectory = $ProjectDir
    $Shortcut.IconLocation = $IconPath
    $Shortcut.Description = "J.A.R.V.I.S. Kişisel Yapay Zeka Asistanı"
    $Shortcut.Save()
    Write-Output "Created shortcut ($Target): $LinkPath"
}
