@echo off
rem Starts ARCHIE (the ARC mocap app). Double-click this file, or the ARCHIE shortcut on the desktop
rem or in the Start menu (make_shortcuts.bat makes them).
rem Keep the black window open while you work; closing it closes the app.
title ARCHIE - keep this window open
cd /d "%~dp0"

set "ACT="
for %%D in ("%USERPROFILE%\miniforge3" "%USERPROFILE%\anaconda3" "%USERPROFILE%\miniconda3" "%ProgramData%\miniforge3") do (
    if not defined ACT if exist "%%~D\Scripts\activate.bat" set "ACT=%%~D\Scripts\activate.bat"
)
if not defined ACT (
    echo Can't find Miniforge on this laptop. See envs\README.md to set it up.
    pause
    exit /b 1
)
call "%ACT%" mocap-capture
if errorlevel 1 (
    echo The mocap-capture environment isn't set up. See envs\README.md.
    pause
    exit /b 1
)
python app\mocap_app.py %*
if errorlevel 1 pause
