@echo off
rem Puts the program in the camera's RAM. Taking the battery out removes it
chcp 65001 >nul
cd /d "%~dp0"
set "P=python\python.exe"
if not exist "%P%" set "P=.venv\Scripts\python.exe"
"%P%" -I -B -X utf8 tools\opengate.py load %*
echo.
pause
