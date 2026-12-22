@echo off
rem Opens the window onto the model in your browser. Leave this window open while you
rem watch; closing it (or Ctrl+C here) closes the window. It changes nothing in the model's life.
setlocal
cd /d "%~dp0"
title the window onto the model (closing this closes the window)
call :read_life || exit /b 1
.venv\Scripts\python -m ui --life "%LIFE%" --open
pause
exit /b 0

:read_life
rem The life's folder, from the one-line file LIFE.txt beside this file.
set "LIFE="
if exist "%~dp0LIFE.txt" set /p LIFE=<"%~dp0LIFE.txt"
if defined LIFE set "LIFE=%LIFE:"=%"
rem (A folder given with a "\" at its end would escape the quote after it.)
if defined LIFE if "%LIFE:~-1%"=="\" set "LIFE=%LIFE:~0,-1%"
if defined LIFE exit /b 0
echo The file LIFE.txt is missing or empty.
echo Put the folder of the model's life in it, on one line, for example:
echo     C:\Runs\first
echo LIFE.txt goes in the same folder as this file: "%~dp0"
echo.
pause
exit /b 1
