# Settings shared by the VM scripts in this folder. Dot-source it: . "$PSScriptRoot\config.ps1"
# Every program and file of the machine lives in one folder (closed to other Windows accounts),
# which the place file names (place.ps1); the scripts live here (read-only to other Windows
# accounts after the lockdown). A copy can have two machines. A script acts on the first one, or,
# started with its switch -Second, on the second.

. "$PSScriptRoot\place.ps1"
$Place         = Read-Place (Split-Path $PSScriptRoot -Parent) -Second:$Second
$VmRoot        = Get-PlacedMachine $Place
$MachineName   = $Place['machine name']
$Qemu          = "$VmRoot\qemu-11.1.0\qemu-system-x86_64.exe"
$QemuImg       = "$VmRoot\qemu-11.1.0\qemu-img.exe"
$Disk          = "$VmRoot\disk\machine.qcow2"
$RunDir        = "$VmRoot\run"
$LogDir        = "$VmRoot\logs"
$QmpSocket     = "$RunDir\qmp.sock"        # for the harness (QmpDesktop); Unix socket file, on no network
$ControlSocket = "$RunDir\control.sock"    # for these scripts; QEMU serves one client per socket
$ViewSocket    = "$RunDir\view.sock"       # for the owner's window (ui\): screen pictures only
$ViewDir       = "$RunDir\view"            # where QEMU writes the window's pictures (labelled with run\)
$PidFile       = "$RunDir\qemu.pid"        # written by supervise.py
$ExitFile      = "$RunDir\last-exit.json"  # written by supervise.py
# Left by an emergency stop (harness\power.py): supervise.py then starts neither QEMU nor a
# proxy again. stop.ps1 and start.ps1 take it away; so does `harness.power ... resume`.
$EmergencyMark = "$VmRoot\emergency-stop.txt"
$Key           = "$VmRoot\keys\harness_ed25519"
$AccountKey    = "$VmRoot\keys\harness-account_ed25519"   # the harness's own account's (supervise.py tunnel_key)
$KnownHosts    = "$VmRoot\keys\known_hosts"
$SshPort       = $Place['ssh port']        # on 127.0.0.1 only
# Windows' own, wherever Windows is (written as harness\config.py WINDOWS_SSH writes it).
$Ssh           = "$([Environment]::SystemDirectory)\OpenSSH\ssh.exe" -ireplace '^C:\\Windows\\System32', 'C:\Windows\System32'
# The only Python the VM scripts run: in the machine's folder, which other accounts cannot change.
$VmPython      = "$VmRoot\egress-python\python.exe"
$Scripts       = $PSScriptRoot

# The egress proxy's rate caps. Their values are at the top of egress_proxy.py (Caps);
# the lines below show them as they were set there. To use another value, take the #
# off its line and set a lower number (a cap is only ever lowered here; a higher one
# starts no machine): supervise.py reads these lines and passes them
# to the proxy as flags, and the description the model is shown is rendered from the same
# values (harness/describe.py), so it says what the proxy does. A line here that
# cannot be read starts no machine.
# $CapConnectionsPerMinute = 300
# $CapConnectionsPerHour = 6000
# $CapAddressesPerHour = 1000
# $CapMailConnectionsPerHour = 30
# $CapMailConnectionsPerDay = 200
# $CapGbOutPerDay = 5                # (GB of 10^9 bytes)
# $CapLookupsPerMinute = 300

$MemoryMB      = 4096       # fixed; no balloon device, so it never grows or shrinks
$Cpus          = 4
$ScreenW       = 1280
$ScreenH       = 800

