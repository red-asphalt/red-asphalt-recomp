@echo off
rem Shared helper for the launchers in this folder: finds Python 3 and runs
rem recomp\tools\local\<script> with the remaining arguments. Keeps the
rem console open when something fails so the message can be read.
setlocal
set "ROOT=%~dp0.."
set "SCRIPT=%~1"
shift
set "ARGS="
:collect
if "%~1"=="" goto run
set ARGS=%ARGS% %1
shift
goto collect
:run
set "PY="
where python >nul 2>nul && set "PY=python"
if not defined PY where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    echo Python 3 was not found on PATH. Install it from python.org and try again.
    pause
    exit /b 1
)
%PY% "%ROOT%\recomp\tools\local\%SCRIPT%"%ARGS%
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
    echo.
    echo %SCRIPT% exited with code %RC%.
    pause
)
exit /b %RC%
