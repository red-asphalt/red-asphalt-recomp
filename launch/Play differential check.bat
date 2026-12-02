@echo off
rem Modernized profile; every native port call is checked against the
rem recompiled original. Slower. Debug server on 127.0.0.1:4470.
call "%~dp0_launch.bat" run.py --check 1 --debug
