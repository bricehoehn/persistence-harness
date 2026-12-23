@echo off
rem EMERGENCY STOP of the installed program. This file lies beside the version folders and hands
rem over to the "Emergency stop.cmd" of the version named in current.txt; if that is missing or
rem unreadable, to the one of the newest version. It needs nothing else of the program.
setlocal DisableDelayedExpansion
set "NAMED="
set "CHOSEN="
set "NEWEST="
set /a A=-1, B=-1, C=-1, D=-1
if exist "%~dp0current.txt" set /p NAMED=<"%~dp0current.txt"
if defined NAMED set "NAMED=%NAMED:"=%"
if defined NAMED set "NAMED=%NAMED: =%"
for /d %%F in ("%~dp0app-*") do if exist "%%~fF\Emergency stop.cmd" call :look "%%~nxF"
if not defined CHOSEN set "CHOSEN=%NEWEST%"
if not defined CHOSEN goto :none
rem (Without "call", so that no sign in a folder's name is read a second time.)
"%~dp0%CHOSEN%\Emergency stop.cmd"

:none
echo EMERGENCY STOP: no installed version was found beside this file. NOTHING WAS STOPPED.
echo Restart the computer to end everything that is still working.
pause
exit /b 1

:look
if /i "%~1"=="%NAMED%" set "CHOSEN=%~1"
rem The numbers after "app-", compared one by one, so that 1.10 is newer than 1.9.
for /f "tokens=2-5 delims=-." %%G in ("%~1.0.0.0") do call :newer "%~1" %%G %%H %%I %%J
exit /b 0

:newer
if %2 lss %A% exit /b 0
if %2 gtr %A% goto :take
if %3 lss %B% exit /b 0
if %3 gtr %B% goto :take
if %4 lss %C% exit /b 0
if %4 gtr %C% goto :take
if %5 leq %D% exit /b 0
:take
set "NEWEST=%~1"
set "A=%2"
set "B=%3"
set "C=%4"
set "D=%5"
exit /b 0
