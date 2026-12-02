@echo off
rem Scripted smoke run: menus, one race on L.A. Track 1, report.
rem Uses a hidden window; screenshots go to recomp\build\smoke\.
call "%~dp0_launch.bat" smoke_race.py --hidden-window --check 1
if not errorlevel 1 pause
