@echo off
rem Red Asphalt, the original game: 4:3, original look and timing, no enhancements.
setlocal
set RA_PROFILE=vanilla
set RA_WIDESCREEN=off
set PSX_INTERNAL_RESOLUTION=native
set PSX_TEXTURE_FILTER=0
set PSX_GEOMETRY_CORRECTION=0
set PSX_PERSPECTIVE_TEXTURING=0
start "" "%~dp0Red_Asphalt_Recompiled.exe"
