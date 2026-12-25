$procs = Get-CimInstance Win32_Process | Where-Object {
    $_.CommandLine -match 'api_server|cursor_buddy_qt|desktop_window|jarvis_app|start_kairo_next|kairo'
}
foreach ($p in $procs) {
    Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue
    Write-Output ("STOPPED=" + $p.ProcessId + " (" + $p.Name + ")")
}
if (-not $procs) {
    Write-Output "NO_RUNNING_KAIRO_PROCESSES"
}
