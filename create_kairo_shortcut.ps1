$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut('C:\Users\berkay\Desktop\KAIRO.lnk')
$lnk.TargetPath = 'C:\Users\berkay\Documents\jarvis\start_kairo_next.bat'
$lnk.WorkingDirectory = 'C:\Users\berkay\Documents\jarvis'
$lnk.Description = 'K.A.I.R.O. 3.0 - Hibrit Kontrol Merkezi'
$ico = 'C:\Users\berkay\Documents\jarvis\assets\kairo.ico'
if (-not (Test-Path $ico)) {
    $ico = 'C:\Users\berkay\Documents\jarvis\assets\jarvis.ico'
}
if (Test-Path $ico) {
    $lnk.IconLocation = "$ico,0"
}
$lnk.Save()
Write-Output ("CREATED=" + (Test-Path 'C:\Users\berkay\Desktop\KAIRO.lnk') + " ICON=" + $lnk.IconLocation)
