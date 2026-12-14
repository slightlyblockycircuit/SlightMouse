@echo off
setlocal
cd /d "%~dp0"

rem SlightMouse V0.4.0 - one-click setup and launch.
rem Double-click to create the venv, download every dependency, then start the app.
rem Optional: run "start.bat --setup-only" to download/install without launching.

if /I "%~1"=="--setup-only" set "SETUP_ONLY=1"

echo ============================================
echo  SlightMouse V0.4.0 - setup and launch
echo ============================================
echo.

rem ---- 1. Find a usable Python (3.11 preferred) ----
where py >nul 2>nul
if errorlevel 1 goto TRY_PYTHON_EXE
py -3.11 -c "import sys" >nul 2>nul
if errorlevel 1 goto TRY_312
set "PYCMD=py -3.11"
goto GOT_PY
:TRY_312
py -3.12 -c "import sys" >nul 2>nul
if errorlevel 1 goto TRY_310
set "PYCMD=py -3.12"
goto GOT_PY
:TRY_310
py -3.10 -c "import sys" >nul 2>nul
if errorlevel 1 goto TRY_PY_ANY
set "PYCMD=py -3.10"
goto GOT_PY
:TRY_PY_ANY
py -3 -c "import sys" >nul 2>nul
if errorlevel 1 goto TRY_PYTHON_EXE
set "PYCMD=py -3"
goto GOT_PY
:TRY_PYTHON_EXE
where python >nul 2>nul
if errorlevel 1 goto NO_PYTHON
set "PYCMD=python"
:GOT_PY

echo Using Python command: %PYCMD%

rem ---- 2. Create the private virtual environment once ----
if exist ".venv\Scripts\python.exe" goto VENV_READY
echo Creating virtual environment .venv ...
%PYCMD% -m venv .venv
if errorlevel 1 goto FAILED
:VENV_READY

rem ---- 3. Download and install every dependency ----
echo Downloading and installing dependencies (only on first run) ...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto FAILED

echo Dependencies ready.

rem ---- 3b. Download the MediaPipe hand model if missing ----
set "SM_MODEL=%~dp0assets\hand_landmarker.task"
if exist "%SM_MODEL%" goto MODEL_OK
if not exist "%~dp0assets" mkdir "%~dp0assets"
echo Downloading the hand model (about 8 MB) ...
powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task' -OutFile $env:SM_MODEL -UseBasicParsing"
if errorlevel 1 goto FAILED
:MODEL_OK

rem ---- 4. Launch the app (no console window) ----
if defined SETUP_ONLY goto DONE
echo Starting SlightMouse ... look for its icon in the system tray.
start "" ".venv\Scripts\pythonw.exe" "start_slightmouse_v4.pyw"
goto DONE

:FAILED
echo.
echo Setup failed. Read the error above, fix it, then run this file again.
pause
exit /b 1

:DONE
echo.
echo Done.
if not defined SETUP_ONLY timeout /t 2 >nul
exit /b 0
