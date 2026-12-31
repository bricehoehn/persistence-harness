<#
Stop the model's virtual machine cleanly.
  1. The model's way out closes first: every egress proxy and ssh tunnel of this machine is ended.
  2. An ACPI power-button press, as when a real computer's power button is pressed
     briefly; the guest shuts itself down and QEMU exits. Only if that has not
     happened within -WaitSeconds is QEMU told to quit at once (like pulling the
     plug), and the script says so.
     A machine an emergency stop (harness\power.py) has frozen is never let run again
     here: while its mark (emergency-stop.txt) is there, QEMU is told to quit at once
     instead. Only `harness.power ... resume` (a start) lets a frozen machine run, and
     then passes -ResumedFirst.
     A machine that is paused (QEMU's query-status says it is not running) without that
     mark cannot answer the power button either: it is said, and QEMU is told to quit at
     once, also without letting it run again. If QEMU does not answer the question (within
     qmp.py's own 10-second limit), the power button is pressed as before.
  3. Remaining verified processes are ended and checked again. Only the QEMU
     from step 2 can be ended here. Only when nothing of the machine runs are
     its records and an emergency stop's mark (emergency-stop.txt) taken away; if
     something still runs, it is named and the script exits with 1. A Python or ssh of which
     Windows tells nothing at all (Hidden, config.ps1) counts as such too, unless the machine is
     proven down without it: the QEMU held since step 2 has exited, and the supervisor recorded
     then has ended. The proxy and its tunnel cannot outlive that supervisor (supervise.py).
  The machine's processes are found as config.ps1 says (Get-VmLeftovers: by their
  records with creation time, and by the machine's own program files and arguments),
  never by a script's name alone, so a test run of the proxy is never ended.

    powershell -ExecutionPolicy Bypass -File vm\stop.ps1
    ... -Second   this copy's second machine instead of the first (config.ps1)

  -ForStart <counts> -ForLife <folder> -ForWindow <id> -MachineCount <count>
  Conditional rollback or close requires the originating window and current machine count.
  Unknown ownership or an intervening emergency stops this script with code 2. Once a later
  start has taken the machine over (stopcount.py window), nothing more is done and the
  script exits with 3 when it had ended nothing yet, with 4 when it had already ended the way
  out, pressed the power button or told QEMU to quit (that start may then have no machine).
  Without them, as every other stop runs it, nothing of this is looked at.
  -GentleOnly with all four of them: one power button request, and never anything forceful. The
  way out stays open until the guest has exited. Unless the exit of the original QEMU is
  confirmed, everything is left running and the script exits with 5: not confirmed, since a
  request already made may still work. A paused or frozen machine is refused with 2.
#>
# -ResumedFirst: harness\power.py resume has let the frozen machine run itself (under its
# lock, for a start begun after the stop), so the power button is pressed as usual although
# the mark is still there; an emergency stop made since has frozen it again, and then it
# stays frozen until QEMU is told to quit.
param([int]$WaitSeconds = 120, [switch]$ResumedFirst, [string]$ForStart = '', [string]$ForLife = '',
      [string]$ForWindow = '', [string]$MachineCount = '', [switch]$GentleOnly, [switch]$Second)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"

# Whether this run has begun to end anything of the machine: set right before each such act, and
# only told by it (Exit-IfTakenOver); nothing here waits for it or is decided by it.
$script:Begun = $false
$script:ForcedExit = $null

function Exit-Unconfirmed([string]$Why) {
    # -GentleOnly: leave everything running, and claim neither a stop nor a running machine.
    Write-Output "$Why Nothing was forced. The outcome is unconfirmed: a shutdown already requested may still complete."
    exit 5
}

function Stop-Leftovers([string[]]$Roles, [string]$Why, $Original = $null) {
    # A later sighting cannot replace the original QEMU's shutdown attempt.
    # Leave a new or previously unverified instance for the final inventory.
    Get-VmLeftovers -IncludeUnknown | Where-Object {
        $Roles -contains $_.Role -and ($_.Role -ne 'qemu' -or
            ($Original -and -not $Original.HasExited -and $Original.Id -eq $_.ProcessId -and
             $Original.StartTime.ToFileTimeUtc() -eq $_.Created -and (Test-SamePath $Original.Path $_.Image)))
    } | ForEach-Object {
        Exit-IfTakenOver
        $script:Begun = $true
        $outcome = Stop-VmProcess $_
        if ($_.Role -eq 'qemu' -and $outcome -eq 'ended') {
            $script:ForcedExit = "QEMU was ended during cleanup."
        }
        Write-Output "$Why`: $($_.Role) $($_.ProcessId) $($_.Name) (found by its $($_.How)): $outcome"
    }
}

function Exit-IfTakenOver {
    if (-not ($ForStart -or $ForLife -or $ForWindow -or $MachineCount)) { return }
    $code = 2
    if ($ForStart -and $ForLife -and $ForWindow -and $MachineCount) {
        try {
            & $VmPython -I "$Scripts\stopcount.py" window $RunDir $ForStart $ForLife $ForWindow $MachineCount | Out-Null
            $code = $LASTEXITCODE
        } catch { $code = 2 }
    }
    if ($code -ne 0 -and $code -ne 3) {
        Write-Output "The window's authority or the stop state could not be confirmed. Nothing further was done."
        exit 2
    }
    if ($code -eq 3 -and $script:Begun) {
        Write-Output "a later start has taken the model's machine over, but this stop had already begun to shut it down: nothing more is ended here, and that start may have no machine, or one without its internet"
        exit 4
    }
    if ($code -eq 3) {
        Write-Output "a later start has taken the model's machine over: it is left to that start"
        exit 3
    }
}

function Stop-LikePowerCut($Qemu, [string]$Why) {
    # QEMU is told to quit. Recorded beside the machine's other logs, for the owner to find later.
    if ($GentleOnly) { Exit-Unconfirmed 'The machine did not shut itself down.' }
    $script:Begun = $true
    Exit-IfTakenOver
    Invoke-Qmp quit $Qemu | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Output "The quit request was not confirmed." }
    else { $script:ForcedExit = "QEMU exited after a quit request." }
    $Qemu.WaitForExit(15000) | Out-Null
    $cut = "$Why. For the model's machine that is like a power cut: what it had not yet written to its disk (up to about 30 seconds) may be lost"
    Write-Output $cut
    Add-Content -ErrorAction SilentlyContinue -Path "$LogDir\power-cuts.log" -Value "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') $cut"
}

# 1. The way out.
if ($GentleOnly -and ($ResumedFirst -or -not ($ForStart -and $ForLife -and $ForWindow -and $MachineCount))) {
    Write-Output "A gentle shutdown needs the start it belongs to. Nothing was requested."
    exit 2
}
Exit-IfTakenOver
# (A refused or unconfirmed gentle request must not leave a running machine without internet.)
if (-not $GentleOnly) { Stop-Leftovers @('proxy', 'tunnel') 'network process' }

# 2. The machine.
$p = Get-VmProcess
$supervisor = $null
if ($p) { try { $supervisor = Read-VmRecords | Where-Object { $_.Role -eq 'supervisor' } } catch { } }
Exit-IfTakenOver
# QEMU's own report of its state (query-status only reads). A paused guest cannot answer the
# power button: pressed anyway, the script waited the whole -WaitSeconds for nothing.
$paused = $null
if ($p -and -not ((Test-Path $EmergencyMark) -and -not $ResumedFirst)) {
    $old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
        $state = (Invoke-Qmp query-status $p 2>$null) -join "`n" | ConvertFrom-Json
        if ($LASTEXITCODE -eq 0 -and $state -and $state.running -is [bool] -and -not $state.running) { $paused = [string]$state.status }
    } catch { $paused = $null }
    $ErrorActionPreference = $old
}
if ($p -and -not (Test-CurrentQemu $p)) { $p.Dispose(); $p = $null }
$guestExited = $false
try {
    if ($p -and (Test-Path $EmergencyMark) -and -not $ResumedFirst) {
        if ($ForStart) { exit 2 }
        # Frozen by an emergency stop: never let run again from here.
        Stop-LikePowerCut $p "an emergency stop is marked: a QEMU quit was requested, without letting it run again"
    } elseif ($p -and $paused) {
        if ($ForStart) { exit 2 }
        # Non-running status, including a suspended guest. Do not resume it to shut down.
        $why = if (Test-Path $EmergencyMark) { "with an emergency stop mark present" } else { "with no emergency stop's mark" }
        Stop-LikePowerCut $p "QEMU reported running=false (status $paused). A quit was requested without resuming the machine, $why"
    } elseif ($p) {
        $script:Begun = $true
        $id, $created = $p.Id, $p.StartTime.ToFileTimeUtc()
        Exit-IfTakenOver
        Invoke-Qmp system_powerdown $p | Out-Null
        if ($LASTEXITCODE -eq 0) {
            Write-Output "QEMU accepted the power button request. Waiting up to $WaitSeconds seconds for exit."
        } elseif ($GentleOnly) {
            Write-Output "The shutdown request was not confirmed. Waiting up to $WaitSeconds seconds for exit."
        } else {
            Write-Output "The shutdown request was not confirmed. Waiting up to $WaitSeconds seconds before forcing exit."
        }
        if ($p.WaitForExit($WaitSeconds * 1000)) {
            $guestExited = $true
            if ((Get-ExitReason $id $created) -eq 'guest-shutdown') {
                Write-Output "QEMU exited after the guest shut itself down."
            } else {
                Write-Output "QEMU exited. Clean shutdown was not verified."
            }
        } elseif (Test-CurrentQemu $p) {
            Stop-LikePowerCut $p "QEMU did not exit within $WaitSeconds seconds: a quit was requested"
        } else {
            $p.Dispose()
            $p = $null
            Write-Output "QEMU identity could not be confirmed after the wait. No quit was requested."
        }
    } else {
        Write-Output "No running QEMU process was confirmed for this machine."
    }
} catch [OperationCanceledException] {
    # The held process exited between the identity check and the QMP request.
    # Other verified roles still get their own cleanup attempts.
    if ($p) { $p.Dispose(); $p = $null }
    Write-Output $_.Exception.Message
}

