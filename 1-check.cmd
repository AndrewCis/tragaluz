@echo off
rem Reads only: is it the right camera and firmware?
chcp 65001 >nul
cd /d "%~dp0"
set "P=python\python.exe"
if not exist "%P%" set "P=.venv\Scripts\python.exe"
"%P%" -I -B -X utf8 tools\opengate.py check %*
echo.
pause
