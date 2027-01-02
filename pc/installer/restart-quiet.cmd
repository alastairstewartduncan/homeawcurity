@echo off
rem Run by the "Home Camera Restart" task when a backup is restored (fullbackup.py).
rem ping is used to wait, because timeout does not work without a window.
ping -n 3 127.0.0.1 >nul
schtasks /End /TN "Home Camera" >nul 2>&1
taskkill /F /T /IM camhub.exe >nul 2>&1
ping -n 4 127.0.0.1 >nul
schtasks /Run /TN "Home Camera" >nul
