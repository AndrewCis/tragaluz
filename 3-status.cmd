@echo off
rem Reads only: saves what the program has done
chcp 65001 >nul
cd /d "%~dp0"
set "P=python\python.exe"
if not exist "%P%" set "P=.venv\Scripts\python.exe"
"%P%" -I -B -X utf8 tools\opengate.py status %*
echo.
pause
