@echo off
setlocal
rem Double-click launcher for migrate-from-wsl2.ps1.
rem Any extra arguments are passed through, e.g.:
rem   migrate-from-wsl2.cmd -DryRun
rem   migrate-from-wsl2.cmd -Source "D:\old-mybooks" -Force
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0migrate-from-wsl2.ps1" %* -Pause
exit /b %ERRORLEVEL%
