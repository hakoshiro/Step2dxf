@echo off
rem SPDX-License-Identifier: MIT
rem Copyright (c) 2026 hakoshiro
rem step2dxf launcher for Windows. Double-click, or drop a STEP file on this file.
rem The first run creates .venv in this folder (see setup_env.py).
setlocal
set "SELF=%~f0"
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
rem No Python on this PC, but .venv or .python in this folder may still have a working one.
set "PY=.venv\Scripts\python.exe"
".venv\Scripts\python.exe" -c "import sys" >nul 2>nul
if not errorlevel 1 goto setup
set "PY=.python\python.exe"
".python\python.exe" -c "import sys" >nul 2>nul
if not errorlevel 1 goto setup
goto nopython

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
goto failed

:nopython
rem Show the Japanese text stored at the end of this file (the lines starting with two colons).
rem PowerShell reads it as UTF-8, so it does not depend on the code page of this window.
powershell -NoProfile -Command "Get-Content -LiteralPath $env:SELF -Encoding UTF8 | Where-Object { $_ -match '^::' } | ForEach-Object { $_ -replace '^::' }"
if errorlevel 1 echo Python was not found. Install Python 3.13 (64-bit) from https://www.python.org/downloads/windows/

:failed
pause
exit /b 1

::Pythonが見つかりませんでした。
::
::1. https://www.python.org/downloads/windows/ を開き、
::   Python 3.13 の「Windows installer (64-bit)」をダウンロードします。
::2. インストーラーの最初の画面で「Add python.exe to PATH」にチェックを入れて
::   インストールします。
::3. もう一度 step2dxf.bat をダブルクリックしてください。
::
