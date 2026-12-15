@echo off
setlocal
rem Puts ARCHIE on the desktop, and an ARCHIE folder in the Start menu: ARCHIE, ARCHIE Practice
rem and Update ARCHIE.
rem Double-click it once on each laptop (run it again if this folder moves). Right-click a
rem shortcut in the Start menu and choose "Pin to taskbar" to have it one click away.
set "REPO=%~dp0"
if "%REPO:~-1%"=="\" set "REPO=%REPO:~0,-1%"
echo Making the ARCHIE shortcuts...
cscript //nologo "%REPO%\app\make_shortcuts.vbs" "%REPO%"
if errorlevel 1 (
    echo.
    echo This laptop wouldn't run the shortcut maker. Make them by hand instead:
    echo   right-click "Start ARCHIE.bat" in %REPO%, Show more options, Send to, Desktop ^(create shortcut^),
    echo   then rename the shortcut ARCHIE.
    if /i not "%~1"=="nopause" pause
    exit /b 1
)
echo Done. ARCHIE is on the desktop and in the Start menu.
if /i not "%~1"=="nopause" pause
exit /b 0
