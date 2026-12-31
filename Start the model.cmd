@echo off
rem Starts the model: the model's machine first (for a life with world = "vm" in its life.toml),
rem then the supervisor, in this window. The machine's proxy tells times in the zone the
rem life shows the model times in (its shown_timezone); its tunnel logs in to the machine as the
rem harness's own account there where the life has one (vm_harness_user), else as user.
rem A manual start keeps this window open while the model runs.
rem Ctrl+C here stops the model gently; "Stop the model.cmd" does the same from outside.
rem After an emergency stop it first lets the model's machine run again (or starts it fresh)
rem and brings the model's way out back. The life's folder comes from LIFE.txt, or from the
rem first argument (the window's Start button gives it).
setlocal
cd /d "%~dp0"
title the model: do not close
call :read_life "%~1" || exit /b 1
rem First of all, read here by cmd itself, before anything else runs: the life's stop count
rem (every stop of this life, of any kind, counts it up first), and the model's machine's (every stop
rem of the model's machine counts it up: an emergency stop of any life, the fallback, Emergency
rem stop.cmd with no LIFE.txt), in the machine folder the place file names. A stop made after
rem these lines is never undone or taken back by this start; one made before them is. Then
rem the counts are read whole (the life's and the model's machine's, `generation`, given what cmd read
rem of the machine's): if either has moved meanwhile, a stop was made as this start began, and
rem nothing is started. If either cannot be read, nothing is started.
set "COUNT=0"
if exist "%LIFE%\data\control\stop-generation" (
    set "COUNT="
    set /p COUNT=<"%LIFE%\data\control\stop-generation"
)
rem place-pointer.txt names the place file, and its "machine" line that folder (the rules:
rem harness\place.py, which refuses this start further down for anything unclear in either).
set "POINTER="
set "PLACED="
set "VMROOT="
if exist "place-pointer.txt" for /f "usebackq eol=# delims=" %%p in ("place-pointer.txt") do if not defined POINTER set "POINTER=%%p"
if not defined POINTER goto :no_place
if "%POINTER:~0,14%"=="%%LOCALAPPDATA%%" set "POINTER=%LOCALAPPDATA%%POINTER:~14%"
if not exist "%POINTER%" goto :no_place
for /f "usebackq eol=# tokens=1,* delims==" %%a in ("%POINTER%") do if "%%a"=="machine" if not defined PLACED set "PLACED=1" & set "VMROOT=%%b"
if not defined PLACED goto :no_place
rem Beside the place file: the count of the emergency stops of every run. For a run without a
rem machine it does what the machine's count does for the others (harness\power.py compares it).
set "HARNESS_COPY_COUNT_READ=0"
for %%I in ("%POINTER%") do set "COPYCOUNT=%%~dpIstop-generation"
if exist "%COPYCOUNT%" (
    set "HARNESS_COPY_COUNT_READ=unreadable"
    set /p HARNESS_COPY_COUNT_READ=<"%COPYCOUNT%"
)
rem This copy can have a second machine, which place-2.txt beside the place file names. The same is
rem read of that one, for a run that has it (harness\power.py, SECOND_READ).
set "HARNESS_SECOND_MACHINE_READ="
set "HARNESS_SECOND_COUNT_READ=0"
set "HARNESS_SECOND_WINDOW_COUNT_READ="
for %%I in ("%POINTER%") do set "PLACE2=%%~dpIplace-2.txt"
if exist "%PLACE2%" for /f "usebackq eol=# tokens=1,* delims==" %%a in ("%PLACE2%") do if "%%a"=="machine" if not defined HARNESS_SECOND_MACHINE_READ set "HARNESS_SECOND_MACHINE_READ=%%b"
if not defined HARNESS_SECOND_MACHINE_READ goto :second_read
if exist "%HARNESS_SECOND_MACHINE_READ%\run\window-generation" (
    set "HARNESS_SECOND_WINDOW_COUNT_READ=unreadable"
    set /p HARNESS_SECOND_WINDOW_COUNT_READ=<"%HARNESS_SECOND_MACHINE_READ%\run\window-generation"
)
if exist "%HARNESS_SECOND_MACHINE_READ%\run\stop-generation" (
    set "HARNESS_SECOND_COUNT_READ=unreadable"
    set /p HARNESS_SECOND_COUNT_READ=<"%HARNESS_SECOND_MACHINE_READ%\run\stop-generation"
)
:second_read
set "MCOUNT=0"
set "BEGAN="
if not defined VMROOT goto :no_machine_count
rem A window close writes its own count against the raw machine count. A later
rem emergency changes the raw count and supersedes the window receipt.
set "HARNESS_WINDOW_COUNT_READ="
if exist "%VMROOT%\run\window-generation" (
    set "HARNESS_WINDOW_COUNT_READ=unreadable"
    set /p HARNESS_WINDOW_COUNT_READ=<"%VMROOT%\run\window-generation"
)
if exist "%VMROOT%\run\stop-generation" set "MCOUNT="
if exist "%VMROOT%\run\stop-generation" set /p MCOUNT=<"%VMROOT%\run\stop-generation"
for /f "usebackq delims=" %%t in (`.venv\Scripts\python -m harness.power --life "%LIFE%" generation --machine-folder-read "%%VMROOT%%" --machine-count-read "%MCOUNT%" 2^>nul`) do set "BEGAN=%%t"
goto :counts_read
:no_machine_count
for /f "usebackq delims=" %%t in (`.venv\Scripts\python -m harness.power --life "%LIFE%" generation 2^>nul`) do set "BEGAN=%%t"
:counts_read
set "HARNESS_WINDOW_COUNT_READ="
set "HARNESS_COPY_COUNT_READ="
set "HARNESS_SECOND_COUNT_READ="
set "HARNESS_SECOND_WINDOW_COUNT_READ="
if not defined BEGAN (
    echo The stop count of this life could not be read, so the model was not started.
    exit /b 1
)
if "%BEGAN%"=="moved" (
    echo A stop of the model's machine was made as this start began ^(or its stop count could not be read^), so the model was not started.
    exit /b 1
)
if "%BEGAN%"=="all-stopped" (
    echo An emergency stop was made as this start began ^(or its count could not be read^), so the model was not started.
    exit /b 1
)
set "BEGAN_LIFE="
for /f "tokens=1 delims=+" %%c in ("%BEGAN%") do set "BEGAN_LIFE=%%c"
if not "%BEGAN_LIFE%"=="%COUNT%" (
    echo A stop was made as this start began ^(or the stop count could not be read^), so the model was not started.
    exit /b 1
)
rem A window launch may have been delayed before cmd read either count.
if "%~2"=="--window-generation" if not "%~3"=="%BEGAN%" (
    echo A stop count changed after Start was requested, so the model was not started.
    exit /b 1
)
rem Before anything is brought back or started (after the counts, so a stop made meanwhile
rem stands): never from a process with administrator rights, which your own Emergency stop.cmd,
rem at normal rights, could not stop; never with older code than the life last ran with
rem (harness\startguard.py). It can only refuse this start: no stop goes through it.
.venv\Scripts\python -m harness.startguard --life "%LIFE%"
if %errorlevel% neq 0 (
    echo.
    exit /b 1
)
rem One process checks settings and ownership, resumes, checks for an ended life,
rem starts or reuses the machine and waits for the supervisor. A gentle stop keeps
rem the window open with its close handler armed, before cmd asks about Ctrl+C.
.venv\Scripts\python -m harness.startwindow --life "%LIFE%" run --began-generation "%BEGAN%" --machine-folder-read "%VMROOT%"
if %errorlevel% equ 4 (
    echo This start did not complete. The lines above say why.
    exit /b 1
)
if %errorlevel% equ 3 exit /b 0
if %errorlevel% equ 6 goto :still_running
if %errorlevel% equ 5 exit /b 0
if %errorlevel% neq 0 goto :not_known
echo The model is not running now.
exit /b 0
:not_known
echo What still runs of the model's could not be looked at: the lines above say why. If the model's machine still runs, closing this window does not shut it down; Stop the model.cmd answered Y does.
exit /b 1
:still_running
echo So the model may still be running: the line above says what was found.
exit /b 1

:no_place
echo Where the model's machine is could not be read ^(place-pointer.txt and the file it names^), so the model was not started.
exit /b 1

:read_life
rem The life's folder: the argument given, or the one-line file LIFE.txt beside this file.
set "LIFE=%~1"
if not defined LIFE if exist "%~dp0LIFE.txt" set /p LIFE=<"%~dp0LIFE.txt"
rem (Each step only once LIFE holds something: a substitution in an empty variable leaves
rem text that breaks the line, and cmd then ends the whole file.)
if not defined LIFE goto :no_life
set "LIFE=%LIFE:"=%"
if not defined LIFE goto :no_life
rem (A folder given with a "\" at its end would escape the quote after it.)
if "%LIFE:~-1%"=="\" set "LIFE=%LIFE:~0,-1%"
if not defined LIFE goto :no_life
rem (Made a full path: a harness is started only with its life's full path.)
for %%I in ("%LIFE%") do set "LIFE=%%~fI"
if defined LIFE exit /b 0
:no_life
echo The file LIFE.txt is missing or empty.
echo Put the folder of the model's life in it, on one line, for example:
echo     C:\Runs\first
echo LIFE.txt goes in the same folder as this file: "%~dp0"
echo.
exit /b 1
