@echo off
rem Generate and build the game from the disc under game\.
call "%~dp0_launch.bat" build.py --jobs %NUMBER_OF_PROCESSORS%
if not errorlevel 1 pause
