@echo off
setlocal EnableExtensions
title SlightMouse V0.4.0 Installer

rem ==========================================================
rem  SlightMouse V0.4.0 - one-click install into Program Files
rem  Double-click this file. It asks for admin rights, installs
rem  under C:\Program Files\SlightMouse, creates a desktop
rem  shortcut, asks about start-at-login, and can launch the app.
rem
rem  Test switches (skip the questions):
rem    /silent-boot    install + start at login, do not launch
rem    /silent-noboot  install without start at login, do not launch
rem ==========================================================

rem ---- Self-elevate so we can write to Program Files ----
net session >nul 2>&1
if errorlevel 1 goto ELEVATE
goto ADMIN_OK
:ELEVATE
echo Requesting administrator rights...
powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%*' -Verb RunAs"
exit /b

:ADMIN_OK
cd /d "%~dp0"
set "SRC=%~dp0"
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
echo  Installing SlightMouse V0.4.0
echo  Destination: %DEST%
echo ============================================
echo.

rem ---- Close a running copy of the app (only our launcher) ----
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -eq 'pythonw.exe' -and $_.CommandLine -like '*start_slightmouse_v4.pyw*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }" >nul 2>&1

if not exist "%DEST%" mkdir "%DEST%"
if errorlevel 1 goto FAILED

rem ---- Copy program files. config.json and .venv are never overwritten ----
robocopy "%SRC%" "%DEST%" /E /XD .venv /XF config.json install_program_files.bat /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 goto FAILED
if not exist "%DEST%\config.json" if exist "%SRC%\config.json" copy /Y "%SRC%\config.json" "%DEST%\config.json" >nul

rem ---- Allow the current user to save settings inside Program Files ----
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
echo Checking dependencies...
"%DEST%\.venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "%DEST%\requirements.txt"
if errorlevel 1 goto PIP_FAILED

rem ---- Icon for the shortcuts (optional) ----
set "SM_ICON="
"%DEST%\.venv\Scripts\python.exe" -c "import sys;sys.path.insert(0,r'%DEST%');from tray import _image;_image(64).save(r'%DEST%\SlightMouse.ico')" >nul 2>&1
if exist "%DEST%\SlightMouse.ico" set "SM_ICON=%DEST%\SlightMouse.ico"

rem ---- Shared shortcut variables ----
set "SM_PYW=%DEST%\.venv\Scripts\pythonw.exe"
set "SM_SCRIPT=%DEST%\start_slightmouse_v4.pyw"
set SM_ARGS="%SM_SCRIPT%"
set "SM_LINK=%USERPROFILE%\Desktop\SlightMouse.lnk"
set "SM_STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\SlightMouse.lnk"

rem ---- Desktop shortcut ----
powershell -NoProfile -Command "$sh=New-Object -ComObject WScript.Shell; $sc=$sh.CreateShortcut($env:SM_LINK); $sc.TargetPath=$env:SM_PYW; $sc.Arguments=$env:SM_ARGS; $sc.WorkingDirectory=$env:DEST; if($env:SM_ICON){$sc.IconLocation=$env:SM_ICON}; $sc.Save()"
if errorlevel 1 goto SHORTCUT_FAILED
echo Desktop shortcut created: %SM_LINK%

rem ---- Ask about starting at sign-in ----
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
echo Installation complete. SlightMouse lives in %DEST%
echo Your settings stay in %DEST%\config.json and survive updates.
if not defined LAUNCH_ANSWER pause
exit /b 0

:FAILED
echo.
echo Installation failed while copying files. Check the message above.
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
