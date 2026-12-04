@echo off
rem Practice mode: the mocap app with pretend cameras, for learning the steps.
rem Uses its own folder (Documents\mocap-practice) so nothing mixes with real data.
call "%~dp0Start Mocap.bat" --simulate 2 --port 8775 --work-dir "%USERPROFILE%\Documents\mocap-practice"
