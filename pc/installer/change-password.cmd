@echo off
rem Changes the password for the viewer and phone app. Signs out every device.
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" & exit /b)
title A.S.D Home Security - change password
"%~dp0camhub.exe" --config "%ProgramData%\HomeCamera\config.json" set-password
rem Tell the recorder this restart was asked for, so it doesn't send a "restarted" alert.
if not exist "%ProgramData%\HomeCamera\health" mkdir "%ProgramData%\HomeCamera\health" >nul 2>&1
echo planned> "%ProgramData%\HomeCamera\health\planned-restart"
schtasks /End /TN "Home Camera" >nul 2>&1
taskkill /F /T /IM camhub.exe >nul 2>&1
timeout /t 2 /nobreak >nul
schtasks /Run /TN "Home Camera" >nul
echo.
pause
