@echo off
rem SPDX-License-Identifier: MIT
rem Copyright (c) 2026 hakoshiro
rem step2dxf launcher for Windows. Double-click, or drop a STEP file on this file.
rem The first run creates .venv in this folder (see setup_env.py).
setlocal
set "FILE="
if not "%~1"=="" set "FILE=%~f1"
cd /d "%~dp0"
if not exist "setup_env.py" goto notextracted

rem Already set up, and the Python behind .venv still works?
if not exist ".venv\step2dxf-ready.txt" goto find
".venv\Scripts\python.exe" -c "import sys" >nul 2>nul
if not errorlevel 1 goto run

:find
rem "python" may be the Microsoft Store stub, so check that it really starts.
set "PY=py -3"
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 goto setup
set "PY=python"
python -c "import sys" >nul 2>nul
if not errorlevel 1 goto setup
start "" notepad "%~dp0NO_PYTHON.txt"
exit /b 1

:setup
%PY% setup_env.py
if errorlevel 1 goto failed

:run
if defined FILE goto runfile
start "" ".venv\Scripts\pythonw.exe" step2dxf_gui.py
exit /b 0

:runfile
start "" ".venv\Scripts\pythonw.exe" step2dxf_gui.py "%FILE%"
exit /b 0

:notextracted
echo Please extract the whole ZIP file first, then run step2dxf.bat again.
echo ZIP wo "subete tenkai" shite kara, mou ichido jikkou shite kudasai.

:failed
pause
exit /b 1