# The ssh options the harness uses (harness/world/shell.py ssh_options), so a
# check here sees exactly what the harness will see.
$SshArgs = @('-F', 'none', '-i', $Key, '-p', "$SshPort",
             '-o', 'BatchMode=yes', '-o', 'IdentitiesOnly=yes', '-o', 'IdentityAgent=none',
             '-o', 'PreferredAuthentications=publickey', '-o', 'PasswordAuthentication=no',
             '-o', 'KbdInteractiveAuthentication=no', '-o', 'ForwardAgent=no',
             '-o', 'ForwardX11=no', '-o', 'ClearAllForwardings=yes', '-o', 'RequestTTY=no',
             '-o', 'ConnectTimeout=10', '-o', 'LogLevel=ERROR',
             '-o', 'StrictHostKeyChecking=yes', '-o', "UserKnownHostsFile=`"$KnownHosts`"",
             '-o', 'GlobalKnownHostsFile=none', '--', 'user@127.0.0.1')

function Get-GuestSshArgs([string]$Account = 'user') {
    # The ssh options of $SshArgs for logging in as $Account: 'user' (the model's account, through
    # its login shell and ~/.bashrc), or the harness's own account with its own key ($AccountKey,
    # vm\README.txt: a shell that reads no startup file of the model's), so nothing of the model's
    # account takes part in what the scripts ask the machine.
    if ($Account -notmatch '^[a-z_][a-z0-9_-]{0,31}$') { throw "not a usable account name: $Account" }
    if ($Account -eq 'user') { return $SshArgs }
    $i = [Array]::IndexOf($SshArgs, '-i')
    $out = @($SshArgs[0..($SshArgs.Count - 2)])
    $out[$i + 1] = $AccountKey
    return $out + @("$Account@127.0.0.1")
}

# ---- this machine's own processes -------------------------------------------------------
# One rule, used by every script that lists or ends the machine's processes (stop.ps1,
# start.ps1, snapshot.ps1, restore.ps1, tests\test_no_way_out.ps1). A process is this
# machine's only when it is identified as such, never by a script's name alone (a test
# run of the proxy, or another copy of the scripts, mentions the same names):
#   supervisor  the machine's own Python ($VmPython) running supervise.py for this
#               machine's folder ($VmRoot), or the process run\supervisor.pid records
#   proxy       the machine's own Python running egress_proxy.py with this machine's log
#               folder (--log-dir $LogDir\egress), or the process run\proxy.pid records
#   tunnel      Windows' ssh ($Ssh) running the proxy's tunnel command with the
#               corresponding account's key in this machine's keys folder
#   qemu        QEMU's own program file in this machine's folder ($VmRoot\qemu-*\)
# A record counts only when the process with its id also has its creation time and
# its program file, so a record left by a process that has ended, whose id another
# program now has, never names that program. A process whose record is gone (after a
# crash) is still found by its program file and a recognized launch from this
# scripts folder. Unsupported launches stay unverified. Each process is ended
# through one handle, and only if its creation time is still the one listed.
$TunnelMark = '127.0.0.1:3128:127.0.0.1:'   # the proxy's ssh forward (egress_proxy.py tunnel_command)

function New-VmMachine([string]$Root, [string]$Port = $SshPort) {
    # What identifies the processes of the machine in folder $Root (config's own: $VmMachine).
    @{ Root = $Root; Port = $Port; Python = "$Root\egress-python\python.exe"; QemuName = 'qemu-system-x86_64.exe'
       Ssh = $Ssh; Keys = "$Root\keys\"; Disk = "$Root\disk\machine.qcow2"
       RunDir = "$Root\run"; EgressLogDir = "$Root\logs\egress"; TunnelMark = $TunnelMark }
}
$VmMachine = New-VmMachine $VmRoot

function Test-SamePath([string]$A, [string]$B) {
    if (-not $A -or -not $B) { return $false }
    try { return [IO.Path]::GetFullPath($A).TrimEnd('\') -ieq [IO.Path]::GetFullPath($B).TrimEnd('\') }
    catch { return $false }
}

# The other machine of this copy: $null when there is one only, or when it cannot be told apart.
$Other = $null
try { $Other = Read-Place (Split-Path $PSScriptRoot -Parent) -Second:(-not $Second) } catch { }

function Test-VmProgram($Proc, [string]$Program) {
    # 'yes': the process runs $Program (its full program file, compared whole);
    # 'unknown': Windows gave no program file, but its file name is $Program's; else 'no'.
    $path = [string]$Proc.ExecutablePath
    if ($path) { if (Test-SamePath $path $Program) { return 'yes' } else { return 'no' } }
    if ([string]$Proc.Name -ieq [IO.Path]::GetFileName($Program)) { return 'unknown' }
    return 'no'
}

function Test-VmQemuPath([string]$Path, $Machine) {
    # QEMU's program file in the machine's own folder: $Root\qemu-<version>\qemu-system-x86_64.exe.
    if (-not $Path) { return $false }
    try { $full = [IO.Path]::GetFullPath($Path) } catch { return $false }
    $dir = Split-Path $full -Parent
    return ((Split-Path $full -Leaf) -ieq $Machine.QemuName -and (Split-Path $dir -Leaf) -like 'qemu-*' -and
            (Test-SamePath (Split-Path $dir -Parent) $Machine.Root))
}

function Get-VmPathPattern([string]$Path) {
    # Both launchers quote whole paths. A path with spaces cannot be left bare.
    $literal = [regex]::Escape($Path)
    if ($Path -match '[ \t]') { return '"' + $literal + '"' }
    return '(?:"' + $literal + '"|' + $literal + ')'
}

function Get-VmLaunchPatterns($Machine) {
    # Match the generated command lines from the first character. No searching
    # for options in another script's arguments, a module name or inline code.
    $root = $Machine.Root
    $python = Get-VmPathPattern $Machine.Python
    # start.ps1 passes the machine root, two flags and QEMU's fixed prefix.
    $supervisor = ('\A{0} -I {1} {2} [01] [01] ' +
        '(?:--shown-timezone=[A-Za-z0-9_+][A-Za-z0-9_+./-]* )?(?:--tunnel-user=[A-Za-z0-9_][A-Za-z0-9_-]* )?' +
        '(?:--guarded )?-name {3} -nodefaults(?: |\z)') -f $python,
        (Get-VmPathPattern "$Scripts\supervise.py"), (Get-VmPathPattern $root), [regex]::Escape($MachineName)

    # supervise.py. Earlier launches lack timezone, account or lookup flags.
    $proxy = ('\A{0} -I {1} (?:--shown-timezone [A-Za-z0-9_+][A-Za-z0-9_+./-]* --zone-file {2} )?' +
        '--log-dir {3} --qemu-pid [1-9][0-9]{{0,9}} --cafile {4} --tunnel ' +
        '(?:(?:--ssh-user user )?--ssh-key {5}|--ssh-user (?!user )[A-Za-z0-9_][A-Za-z0-9_-]* --ssh-key {6}) ' +
        '--known-hosts {7} --ssh-port {8} ' +
        '--connections-per-minute [1-9][0-9]* --connections-per-hour [1-9][0-9]* ' +
        '--addresses-per-hour [1-9][0-9]* --mail-connections-per-hour [1-9][0-9]* ' +
        '--mail-connections-per-day [1-9][0-9]* --gb-out-per-day ([0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?)' +
        '(?: --lookups-per-minute [1-9][0-9]*)?\z') -f $python,
        (Get-VmPathPattern "$Scripts\egress_proxy.py"), (Get-VmPathPattern "$root\run\shown-timezone.txt"),
        (Get-VmPathPattern $Machine.EgressLogDir), (Get-VmPathPattern "$root\egress-python\cacert.pem"),
        (Get-VmPathPattern "$root\keys\harness_ed25519"), (Get-VmPathPattern "$root\keys\harness-account_ed25519"),
        (Get-VmPathPattern "$root\keys\known_hosts"), $Machine.Port

    # egress_proxy.py. The known-hosts argument contains literal quotes.
    $tunnel = ('\A{0} -F none -i (?:{1}(?=.* -- user@)|{2}(?!.* -- user@)) -p {5} ' +
        '-o BatchMode=yes -o IdentitiesOnly=yes -o IdentityAgent=none ' +
        '-o PreferredAuthentications=publickey -o PasswordAuthentication=no ' +
        '-o KbdInteractiveAuthentication=no -o ForwardAgent=no -o ForwardX11=no ' +
        '-o RequestTTY=no -o ConnectTimeout=10 -o LogLevel=ERROR -o StrictHostKeyChecking=yes ' +
        '-o {3} -o GlobalKnownHostsFile=none -o ExitOnForwardFailure=yes ' +
        '-o ServerAliveInterval=15 -o ServerAliveCountMax=3 -N -R {4}([1-9][0-9]{{0,4}}) ' +
        '-- [A-Za-z0-9_][A-Za-z0-9_-]*@127\.0\.0\.1\z') -f (Get-VmPathPattern $Machine.Ssh),
        (Get-VmPathPattern "$root\keys\harness_ed25519"), (Get-VmPathPattern "$root\keys\harness-account_ed25519"),
        (Get-VmPathPattern ('UserKnownHostsFile=\"' + $root + '\keys\known_hosts\"')),
        [regex]::Escape($Machine.TunnelMark), $Machine.Port
    return @{ Supervisor = $supervisor; Proxy = $proxy; Tunnel = $tunnel }
}

function Select-VmProcesses([object[]]$Processes, [object[]]$Records, $Machine) {
    # Pure: which of $Processes (ProcessId, Name, ExecutablePath, CommandLine, Created:
    # creation time as a FILETIME number or $null) are this machine's, and as what.
    # $Records: (Role 'supervisor'|'proxy', Pid, Created) from run\*.pid. Returns
    # (ProcessId, Name, Role, How 'record'|'program', Created, Image) for each one found.
    # Unverified rows block a clean result, but never authorize an action. Hidden: Windows gave
    # neither its program file nor any sign that it is this machine's.
    $launch = Get-VmLaunchPatterns $Machine
    $othersTunnel = if ($Other -and (Test-SamePath $Machine.Root $VmRoot)) {
        (Get-VmLaunchPatterns (New-VmMachine $Other['machine'] $Other['ssh port'])).Tunnel
    }
    # A second observation of the same id can contradict the first. The one
    # control socket also cannot distinguish two plausible QEMU processes.
    $counts = @{}
    $qemuCount = 0
    foreach ($p in @($Processes)) {
        if ($null -eq $p) { continue }
        $id = [int]$p.ProcessId
        $counts[$id] = 1 + [int]$counts[$id]
        if ((-not $p.ExecutablePath -and $p.Name -ieq $Machine.QemuName) -or
            (Test-VmQemuPath $p.ExecutablePath $Machine)) { $qemuCount++ }
    }
    $reported = @{}
    foreach ($p in @($Processes)) {
        if ($null -eq $p) { continue }
        $id = [int]$p.ProcessId
        $line = [string]$p.CommandLine
        $role = $null; $how = 'program'
        $python = Test-VmProgram $p $Machine.Python
        if ($python -ne 'no') {
            # By record: the same id AND the same creation time (a record never names
            # a process started after the one it was written for).
            $rec = @($Records | Where-Object { $_ -and [int]$_.Pid -eq $id -and
                      ($null -eq $p.Created -or [int64]$_.Created -eq [int64]$p.Created) })
            if ($rec.Count -eq 1 -and $rec[0].Created -gt 0) {
                $role = [string]$rec[0].Role; $how = 'record'
            } elseif ($rec.Count) { $role = 'unverified' }
            elseif ($line -cmatch $launch.Supervisor) { $role = 'supervisor' }
            elseif ($line -cmatch $launch.Proxy) {
                $role = 'unverified'
                $amount = 0.0
                if ([double]::TryParse($Matches[1], [Globalization.NumberStyles]::Float,
                        [Globalization.CultureInfo]::InvariantCulture, [ref]$amount) -and
                    $amount -gt 0 -and -not [double]::IsInfinity($amount)) { $role = 'proxy' }
            }
            elseif (-not $line.Trim() -or ($line.Replace('"', '') -match '(^|[\s\\/])(supervise|egress_proxy)\.py' -and
                    $line -cnotmatch '\A(?:"[^"]+"|[^" \t]+) (?:-I )?-[cm] ')) {
                $role = 'unverified'
            }
        }
        if (-not $role -and (Test-VmProgram $p $Machine.Ssh) -ne 'no') {
            if (-not $line.Trim()) { $role = 'unverified' }
            elseif ($line.IndexOf([string]$Machine.TunnelMark, [StringComparison]::Ordinal) -ge 0) {
                # Aliases and relative key names can neither prove nor exclude this tunnel.
                $role = 'unverified'
                if ($line.IndexOf([string]$Machine.Keys, [StringComparison]::OrdinalIgnoreCase) -ge 0 -and
                    $line -cmatch $launch.Tunnel -and [int]$Matches[1] -le 65535) { $role = 'tunnel' }
                # Shown to be the tunnel of this copy's other machine, by the same whole line. The
                # programs of the two lie in their own folders, so nothing else can be mistaken.
                elseif ($othersTunnel -and $p.ExecutablePath -and $line -cmatch $othersTunnel) { $role = $null }
            }
        }
        if (-not $role) {
            if ($p.ExecutablePath) { if (Test-VmQemuPath ([string]$p.ExecutablePath) $Machine) { $role = 'qemu' } }
            elseif ([string]$p.Name -ieq $Machine.QemuName) { $role = 'unverified' }
        }
        if ($role -and -not $reported[$id]) {
            $reported[$id] = $true
            if ($counts[$id] -gt 1 -or ($role -eq 'qemu' -and $qemuCount -gt 1)) { $role = 'unverified' }
            if (-not $p.ExecutablePath -or $p.Created -le 0) { $role = 'unverified' }
            [pscustomobject]@{ ProcessId = $id; Name = [string]$p.Name; Role = $role; How = $how
                               Created = $p.Created; Image = $p.ExecutablePath
                               Hidden = ($role -eq 'unverified' -and $p.Name -ine $Machine.QemuName -and
                                         -not $p.ExecutablePath -and -not $line.Trim() -and -not $p.Own) }
        }
    }
}

function Read-VmRecords($Machine = $VmMachine) {
    # The supervisor's and the proxy's records (run\supervisor.pid, run\proxy.pid, written
    # by supervise.py with id and creation time); a record without both is left out.
    foreach ($role in 'supervisor', 'proxy') {
        try {
            $r = Get-Content (Join-Path $Machine.RunDir "$role.pid") -Raw -ErrorAction Stop | ConvertFrom-Json
            if (($r.pid -is [long] -or $r.pid -is [int]) -and $r.pid -gt 0 -and
                ($r.created -is [long] -or $r.created -is [int]) -and $r.created -gt 0) {
                [pscustomobject]@{ Role = $role; Pid = [int]$r.pid; Created = [int64]$r.created }
            }
        } catch { }
    }
}

function Get-ProcessCreated([int]$Id) {
    # A running process's creation time as a FILETIME number (what supervise.py and
    # harness\power.py record), or $null.
    $p = $null
    try { $p = [Diagnostics.Process]::GetProcessById($Id); return [int64]$p.StartTime.ToFileTimeUtc() }
    catch { return $null }
    finally { if ($p) { $p.Dispose() } }
}

function Get-VmLeftovers($Machine = $VmMachine, [switch]$IncludeUnknown) {
    # Every process that belongs to this machine (supervisor, egress proxy, ssh tunnel,
    # QEMU), by the rule above. Throws when the processes cannot be listed.
    $found = @(Find-VmLeftovers $Machine)
    if (-not $IncludeUnknown -and $found.Role -contains 'unverified') {
        # Any Python or ssh that is just closing is listed without its program and command line.
        # Look at everything once more. What is still unknown then is never taken for absent.
        Start-Sleep -Seconds 1
        $found = @(Find-VmLeftovers $Machine)
        $unknown = @($found | Where-Object Role -eq 'unverified')
        if ($unknown) {
            throw ('Machine process identity could not be confirmed, also when looked at again (' +
                   (($unknown | ForEach-Object { "$($_.Name), process $($_.ProcessId)" }) -join '; ') +
                   '). A program that runs as administrator hides what it is. If it is yours, close it, then try again.')
        }
    }
    $found
}

function Find-VmLeftovers($Machine) {
    # One look for Get-VmLeftovers, with what could not be identified as 'unverified'.
    $records = @(Read-VmRecords $Machine)
    $names = @('python.exe', 'ssh.exe', $Machine.QemuName, (Split-Path $Machine.Python -Leaf),
               (Split-Path $Machine.Ssh -Leaf))
    $ids = @($records | ForEach-Object { $_.Pid })
    # Bracket CIM with exact FILETIMEs, as in the emergency fallback. A later
    # lookup alone could bind an old command line to a newly reused number.
    $before = @{}
    $qemuIds = @{}
    foreach ($name in ($names | Select-Object -Unique)) {
        $base = [IO.Path]::GetFileNameWithoutExtension($name)
        foreach ($item in [Diagnostics.Process]::GetProcessesByName($base)) {
            if ($name -ieq $Machine.QemuName) { $qemuIds[$item.Id] = $true }
            try { $before[$item.Id] = [int64]$item.StartTime.ToFileTimeUtc() }
            catch { }
            finally { $item.Dispose() }
        }
    }
    $rows = @(Get-CimInstance Win32_Process -ErrorAction Stop |
              Where-Object { ($names -contains $_.Name -or $ids -contains [int]$_.ProcessId) -and $_.ProcessId -ne $PID })
    $procs = @(foreach ($r in $rows) {
        $id = [int]$r.ProcessId
        if ($r.Name -ieq $Machine.QemuName) { $qemuIds.Remove($id) }
        $after = Get-ProcessCreated $id
        $created = if ($after -gt 0 -and $before[$id] -eq $after) { $after }
        [pscustomobject]@{ ProcessId = $id; Name = $r.Name; ExecutablePath = $r.ExecutablePath
                           CommandLine = $r.CommandLine; Created = $created; Own = $false }
    })
    # The list names no program file for a process that runs as administrator. Windows still tells
    # it when asked for that alone: a program that is none of this machine's is left out here.
    # This only ever rules a process out. It never makes one the machine's.
    $dark = @($procs | Where-Object { -not $_.ExecutablePath })
    if ($dark) {
        $whose = Get-VmProgramOwners $Machine @($dark | ForEach-Object { $_.ProcessId })
        foreach ($p in $dark) { $p.Own = $whose[$p.ProcessId] -eq 'own' }
        $procs = @($procs | Where-Object { $_.ExecutablePath -or $whose[$_.ProcessId] -ne 'other' })
    }
    # A QEMU seen before the listing but missing from CIM may have exited.
    # Leave it uncertain for this pass. The next inventory can confirm absence.
    foreach ($missing in $qemuIds.Keys) {
        $procs += [pscustomobject]@{ ProcessId = $missing; Name = $Machine.QemuName
                                    ExecutablePath = $null; CommandLine = $null; Created = $null; Own = $false }
    }
    Select-VmProcesses $procs $records $Machine
}

function Get-VmProgramOwners($Machine, [int[]]$Ids) {
    # {process id: 'own', 'shared' or 'other'} (winproc.py programs). One that is missing: not known.
    $whose = @{}
    try {
        foreach ($line in @(& $VmPython -I "$Scripts\winproc.py" programs $Machine.Root $Machine.Ssh $Ids)) {
            if ($line -match '\A([0-9]+) (own|shared|other)\z') { $whose[[int]$Matches[1]] = $Matches[2] }
        }
    } catch { }
    return $whose
}

function Test-VmSupervisorGone($Record) {
    # Whether the supervisor that $Record names has ended for sure, and no other is recorded.
    if (-not $Record) { return $false }
    $now = @(Read-VmRecords | Where-Object { $_.Role -eq 'supervisor' })
    if ($now | Where-Object { $_.Pid -ne $Record.Pid -or $_.Created -ne $Record.Created }) { return $false }
    $p = $null
    try { $p = [Diagnostics.Process]::GetProcessById($Record.Pid) } catch [ArgumentException] { return $true }
    try { return ([int64]$p.StartTime.ToFileTimeUtc() -ne [int64]$Record.Created) }
    catch { return $false }
    finally { $p.Dispose() }
}

function Stop-VmProcess($Found) {
    # End one process Get-VmLeftovers found, only if it is still that process: its
    # creation time, read through the handle that then ends it. Returns what happened.
    if ($Found.Role -notin 'supervisor', 'proxy', 'tunnel', 'qemu' -or
        -not $Found.Image -or $Found.ProcessId -le 0 -or $Found.Created -le 0) {
        return 'left alone: identity unverified'
    }
    $p = $null
    try {
        try { $p = [Diagnostics.Process]::GetProcessById([int]$Found.ProcessId) }
        catch [ArgumentException] { return 'had already ended' }
        $null = $p.Handle                         # one handle, for the check and the end
        if ([int64]$p.StartTime.ToFileTimeUtc() -ne [int64]$Found.Created) {
            return 'left alone: its id now belongs to another process'
        }
        if (-not (Test-SamePath $p.Path $Found.Image)) { return 'left alone: identity unverified' }
        $p.Kill()
        if (-not $p.WaitForExit(5000)) { return 'exit not confirmed' }
        return 'ended'
    } catch {
        $why = $_.Exception.Message
        return "exit not confirmed ($why)"
    } finally { if ($p) { $p.Dispose() } }
}

function Get-VmProcess($Machine = $VmMachine) {
    # Require one verified instance. A conflicting pid file rules out use
    # of the shared control socket even when there is just one candidate.
    $rows = @(Get-VmLeftovers $Machine -IncludeUnknown | Where-Object { $_.Role -eq 'qemu' })
    if ($rows.Count -ne 1) { return $null }
    $q = $rows[0]
    try {
        $id = [int](Get-Content (Join-Path $Machine.RunDir 'qemu.pid') -Raw -ErrorAction Stop).Trim()
        if ($id -ne $q.ProcessId) { return $null }
    } catch [System.Management.Automation.ItemNotFoundException] { }
    catch { return $null }
    $p = $null
    try {
        $p = Get-Process -Id $q.ProcessId -ErrorAction Stop
        $null = $p.Handle
        if ($p.StartTime.ToFileTimeUtc() -eq $q.Created -and (Test-SamePath $p.Path $q.Image)) { return $p }
    } catch { }
    if ($p) { $p.Dispose() }
    return $null
}

function Test-CurrentQemu($Original) {
    # Recheck after a slow status request or wait. A new instance may have
    # taken over the fixed socket, or the process list may now be ambiguous.
    $current = $null
    try {
        $current = Get-VmProcess
        return ($current -and -not $Original.HasExited -and $current.Id -eq $Original.Id -and
                $current.StartTime.ToFileTimeUtc() -eq $Original.StartTime.ToFileTimeUtc() -and
                (Test-SamePath $current.Path $Original.Path))
    } catch { return $false }
    finally { if ($current) { $current.Dispose() } }
}

function Get-ExitReason([int]$Id, [long]$Created, [string]$Path = $ExitFile, [int]$Tries = 10) {
    # QEMU's own reason for this exact process's exit, which supervise.py records just after it.
    foreach ($try in 1..$Tries) {
        try {
            $exit = Get-Content -Raw -ErrorAction Stop -LiteralPath $Path | ConvertFrom-Json
            # (each of its own type: PowerShell's -eq alone would take true, "7" or a list too)
            if ($exit -is [System.Management.Automation.PSCustomObject] -and
                $exit.pid -is [int] -and $exit.created -is [long] -and $exit.reason -is [string] -and
                $exit.pid -eq $Id -and $exit.created -eq $Created) { return $exit.reason }
        } catch { }
        if ($try -lt $Tries) { Start-Sleep -Milliseconds 500 }
    }
    return 'unknown'
}

function Invoke-Qmp([string[]]$Words, $Original) {
    # Last check of the held handle after the window check.
    if (-not $Original -or $Original.HasExited) {
        throw [OperationCanceledException]::new('The original QEMU is no longer confirmed.')
    }
    & $VmPython -I "$Scripts\qmp.py" $ControlSocket @Words
}

function Invoke-Bounded([string]$Program, [string[]]$Arguments, [int]$Seconds, [switch]$Detailed) {
    # Read bytes directly. A line-oriented pipeline can buffer an unbounded line.
    # Fixed-size streams reject excess bytes even when no newline arrives.
    $limit = 65536
    $out = [IO.MemoryStream]::new([byte[]]::new($limit))
    $err = [IO.MemoryStream]::new([byte[]]::new($limit))
    $proc = [Diagnostics.Process]::new()
    $reply = [pscustomobject]@{ Status = 'command failed'; Text = ''; HasOutput = $false; Cleanup = '' }
    $started = $false
    try {
        $info = $proc.StartInfo
        $info.FileName = $Program
        # Windows argv quoting: double backslashes before quotes and the closing quote.
        $info.Arguments = ($Arguments | ForEach-Object {
            if ($_ -notmatch '\s|"|^$') { $_ }
            else { '"' + ($_ -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"' }
        }) -join ' '
        $info.UseShellExecute = $false
        $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true
        $info.RedirectStandardError = $true
        $info.RedirectStandardInput = $true
        $started = $proc.Start()
        if (-not $started) { throw 'could not start' }
        $proc.StandardInput.Close()
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $reads = [Threading.Tasks.Task[]]@(
            # Keep the first chunk even if a later write exceeds the stream limit.
            $proc.StandardOutput.BaseStream.CopyToAsync($out, 8192)
            $proc.StandardError.BaseStream.CopyToAsync($err)
        )
        $reply.Status = 'timed out'
        if ([Threading.Tasks.Task]::WaitAll($reads, [int]($Seconds * 1000)) -and
            $proc.WaitForExit([int][Math]::Max(0L, $Seconds * 1000L - $clock.ElapsedMilliseconds))) {
            if ($proc.ExitCode -eq 0) {
                $reply.Text = [Text.Encoding]::UTF8.GetString($out.ToArray(), 0, $out.Position).TrimEnd([char[]]"`r`n")
                $reply.Status = 'ok'
            } else { $reply.Status = "exit $($proc.ExitCode)" }
        } elseif ($reads.IsFaulted -contains $true) {
            $reply.Status = 'read failed or exceeded the reply limit'
        }
    } catch {
        $reply.Status = 'command failed or exceeded the reply limit'
    } finally {
        # Keep the original handle and always check for exit after a termination
        # attempt, even if the process ended between the first check and Kill.
        if ($started) {
            try { $exited = $proc.HasExited } catch { $exited = $false; $reply.Cleanup = 'Exit check failed. ' }
            if (-not $exited) {
                try { $proc.Kill() } catch { $reply.Cleanup += 'Command termination failed. ' }
                try { $exited = $proc.WaitForExit(2000) } catch { $exited = $false }
                if (-not $exited) { $reply.Cleanup += 'Command exit unconfirmed. ' }
                elseif ($reply.Cleanup) { $reply.Cleanup += 'Command exit confirmed. ' }
            }
        }
        try { $proc.Dispose() } catch { $reply.Cleanup += 'Process handle cleanup failed. ' }
        # An offline refusal must still see output when cleanup failed. Only the
        # flag survives an incomplete response, never usable command text.
        $reply.HasOutput = $out.Position -gt 0
        try { $out.Dispose() } catch { $reply.Cleanup += 'Output buffer cleanup failed. ' }
        try { $err.Dispose() } catch { $reply.Cleanup += 'Error buffer cleanup failed. ' }
        if ($reply.Cleanup) {
            $reply.Cleanup = $reply.Cleanup.TrimEnd()
            $reply.Status = 'command cleanup failed'
            $reply.Text = ''
        }
    }
    if ($Detailed) { return $reply }
    if ($reply.Cleanup) { throw $reply.Cleanup }
    if ($reply.Status -eq 'ok' -and $reply.Text) { return $reply.Text -split '\r?\n' }
}

# One command in the machine, at most this long (ssh's own 10 seconds to connect included).
$GuestSeconds = 20

function Invoke-Guest([string]$Command, [string]$Account = 'user', [switch]$Detailed) {
    # With -Detailed, distinguish a successful empty response from an incomplete check.
    return Invoke-Bounded $Ssh (@(Get-GuestSshArgs $Account) + @($Command)) $GuestSeconds -Detailed:$Detailed
}
