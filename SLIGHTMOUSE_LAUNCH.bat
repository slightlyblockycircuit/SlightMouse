@echo off
setlocal EnableExtensions
title SlightMouse V0.4.3 - Build and Launch

rem ==========================================================
rem  SlightMouse V0.4.3 - ONE file does everything:
rem  1. Downloads dependencies and the MediaPipe hand model
rem  2. Installs/updates the app in C:\Program Files\SlightMouse
rem  3. Creates a Desktop shortcut
rem  4. Asks whether to start at sign-in
rem  5. Can launch the app immediately
rem
rem  Test switches: /silent-boot or /silent-noboot
rem ==========================================================

rem ---- Self-elevate so Program Files is writable ----
rem "net session" is not a reliable admin test (it can succeed unelevated),
rem so ask the Windows token directly.
powershell -NoProfile -Command "if (([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) { exit 0 } else { exit 1 }"
if errorlevel 1 goto ELEVATE
goto ADMIN_OK
:ELEVATE
echo Requesting administrator rights - please allow the Windows UAC prompt ...
rem Start-Process rejects an empty -ArgumentList, so only pass it when set.
set "ELEV_ARGS=%*"
if not defined ELEV_ARGS goto ELEVATE_PLAIN
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
goto ELEVATE_ASKED
:ELEVATE_PLAIN
powershell -NoProfile -ExecutionPolicy Bypass -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
:ELEVATE_ASKED
if errorlevel 1 (
  echo.
  echo Administrator rights were not granted.
  echo Right-click this file and choose "Run as administrator" to install SlightMouse.
  pause
)
exit /b

:ADMIN_OK
cd /d "%~dp0"
rem Program files may sit in a subfolder next to this launcher (like the
rem SlightMouse-0.4.1\main.py layout) or directly beside it.  Use whichever
rem folder actually contains main.py.
set "SRC=%~dp0"
if exist "%~dp0main.py" goto SRC_READY
for /d %%D in ("%~dp0*") do if exist "%%D\main.py" set "SRC=%%D\"
:SRC_READY
if "%SRC:~-1%"=="\" set "SRC=%SRC:~0,-1%"
set "DEST=%ProgramFiles%\SlightMouse"
set "BOOT_ANSWER="
set "LAUNCH_ANSWER="
if /I "%~1"=="/silent-boot" (
  set "BOOT_ANSWER=Y"
  set "LAUNCH_ANSWER=N"
)
if /I "%~1"=="/silent-noboot" (
  set "BOOT_ANSWER=N"
  set "LAUNCH_ANSWER=N"
)

echo ============================================
echo  SlightMouse V0.4.3 - build and launch
echo  Program folder: %DEST%
echo ============================================
echo.

rem ---- Close a running copy (only our own launcher) ----
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -like '*start_slightmouse_v4.pyw*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>&1

if not exist "%DEST%" mkdir "%DEST%"
if errorlevel 1 goto FAILED

rem ---- Copy program files, preserving settings and the venv ----
if /I "%SRC%"=="%DEST%" goto NO_COPY
robocopy "%SRC%" "%DEST%" /E /XD .venv __pycache__ /XF config.json /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto FAILED
:NO_COPY

rem ---- Let the current user save settings inside Program Files ----
set "USERACL=%USERDOMAIN%\%USERNAME%"
if "%USERDOMAIN%"=="" set "USERACL=%USERNAME%"
icacls "%DEST%" /grant "%USERACL%:(OI)(CI)M" /T >nul 2>&1

rem ---- Download the MediaPipe hand model (not bundled in the repo) ----
set "SM_MODEL=%DEST%\assets\hand_landmarker.task"
if exist "%SM_MODEL%" goto MODEL_OK
if not exist "%DEST%\assets" mkdir "%DEST%\assets"
echo Downloading the hand model (about 8 MB) ...
powershell -NoProfile -Command "Invoke-WebRequest -Uri 'https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/1/hand_landmarker.task' -OutFile $env:SM_MODEL -UseBasicParsing"
if errorlevel 1 goto MODEL_FAILED
:MODEL_OK

