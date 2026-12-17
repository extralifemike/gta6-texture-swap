@echo off
setlocal
rem texswap_build.bat - part of gta6-texture-swap. Copyright (C) 2026 extralifemike. GPL-3.0-only (see LICENSE).
rem Builds the objects you marked in the game (F10): asks which textures to change and which pictures to use,
rem then makes the copies and swaps. Quit the game first.
rem
rem Settings. By default this folder sits next to your game and Vodka folders:
rem   ...\Grand Theft Auto VI\game   ...\Grand Theft Auto VI\Vodka   ...\Grand Theft Auto VI\texswap-tool
rem If yours are somewhere else, put the full paths on these lines. PY: leave it empty to find Python by itself,
rem or put the full path of python.exe there in quotes, like: set "PY="C:\Python315\python.exe""
set "GAME=%~dp0..\game"
set "VODKA=%~dp0..\Vodka"
set "PY="

for %%I in ("%GAME%") do set "GAME=%%~fI"
for %%I in ("%VODKA%") do set "VODKA=%%~fI"
tasklist /fi "imagename eq vodka.exe" | find /i "vodka.exe" >nul && (echo The game is running. Quit it first. & pause & exit /b)
if not exist "%GAME%\levels.rpf" (echo Can't find the game folder: "%GAME%" has no levels.rpf. Put the right path on the GAME line of this file. & pause & exit /b)
if not exist "%VODKA%\plugins\texswap.asi" (echo Can't find texswap.asi in "%VODKA%\plugins". Install it first, or put the right path on the VODKA line of this file. & pause & exit /b)
if not exist "%~dp0vicerpf.exe" (echo vicerpf.exe is missing. Download vicerpf from https://github.com/0x000NULL/vicerpf and put vicerpf.exe in "%~dp0". & pause & exit /b)
if defined PY goto havepy
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (echo Python 3 was not found. Install it, or put the full path of python.exe on the PY line of this file. & pause & exit /b)
:havepy
%PY% -c "import numpy, PIL" >nul 2>nul || (echo Python needs numpy and Pillow. Run this once:  %PY% -m pip install numpy pillow & pause & exit /b)
cd /d "%~dp0"
%PY% dgtex.py build --game "%GAME%" --vodka "%VODKA%" --vicerpf "%~dp0vicerpf.exe"
pause
