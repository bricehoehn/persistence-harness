@echo off
rem EMERGENCY STOP. At once, in this order, each step on its own: the model's way out to the
rem internet is cut, the model and the model server are ended (a reply the model was writing is kept
rem when there is time), the model's machine is frozen, and a line goes into ALERT.txt.
rem It works when the model is hung and when no supervisor runs. Running it twice is safe.
rem It stops every life whose harness runs on this computer, the one LIFE.txt names first;
rem with no LIFE.txt, those it finds, and the model's machine all the same.
rem To continue afterwards: Start the model.cmd.
setlocal
set "ERRORLEVEL="
cd /d "%~dp0"
echo EMERGENCY STOP: starting. Leave this window open until the monitor confirms takeover or a result appears.
if defined EMERGENCY_STOP_TEST_FOLDER echo WARNING: EMERGENCY_STOP_TEST_FOLDER is set in this window ("%EMERGENCY_STOP_TEST_FOLDER%"). It is meant for the automated checks only; the stop says below whether it was honoured.
call :read_life
rem The stop runs apart from this window: scripts\emergency_runner.py, started with pythonw.exe
rem (no console at all, so nothing done to this window reaches it, even in its first moment),
rem starts itself again at once in a console of its own that is never shown, and from there
rem runs the Python stop, and the fallback (scripts\emergency_fallback.ps1, which needs nothing
rem from the harness) if the Python stop has not begun within 2 seconds, has not cut the model's way
rem out within 10 seconds of that, has not finished within 2 minutes, or has finished without
rem everything known to be stopped. So closing this window, or Ctrl+C in it, never cuts the
rem stop short. This window shows what it said once it has finished.
rem Pass paths in the environment so a life folder is not part of the PowerShell code.
set "RANDOM="
:choose_tag
set "ID=%RANDOM%%RANDOM%%RANDOM%%RANDOM%%RANDOM%%RANDOM%"
set "TAG=%TEMP%\emergency-stop-%ID%"
mkdir "%TAG%" 2>nul || if exist "%TAG%" goto :choose_tag
set "TAG=%TAG%\stop"
set "EMERGENCY_STOP_LIFE=%LIFE%"
set "EMERGENCY_STOP_OUTPUT=%TAG%-output.txt"
set "EMERGENCY_STOP_RUNNER_FILE=%TAG%-runner.txt"
set "EMERGENCY_STOP_DONE_FILE=%TAG%-done.txt"
set "EMERGENCY_STOP_GATE=Local\emergency-stop-%ID%"
set "EMERGENCY_STOP_SCRIPT=%~dp0scripts\emergency_fallback.ps1"
set "EMERGENCY_STOP_FALLBACK_OUTPUT=%TAG%-fallback.txt"
set "EMERGENCY_STOP_FALLBACK_DONE=%TAG%-fallback-done.txt"
set "PS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
set "RESULT=1"
if not exist ".venv\Scripts\pythonw.exe" goto :no_python
if not exist ".venv\Scripts\python.exe" goto :no_python

rem The primary runs independently. Only fallback ownership uses a semaphore.
rem The caller starts first. Even a late caller stays responsible until a monitor
rem takes the permit or the same 120-second completion budget expires.
start "" /min "%PS%" -NoProfile -NonInteractive -WindowStyle Hidden -ExecutionPolicy Bypass -Command "$start=[Diagnostics.Process]::GetCurrentProcess().StartTime.ToUniversalTime(); $end=$start.AddSeconds(2); $limit=$start.AddSeconds(120); if ([DateTime]::UtcNow -ge $limit) { exit 1 }; $new=$false; $gate=$null; try { $gate=[Threading.Semaphore]::new(1,1,$env:EMERGENCY_STOP_GATE,[ref]$new) } catch { }; if ([DateTime]::UtcNow -ge $limit) { exit 1 }; if ($gate) { try { if (-not $new) { exit 1 }; $left=($end-[DateTime]::UtcNow).TotalMilliseconds; if ($left -le 0) { $left=2000 }; if (($limit-[DateTime]::UtcNow).TotalMilliseconds -gt $left) { [Threading.Thread]::Sleep([int][Math]::Min(2000.0,$left)) }; if ([DateTime]::UtcNow -ge $limit) { exit 1 }; if (-not $gate.WaitOne(0)) { try { [IO.File]::WriteAllText($env:EMERGENCY_STOP_RUNNER_FILE,'accepted') } catch { }; exit 0 } } finally { $gate.Dispose() } }; & $env:EMERGENCY_STOP_SCRIPT -LifeFromEnvironment -Alone" || goto :no_caller
start "" /b .venv\Scripts\pythonw.exe -I scripts\emergency_runner.py
goto :wait_result

