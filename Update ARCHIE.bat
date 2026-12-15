@echo off
setlocal
rem Gets the newest ARCHIE code from GitHub for the branch this laptop is on.
rem It only downloads: it never uploads anything and never adds or deletes your files.
rem Close ARCHIE first.
cd /d "%~dp0"
for /f "delims=" %%b in ('git branch --show-current') do set "BRANCH=%%b"
echo ARCHIE is on branch %BRANCH%. Getting the newest code from GitHub...
git fetch origin --prune || goto :fail
git status --short
git pull --ff-only origin %BRANCH% || goto :fail
echo.
git log --oneline -3
echo.
echo Up to date. Start ARCHIE again.
pause
exit /b 0

:fail
echo.
echo It didn't update. If it says the branch isn't on GitHub, it hasn't been pushed yet.
echo If it says your changes would be overwritten, tell Claude what "git status" listed above.
pause
exit /b 1
