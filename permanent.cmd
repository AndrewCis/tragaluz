@echo off
rem The permanent installer, one step at a time. Its last step has never been run on a real camera: read PERMANENT.md first
chcp 65001 >nul
cd /d "%~dp0"
".venv\Scripts\python.exe" -I -B -X utf8 tools\permanent.py %*
echo.
pause
