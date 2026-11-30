@echo off
rem AI Roundtable launcher - double-click to start
rem Usage: start.cmd                  normal
rem        start.cmd --demo           demo mode, zero tokens
rem        start.cmd --check --live
rem        start.cmd --disable Gemini / --enable Gemini
chcp 65001 >nul
cd /d "%~dp0"
set "PATH=%PATH%;%USERPROFILE%\.local\bin;%LOCALAPPDATA%\agy\bin"

rem Find Python 3.9+ ("python" may be the Microsoft Store placeholder, so test it)
set "PY="
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && set "PY=python" && goto run
py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul && set "PY=py -3" && goto run
if exist "%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" (
  set PY="%LOCALAPPDATA%\Programs\Python\Launcher\py.exe" -3
  goto run
)
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%D\python.exe" set PY="%%D\python.exe"
if defined PY goto run
echo Python 3.9 or later was not found. Please run install.cmd first.
echo.
pause
exit /b 1

:run
%PY% roundtable.py %*
echo.
pause
