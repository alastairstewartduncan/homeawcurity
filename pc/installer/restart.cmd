@echo off
rem Restarts A.S.D Home Security, for example after changing config.json.
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs" & exit /b)
echo Restarting A.S.D Home Security...
rem Tell the recorder this restart was asked for, so it doesn't send a "restarted" alert.
if not exist "%ProgramData%\HomeCamera\health" mkdir "%ProgramData%\HomeCamera\health" >nul 2>&1
echo planned> "%ProgramData%\HomeCamera\health\planned-restart"
schtasks /End /TN "Home Camera" >nul 2>&1
taskkill /F /T /IM camhub.exe >nul 2>&1
timeout /t 2 /nobreak >nul
schtasks /Run /TN "Home Camera" >nul
echo Done.
timeout /t 3 >nul
