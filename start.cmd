@echo off
rem AI Roundtable launcher - double-click to start
rem Usage: start.cmd            normal
rem        start.cmd --demo     demo mode, zero tokens
rem        start.cmd --check --live
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=%PATH%;%LOCALAPPDATA%\agy\bin"
set "PY=python"
where python >nul 2>nul
if not %errorlevel%==0 set "PY=py"
%PY% roundtable.py %*
echo.
pause
