@echo off
rem The permanent installer, one step at a time. It has been installed on one real camera only: read PERMANENT.md first
chcp 65001 >nul
cd /d "%~dp0"
set "P=python\python.exe"
if not exist "%P%" set "P=.venv\Scripts\python.exe"
"%P%" -I -B -X utf8 tools\permanent.py %*
echo.
pause
