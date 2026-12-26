@echo off
rem Puts the USB driver of Windows on the camera, for the steps by hand, and takes it off when you finish
chcp 65001 >nul
cd /d "%~dp0"
set "P=python\python.exe"
if not exist "%P%" set "P=.venv\Scripts\python.exe"
"%P%" -I -B -X utf8 window\driver.py here
pause
