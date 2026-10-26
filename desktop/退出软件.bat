@echo off
rem Stop the LitLib desktop app backend (frees port 8790).
rem The app window (Edge app mode) closes like any window; this bat fully
rem stops the background service when you want a complete shutdown.
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8790 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force }"
echo LitLib stopped.
timeout /t 2 >nul
