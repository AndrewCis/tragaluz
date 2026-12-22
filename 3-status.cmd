@echo off
rem Reads only: saves what the program has done
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" -I -B -X utf8 tools\opengate.py status %*
echo.
pause