# Ending the supervisor beside a QEMU that may still run would leave it unsupervised.
if ($GentleOnly -and -not $guestExited) { Exit-Unconfirmed 'The exit of the machine was not confirmed.' }

# 3. Whatever is left (supervise.py normally ends by itself within a second).
Start-Sleep -Seconds 2
Exit-IfTakenOver
Stop-Leftovers @('supervisor', 'proxy', 'tunnel', 'qemu') 'left over' $p

# 4. Looked for again: nothing of the machine may still run.
$end = (Get-Date).AddSeconds(10)
while ($true) {
    $left = @(Get-VmLeftovers -IncludeUnknown)
    $hidden = @($left | Where-Object Hidden)
    if ($hidden -and $p -and $p.HasExited -and (Test-VmSupervisorGone $supervisor)) {
        $left = @($left | Where-Object { -not $_.Hidden })
    } else { $hidden = @() }
    if (-not $left -or (Get-Date) -ge $end) { break }
    Start-Sleep -Seconds 1
}
if ($left) {
    Write-Output ("Machine shutdown unconfirmed. Running or unverified processes remain. Records and any emergency stop mark are kept.`n" +
                  (($left | ForEach-Object { "  $($_.Role) $($_.ProcessId) $($_.Name)" }) -join "`n"))
    exit 1
}
foreach ($path in @($QmpSocket, $ControlSocket, $ViewSocket, $PidFile, "$RunDir\events.sock", "$RunDir\proxy.pid", "$RunDir\supervisor.pid")) {
    Exit-IfTakenOver
    Remove-Item -Force -ErrorAction SilentlyContinue -LiteralPath $path
}
# A conditional stop never removes an emergency mark, including one made during cleanup.
Exit-IfTakenOver
if (-not $ForStart) { Remove-Item -Force -ErrorAction SilentlyContinue $EmergencyMark }
if ($script:ForcedExit) { Write-Output $script:ForcedExit }
if ($hidden) {
    Write-Output ("Windows does not say what these are: " +
                  (($hidden | ForEach-Object { "$($_.Name), process $($_.ProcessId)" }) -join '; ') +
                  ". The machine itself was seen to have ended, so they are not counted.")
}
Write-Output "nothing of the machine runs (checked)"
