@echo off
setlocal
:menu
cls
echo  Red Asphalt Recompiled
echo  ----------------------
echo   1  Play (16:9 races, xBR textures)
echo   2  Play 4:3
echo   3  Play 16:10
echo   4  Play 21:9
echo   5  Play auto aspect (follows the window)
echo   6  Play Vanilla (the original)
echo   7  Play without native ports
echo   8  Play with debug server
echo   9  Play with differential check
echo   X  Play with sharp original textures
echo   W  Play with tweak panel (live variables, camera)
echo   B  Build
echo   O  Build overlays
echo   T  Test race (scripted)
echo   Q  Quit
echo.
choice /c 123456789XWBOTQ /n /m "Choose: "
set "N=%ERRORLEVEL%"
if "%N%"=="15" exit /b 0
if "%N%"=="1"  call "%~dp0Play.bat"
if "%N%"=="2"  call "%~dp0Play 4-3.bat"
if "%N%"=="3"  call "%~dp0Play 16-10.bat"
if "%N%"=="4"  call "%~dp0Play 21-9.bat"
if "%N%"=="5"  call "%~dp0Play auto aspect.bat"
if "%N%"=="6"  call "%~dp0Play Vanilla.bat"
if "%N%"=="7"  call "%~dp0Play without native ports.bat"
if "%N%"=="8"  call "%~dp0Play debug server.bat"
if "%N%"=="9"  call "%~dp0Play differential check.bat"
if "%N%"=="10" call "%~dp0Play sharp textures.bat"
if "%N%"=="11" call "%~dp0Play with tweak panel.bat"
if "%N%"=="12" call "%~dp0Build.bat"
if "%N%"=="13" call "%~dp0Build overlays.bat"
if "%N%"=="14" call "%~dp0Test race.bat"
goto menu
