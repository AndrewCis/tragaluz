@echo off
rem Puts the program in the camera's RAM. Taking the battery out removes it
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" -I -B -X utf8 tools\opengate.py load %*
echo.
pause
