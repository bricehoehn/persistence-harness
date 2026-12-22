@echo off
rem Stops the model gently, as Ctrl+C in the model's window does, and waits until the model has stopped:
rem the reply the model is writing, or the tool call running, finishes first (at most 2
rem minutes; then the model is stopped at once), everything is saved, the model server is unloaded.
rem For a life with the model's machine it then asks whether to shut the machine down too,
rem once the model has stopped (no answer within 20 seconds: the machine keeps running); the
rem stop request is written before the question.
setlocal
set "ERRORLEVEL="
cd /d "%~dp0"
call :read_life || exit /b 1
rem The stop request first, before any question: the model is asked to stop now, whatever the answer.
.venv\Scripts\python -m harness.owner --life "%LIFE%" stop --request-only
set "WORLD="
for /f "usebackq delims=" %%w in (`.venv\Scripts\python -c "import sys; from harness.life_folder import life_settings; print(life_settings(sys.argv[1]).world)" "%LIFE%" 2^>nul`) do set "WORLD=%%w"
set "MACHINE="
if /i not "%WORLD%"=="vm" goto :stop
choice /c YN /t 20 /d N /m "Shut the model's machine down too, once the model has stopped (no answer in 20 seconds: N)"
if not errorlevel 2 set "MACHINE=--with-machine"
:stop
.venv\Scripts\python -m harness.owner --life "%LIFE%" stop %MACHINE%
set "RESULT=%errorlevel%"
echo.
pause
exit /b %RESULT%

:read_life
rem The life's folder, from the one-line file LIFE.txt beside this file.
set "LIFE="
if exist "%~dp0LIFE.txt" set /p LIFE=<"%~dp0LIFE.txt"
rem (Each step only once LIFE holds something: a substitution in an empty variable leaves
rem text that breaks the line, and cmd then ends the whole file.)
if not defined LIFE goto :no_life
set "LIFE=%LIFE:"=%"
if not defined LIFE goto :no_life
rem (A folder given with a "\" at its end would escape the quote after it.)
if "%LIFE:~-1%"=="\" set "LIFE=%LIFE:~0,-1%"
if not defined LIFE goto :no_life
for %%I in ("%LIFE%") do set "LIFE=%%~fI"
if defined LIFE exit /b 0
:no_life
echo The file LIFE.txt is missing or empty.
echo Put the folder of the model's life in it, on one line, for example:
echo     C:\Runs\first
echo LIFE.txt goes in the same folder as this file: "%~dp0"
echo.
pause
exit /b 1