rem ---- Create or refresh the virtual environment ----
if exist "%DEST%\.venv\Scripts\python.exe" goto VENV_OK
echo Creating virtual environment in %DEST%\.venv ...
py -3.11 -m venv "%DEST%\.venv"
if errorlevel 1 goto PY_FAILED
:VENV_OK
echo Downloading and checking dependencies ...
"%DEST%\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "%DEST%\requirements.txt"
if errorlevel 1 goto PIP_FAILED

rem ---- Icon for the shortcuts (optional) ----
set "SM_ICON="
"%DEST%\.venv\Scripts\python.exe" -c "import sys;sys.path.insert(0,r'%DEST%');from tray import _image;_image(64).save(r'%DEST%\SlightMouse.ico')" >nul 2>&1
if exist "%DEST%\SlightMouse.ico" set "SM_ICON=%DEST%\SlightMouse.ico"

rem ---- Shortcut variables ----
set "SM_PYW=%DEST%\.venv\Scripts\pythonw.exe"
set "SM_SCRIPT=%DEST%\start_slightmouse_v4.pyw"
set SM_ARGS="%SM_SCRIPT%"
set "SM_LINK=%USERPROFILE%\Desktop\SlightMouse.lnk"
set "SM_STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\SlightMouse.lnk"

rem ---- Desktop shortcut ----
powershell -NoProfile -Command "$sh=New-Object -ComObject WScript.Shell; $sc=$sh.CreateShortcut($env:SM_LINK); $sc.TargetPath=$env:SM_PYW; $sc.Arguments=$env:SM_ARGS; $sc.WorkingDirectory=$env:DEST; if($env:SM_ICON){$sc.IconLocation=$env:SM_ICON}; $sc.Save()"
if errorlevel 1 goto SHORTCUT_FAILED
echo Desktop shortcut created.

rem ---- Ask about start at sign-in ----
if defined BOOT_ANSWER goto BOOT_CHOSEN
choice /C YN /N /M "Start SlightMouse when you sign in? [Y/N] "
if errorlevel 2 goto BOOT_NO
set "BOOT_ANSWER=Y"
goto BOOT_CHOSEN
:BOOT_NO
set "BOOT_ANSWER=N"
:BOOT_CHOSEN
if /I "%BOOT_ANSWER%"=="N" goto BOOT_OFF
powershell -NoProfile -Command "$sh=New-Object -ComObject WScript.Shell; $sc=$sh.CreateShortcut($env:SM_STARTUP); $sc.TargetPath=$env:SM_PYW; $sc.Arguments=$env:SM_ARGS; $sc.WorkingDirectory=$env:DEST; if($env:SM_ICON){$sc.IconLocation=$env:SM_ICON}; $sc.Save()"
echo Start-at-login enabled.
goto BOOT_DONE
:BOOT_OFF
if exist "%SM_STARTUP%" del /Q "%SM_STARTUP%" >nul
echo Start-at-login disabled.
:BOOT_DONE

rem ---- Ask about launching now ----
if defined LAUNCH_ANSWER goto LAUNCH_CHOSEN
choice /C YN /N /M "Launch SlightMouse now? [Y/N] "
if errorlevel 2 goto LAUNCH_NO
set "LAUNCH_ANSWER=Y"
goto LAUNCH_CHOSEN
:LAUNCH_NO
set "LAUNCH_ANSWER=N"
:LAUNCH_CHOSEN
if /I "%LAUNCH_ANSWER%"=="Y" start "" /D "%DEST%" "%SM_PYW%" "%SM_SCRIPT%"

echo.
echo Done. SlightMouse V0.4.3 is installed in %DEST%
echo Settings stay in %DEST%\config.json across updates.
exit /b 0

:FAILED
echo.
echo Installation failed. Check the message above and try again.
pause
exit /b 1
:PY_FAILED
echo.
echo Could not create the virtual environment. Install Python 3.11 and retry.
pause
exit /b 1
:PIP_FAILED
echo.
echo Dependency installation failed. Check your internet connection and retry.
pause
exit /b 1
:MODEL_FAILED
echo.
echo Could not download the hand model. Check your internet connection and retry.
pause
exit /b 1
:SHORTCUT_FAILED
echo.
echo Could not create the desktop shortcut.
pause
exit /b 1
