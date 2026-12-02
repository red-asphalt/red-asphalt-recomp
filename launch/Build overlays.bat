@echo off
rem Build, then compile every captured overlay to native code.
call "%~dp0_launch.bat" build.py --overlays --jobs %NUMBER_OF_PROCESSORS%
if not errorlevel 1 pause