:no_caller
rem No PowerShell caller launched. The detached supervisor owns its own fallback.
start "" /b .venv\Scripts\pythonw.exe -I scripts\emergency_runner.py --direct
:wait_result
call :wait_file "%EMERGENCY_STOP_RUNNER_FILE%" 3 "%EMERGENCY_STOP_DONE_FILE%"
if exist "%EMERGENCY_STOP_RUNNER_FILE%" echo The detached monitor has taken over. The stop is not yet confirmed.
call :wait_file "%EMERGENCY_STOP_DONE_FILE%" 600 "%EMERGENCY_STOP_FALLBACK_DONE%"
if exist "%EMERGENCY_STOP_FALLBACK_DONE%" goto :show_fallback
call :read_result "%EMERGENCY_STOP_DONE_FILE%"
call :show "%EMERGENCY_STOP_OUTPUT%" "%EMERGENCY_STOP_DONE_FILE%"
goto :end

:no_python
echo Python is unavailable. Requesting the emergency fallback.
"%PS%" -NoProfile -ExecutionPolicy Bypass -File "%EMERGENCY_STOP_SCRIPT%" -LifeFromEnvironment -Alone
call :wait_file "%EMERGENCY_STOP_FALLBACK_DONE%" 600
rem Only this route has no outstanding Python stop.
call :read_result "%EMERGENCY_STOP_FALLBACK_DONE%"
:show_fallback
if exist "%EMERGENCY_STOP_DONE_FILE%" (
    set "RESULT=1"
    call :show "%EMERGENCY_STOP_OUTPUT%" "%EMERGENCY_STOP_DONE_FILE%"
)
call :show "%EMERGENCY_STOP_FALLBACK_OUTPUT%" "%EMERGENCY_STOP_FALLBACK_DONE%"
:end
if not "%RESULT%"=="0" echo The stop was not confirmed by this window.
echo.
pause
exit /b %RESULT%

:read_result
rem Only a single zero from this operation confirms success.
if not "%~z1"=="1" exit /b 1
"%SystemRoot%\System32\findstr.exe" /b /l /c:"0" "%~1" >nul 2>nul
if "%errorlevel%"=="0" set "RESULT=0"
exit /b 0

:wait_file
rem Waits until the file %1 is there, for at most %2 seconds.
set /a WAITED=0
:wait_file_loop
if exist "%~1" exit /b 0
if not "%~3"=="" if exist "%~3" exit /b 0
if %WAITED% geq %~2 exit /b 1
"%SystemRoot%\System32\PING.EXE" -n 2 127.0.0.1 >nul
set /a WAITED+=1
goto :wait_file_loop

:show
rem Shows what a stop said (%1) once it has finished (%2 there); otherwise where it goes.
echo.
if exist "%~2" goto :show_it
echo No completion was confirmed after 10 minutes. Its outcome is unknown. Output goes to "%~1".
exit /b 0
:show_it
chcp 65001 >nul
if exist "%~1" type "%~1"
del "%~1" "%~2" 2>nul
exit /b 0

:read_life
rem The life's folder, from the one-line file LIFE.txt beside this file (made a full path).
rem Without it the stop still runs: every life found running, and the model's machine.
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
echo The file LIFE.txt is missing or empty, so no life is named: every life whose harness runs on this computer is stopped, and the model's machine.
echo (LIFE.txt goes in the same folder as this file: "%~dp0", with the folder of the model's life on one line.)
exit /b 0
