@echo off
rem Tragaluz: try open gate on the ZV-E1, install it and take it out, in one window. No console: it closes at once
rem The pythonw.exe of some environments opens a console behind the window. The one in the folder that they were made from does not
cd /d "%~dp0"
set "W="
if exist "python\pythonw.exe" set "W=python\pythonw.exe"
if not defined W if exist ".venv\pyvenv.cfg" for /f "usebackq tokens=1,* delims==" %%a in (".venv\pyvenv.cfg") do if "%%a"=="home " for /f "tokens=*" %%c in ("%%b") do if exist "%%c\pythonw.exe" set "W=%%c\pythonw.exe"
if not defined W for /f "usebackq delims=" %%p in (`py -3.12 -c "import sys;print(sys.base_prefix)" 2^>nul`) do if exist "%%p\pythonw.exe" set "W=%%p\pythonw.exe"
if not defined W for /f "usebackq delims=" %%p in (`python -c "import sys;print(sys.base_prefix if sys.version_info[:2]==(3,12) else '')" 2^>nul`) do if exist "%%p\pythonw.exe" set "W=%%p\pythonw.exe"
if not defined W goto none
start "" "%W%" -I -B -X utf8 window\tragaluz.py
exit /b 0
:none
echo Python 3.12 is missing. Install it from https://www.python.org/downloads/ and open Tragaluz again.
echo Falta Python 3.12. Instalalo desde https://www.python.org/downloads/ y abre Tragaluz otra vez.
echo.
pause
