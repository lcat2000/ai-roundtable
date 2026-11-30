@echo off
rem AI Roundtable installer for Windows - double-click to run.
rem Runs install.ps1 in this folder. No administrator rights needed.
rem "-ExecutionPolicy Bypass" applies to this one PowerShell process only.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
echo.
pause
