@echo off
rem data_stream installer for Windows - double-click to run install.ps1 (same folder).
rem Arguments are passed through, e.g.  install.cmd -Check   /   install.cmd -Mode LauncherOnly -Url http://host:10080/
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
