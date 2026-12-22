@echo off
rem Reads only: is it the right camera and firmware?
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" -I -B -X utf8 tools\opengate.py check %*
echo.
pause
