@echo off
rem Practice mode: ARCHIE with three pretend cameras, for learning the steps.
rem Uses its own folder (Documents\mocap-practice) so nothing mixes with real data.
call "%~dp0Start ARCHIE.bat" --simulate 3 --port 8775 --work-dir "%USERPROFILE%\Documents\mocap-practice"
