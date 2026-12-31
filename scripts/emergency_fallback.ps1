<#
The emergency stop's fallback: what "Emergency stop.cmd" runs when the emergency stop in
Python (python -m harness.power ... emergency) could not start, or ended before its first
step (a broken harness package, a broken virtual environment). It needs nothing from the
harness package or its Python: only Windows' own process list, the records the harness and
the model's machine's supervisor write, and, to freeze the model's machine, the model's machine's own Python with
vm\qmp.py (no harness code). Where the machine and its programs are comes from the place file
(vm\place.ps1). While that cannot be read, or the life names another machine or port than it, the
steps go on with what the life's settings and the process list show, and the result is NOT KNOWN.
Once the machine it was given is dealt with, it looks for any other machine that this copy's
vm\supervise.py keeps on, and, for a run without a machine, for a QEMU left on in the place file's
machine. Each is cut off and frozen as well, and the result is then NOT KNOWN. Where this copy has
two machines (place-2.txt names the second), both are known: each is marked, cut off and frozen,
whichever the life has, and that alone does not make the result NOT KNOWN.

Each step on its own, in this order, as the Python stop does: (0) the marks that keep
everything stopped (the life's emergency mark, the stop request "now", the model's machine's
emergency-stop.txt); (1) the model's way out is cut: the model's machine's egress proxy and ssh tunnel are
ended; (2) the model is ended: this life's harness (its record, and any harness.run whose command
line names this life's folder) and the model server it recorded; (3) the model's machine is frozen
(QMP stop); if no control socket answers, QEMU is ended; then each is looked for again and
said, with one line in ALERT.txt.

The lives: the one named (-Life), and every other life whose harness runs on this PC (a
harness.run or harness.supervise whose command line names, by its full path, a folder that
holds a life): each gets its marks, its harness and model server are ended by their records,
as for the life named. With no life named (no LIFE.txt), those found are all there is, and
the model's machine is stopped all the same. Any harness still found running at the
end, of any life (or of none that can be told), is reported, and the result is then not
"stopped", as the Python stop does it.

A process is ended only if it is identified as one of these (its program file and command
line, or a record with its creation time), and only if its creation time is still the one
it had when it was found. Nothing is ended by a name alone.

    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\emergency_fallback.ps1 -Life C:\Runs\first
    ... -Life left out: no life named (every life found running is stopped, and the model's machine)
    ... -VmRoot <folder>   the model's machine's folder; by default the one the life's life.toml names
                           (an active top-level vm_qmp_address). The place file's machine is the
                           default with no address or no readable life settings. An ambiguous
                           explicit address does not authorize action on a machine.
    ... -DryRun   says what it would do, and does nothing (no process ended, nothing written)
                  Cannot be combined with -Alone, -OutFile or -DoneFile.
    ... -Alone    (Emergency stop.cmd, when Python cannot start) starts itself again apart from
                  the window that runs it (a console of its own, never shown), so closing that
                  window cannot cut it short; with -LifeFromEnvironment the life comes from
                  EMERGENCY_STOP_LIFE, what it says goes to EMERGENCY_STOP_FALLBACK_OUTPUT and
                  EMERGENCY_STOP_FALLBACK_DONE records its exit code.
                  Only -Life and -LifeFromEnvironment can be supplied with -Alone.
The variable EMERGENCY_STOP_TEST_FOLDER is set only by the tests. Only local lives strictly
inside that folder and verified direct children of the marking process can be selected.
Supervisors are left running because that selection cannot prove their children have exited.
The mark does not identify a private machine. That step stays unknown in a marked run.
It is in force ONLY while that folder holds the mark
emergency-stop-tests-only.json naming the run of the tests that wrote it (its process id and
creation time), and that process still runs; set by accident, it is ignored and said so. While
it is in force, the result says so in capitals.
Every harness still running at the end of step 2 (harness.run or harness.supervise, found by
its command line), whatever its life (one given by a relative folder, one that holds no life),
is ended too, identified by its command line, its creation time and its program file.
Exit code: 0 when the result says everything is stopped (or an ordinary dry run), else 1.
#>
# Reject unsupported combinations at binding time, before relaunch or any file writes.
[CmdletBinding(DefaultParameterSetName='Direct')]
param(
    [string]$Life = '',
    [switch]$LifeFromEnvironment,
    [Parameter(ParameterSetName='Detached')]
    [switch]$Alone,
    [Parameter(ParameterSetName='Direct')]
    [string]$OutFile = '',
    [Parameter(ParameterSetName='Direct')]
    [string]$DoneFile = '',
    [Parameter(ParameterSetName='Direct')]
    [Parameter(ParameterSetName='Preview')]
    [string]$VmRoot = '',                   # default: see machine selection above
    [Parameter(ParameterSetName='Direct')]
    [Parameter(ParameterSetName='Preview')]
    [string]$VmPython = '',                 # default: $VmRoot\egress-python\python.exe
    [Parameter(ParameterSetName='Direct')]
    [Parameter(ParameterSetName='Preview')]
    [string]$Ssh = ("$([Environment]::SystemDirectory)\OpenSSH\ssh.exe" -ireplace '^C:\\Windows\\System32', 'C:\Windows\System32'),
    [Parameter(ParameterSetName='Direct')]
    [Parameter(ParameterSetName='Preview')]
    [string]$ServerName = '',               # default: the place file's engine, else llama-server.exe
    [Parameter(ParameterSetName='Direct')]
    [Parameter(ParameterSetName='Preview')]
    [string]$QmpScript = '',                # default: vm\qmp.py beside this folder
    [Parameter(ParameterSetName='Preview')]
    [switch]$DryRun,
    # Looks only at the processes the records name, as when Windows' list of processes
    # cannot be had (for trying that route on purpose).
    [Parameter(ParameterSetName='Direct')]
    [Parameter(ParameterSetName='Preview')]
    [switch]$RecordsOnly
)
$ErrorActionPreference = 'Continue'
if ($LifeFromEnvironment -and -not $Life) { $Life = [string]$env:EMERGENCY_STOP_LIFE }
$suppliedLife = $Life
$Life = $Life.Trim().Trim('"').TrimEnd('\')
# Read first, and never in the way: whatever is wrong with the place file, the steps go on.
$Place = @{}
$PlaceProblem = ''
$MachineGiven = [bool]$VmRoot
try {
    . (Join-Path (Split-Path $PSScriptRoot -Parent) 'vm\place.ps1')
    $Place = Read-Place (Split-Path $PSScriptRoot -Parent)
} catch { $PlaceProblem = "NOT KNOWN: $($_.Exception.Message)" }
# (While it is unread, a recorded model server may be python.exe as well. So it may on a PC where setup put
# Strata beside llama.cpp: the place file names the one of them that was set up last.)
if (-not $ServerName) { $ServerName = if ($Place['engine']) { ($Place['engine'] -split '\\')[-1] } else { 'llama-server.exe' } }
$EitherEngine = $PlaceProblem -or ($Place['engine'] -and (Test-Path -LiteralPath (Join-Path (Split-Path $PSScriptRoot -Parent) 'Host.exe')))
# The full paths of the owner's own engine programs, as the records of the lives name them.
$script:OwnEngines = @()
function Get-Created([int]$Id) {
    # A running process's creation time as a FILETIME number, or $null.
    $p = $null
    try { $p = [Diagnostics.Process]::GetProcessById($Id); return [int64]$p.StartTime.ToFileTimeUtc() }
    catch { return $null }
    finally { if ($p) { $p.Dispose() } }
}

function Get-Births([string[]]$Programs) {
    # Exact FILETIMEs before CIM. Its own creation dates lose sub-microsecond precision.
    $births = @{}
    foreach ($name in ($Programs | Select-Object -Unique)) {
        if (-not $name) { continue }
        try {
            $base = [IO.Path]::GetFileNameWithoutExtension($name)
            foreach ($item in [Diagnostics.Process]::GetProcessesByName($base)) {
                try { $births[$item.Id] = [int64]$item.StartTime.ToFileTimeUtc() }
                catch { }
                finally { $item.Dispose() }
            }
        } catch { }
    }
    return $births
}

function Confirm-Birth($Before, $After, [string]$Image) {
    if ($Image -and $Before -gt 0 -and $Before -eq $After) { return $Before }
    return $null
}

function Test-FoundImage([string]$Role, [string]$Image, [string]$Expected) {
    if (-not $Image -or ($Expected -and $Image -ine $Expected)) { return $false }
    $name = ($Image -split '[\\/]')[-1]
    if ($Role -eq 'proxy') { return $Image -ieq $VmPython }
    if ($Role -eq 'model server' -and $script:OwnEngines -contains $Image) { return $true }
    if ($Role -eq 'model server') { return $name -ieq $ServerName -or ($EitherEngine -and $name -in 'python.exe', 'llama-server.exe') }
    if ($Role -in 'harness', 'other harness', 'supervisor', 'other supervisor') {
        return $name -match '^pythonw?\.exe$'
    }
    # Only the listing can establish the tunnel or machine role.
    return $Expected -and $Role -in 'tunnel', 'qemu'
}

# The tests' variable: in force only while its folder holds the mark of a run of the tests that
# still runs (harness\power.py TEST_MARK); else ignored, and said.
$TestFolder = ''
$TestNote = ''
$TestsOnly = ''
$TestValue = [string]$env:EMERGENCY_STOP_TEST_FOLDER
if ($TestValue) {
    $honoured = $false
    try {
        $m = Get-Content -LiteralPath (Join-Path $TestValue 'emergency-stop-tests-only.json') -Raw -ErrorAction Stop | ConvertFrom-Json
        if ($null -ne $m.pid -and $null -ne $m.created -and (Get-Created ([int]$m.pid)) -eq [int64]$m.created) { $honoured = $true }
    } catch { }
    if ($honoured) {
        $TestFolder = $TestValue
        $TestOwner = [int]$m.pid
        $TestCreated = [int64]$m.created
        $TestsOnly = " (TESTS ONLY: only lives inside $TestFolder were looked at, and never the model's real machine)"
    } else {
        $TestNote = "WARNING: EMERGENCY_STOP_TEST_FOLDER is set ($TestValue), but no run of the tests that is still going has marked that folder (emergency-stop-tests-only.json), so it is IGNORED: every life on this computer is looked at, and the model's real machine"
    }
}

# Check spelling before any path expansion or probe. A marked run uses only ordinary
# local paths. Check each existing component before descending through it, including
# the marker's ancestors. A missing tail is allowed only for optional or new files.
function Test-PrivatePath([string]$Path, [switch]$Directory, [switch]$Optional) {
    $ErrorActionPreference = 'Stop'
    try {
        if ($TestFolder -cnotmatch '^[A-Za-z]:\\.') { return $false }
        if (-not $Path.StartsWith($TestFolder + '\', [StringComparison]::Ordinal)) { return $false }
        if ($Path -cnotmatch '^[A-Za-z]:\\[A-Za-z0-9_()&+ .-]+(?:\\[A-Za-z0-9_()&+ .-]+)*\z' -or
                $Path -match '[. ](\\|\z)|\\(?:CON|AUX|PRN|NUL|COM[0-9]|LPT[0-9]) *(?:[.\\]|\z)') { return $false }
        $current = $Path.Substring(0, 3)
        $drive = Get-PSDrive -Name $Path.Substring(0, 1) -PSProvider FileSystem -ErrorAction Stop
        if ($drive.Root -ine $current -or [IO.DriveInfo]::new($current).DriveType -ne 'Fixed') { return $false }
        foreach ($part in $Path.Substring(3).Split('\')) {
            $current = [IO.Path]::Combine($current, $part)
            try { $attributes = [IO.File]::GetAttributes($current) }
            catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] {
                return $Optional -and $current.Length -gt $TestFolder.Length
            }
            if ($attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
            $isDirectory = [bool]($attributes -band [IO.FileAttributes]::Directory)
            if ($isDirectory -ne ($Directory -or $current.Length -lt $Path.Length)) { return $false }
            if (-not $isDirectory) {
                $file = Get-Item -LiteralPath $current -Force -ErrorAction Stop
                if (-not $file.PSObject.Properties['LinkType'] -or $file.LinkType) { return $false }
            }
        }
        return $true
    } catch { return $false }
}

function Assert-PrivateFile([string]$Path) {
    if ($TestFolder -and ($Path -ieq "$TestFolder\emergency-stop-tests-only.json" -or
            -not (Test-PrivatePath $Path -Optional))) {
        Write-Host 'TESTS ONLY: NOT KNOWN: a file in the test folder could not be verified'
        exit 1
    }
}

function Test-PrivateLife([string]$Folder) {
    # An empty test directory can still identify a launch, but a redirected
    # life or control location must never supply that evidence.
    return (Test-PrivatePath $Folder -Directory) -and
        (Test-PrivatePath "$Folder\life.toml" -Optional) -and
        (Test-PrivatePath "$Folder\data\life.db" -Optional) -and
        (Test-PrivatePath "$Folder\data\control" -Directory -Optional)
}

if ($TestFolder) {
    # The marker can go stale across a detached launch. Do not hand off this scope.
    if ($Alone -or -not (Test-PrivatePath "$TestFolder\emergency-stop-tests-only.json")) {
        Write-Host 'TESTS ONLY: NOT KNOWN: the test scope could not be retained'
        exit 1
    }
    if ($OutFile) { Assert-PrivateFile $OutFile }
    if ($DoneFile) { Assert-PrivateFile $DoneFile; Assert-PrivateFile "$DoneFile.pending" }
}
if ($Alone) {
    # Started from Emergency stop.cmd's window: start again apart from it, and leave at once.
    $out = [string]$env:EMERGENCY_STOP_FALLBACK_OUTPUT
    $done = [string]$env:EMERGENCY_STOP_FALLBACK_DONE
    $again = @('-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"")
    if ($Life) { $again += @('-Life', "`"$Life`"") }
    if ($out) { $again += @('-OutFile', "`"$out`"") }
    if ($done) { $again += @('-DoneFile', "`"$done`"") }
    try {
        Start-Process -FilePath (Join-Path $PSHOME 'powershell.exe') -ArgumentList $again -WindowStyle Hidden -ErrorAction Stop
        exit 0
    } catch {
        Write-Host "(The fallback could not be started apart from this window, so it runs here: leave this window open until it has finished. $($_.Exception.Message))"
        $OutFile = ''; $DoneFile = $done
    }
}

function Get-LifeArg([string]$Line) {
    # The life's folder a harness's command line names (--life <folder>, --life=<folder>, quoted
    # or not), by its full path; or $null (a relative folder: its life cannot be told).
    if ($TestFolder) {
        # Only a single, complete argument. Relative names and surrounding text
        # cannot establish which directory the child actually opened.
        if ($Line -cmatch '^[ \t]*(?:"--life=([^"]+)"|--life(?:[ \t]+|=)(?:"([^"]+)"|([^" \t]+)))[ \t]*\z') {
            $path = if ($Matches[1]) { $Matches[1] } elseif ($Matches[2]) { $Matches[2] } else { $Matches[3] }
            if (Test-PrivateLife $path) { return $path }
        }
        return $null
    }
    $text = $null
    foreach ($pattern in @('(^|\s)--life\s+"([^"]+)"', '(^|\s)--life\s+([^\s"]+)', '(^|\s)"--life=([^"]+)"',
                          '(^|\s)--life="([^"]+)"', '(^|\s)--life=([^\s"]+)')) {
        if ($Line -match $pattern) { $text = $Matches[2]; break }
    }
    if ($text) {
        $text = $text.Trim().TrimEnd('\', '/')
        try { if ($text -and [IO.Path]::IsPathRooted($text) -and $text -notmatch '^[\\/][^\\/]') { return [IO.Path]::GetFullPath($text) } } catch { }
    }
    return $null
}

function Test-PrivateChild($ParentId, $Created) {
    return $ParentId -eq $TestOwner -and $Created -gt $TestCreated -and (Get-Created $TestOwner) -eq $TestCreated
}

function Test-HoldsLife([string]$Folder) {
    if ($TestFolder) {
        return (Test-PrivatePath "$Folder\life.toml") -or (Test-PrivatePath "$Folder\data\life.db")
    }
    try { return (Test-Path -LiteralPath (Join-Path $Folder 'life.toml') -PathType Leaf) -or
                  (Test-Path -LiteralPath (Join-Path $Folder 'data\life.db') -PathType Leaf) } catch { return $false }
}

# The original spellings are only candidates. Read the interpreter's options first.
# Join adjacent quoted and plain token fragments. Ambiguous embedded quotes do
# not establish a role. Match only through the selected module, as _harness_launch.
function Get-HarnessLaunch([string]$Line) {
    if ($Line -cnotmatch '(^|\s)"?-[bBdEiIOPqsSuvR]*m"?\s*"?harness\.(run|supervise)"?(\s|$)') { return }
    if ($Line -cnotmatch '^(?:"[^"]+"|[^" \t]+)[ \t]+') { return @{ Unknown = $true } }
    $offset = $Matches[0].Length
    $token = [regex]'\G[ \t]*((?:"[^"]*"|[^" \t])+)(?=[ \t]|\z)'
    $value = $false
    $module = $false
    while ($offset -lt $Line.Length) {
        $part = $token.Match($Line, $offset)
        if (-not $part.Success) { return @{ Unknown = $true } }
        $offset += $part.Length
        $raw = $part.Groups[1].Value
        if ($raw -match '\\"|^[^"]*"[^"]*""') {
            if (-not $value -and -not $module -and $raw -cmatch '^"?-[bBdEiIOPqsSuvRx]*c') { return }
            return @{ Unknown = $true }
        }
        $word = $raw.Replace('"', '')
        if ($value) { $value = $false; continue }
        if (-not $module) {
            if ($word -cmatch '^-[bBdEiIOPqsSuvRx]+\z') { continue }
            if ($word -ceq '--check-hash-based-pycs') { $value = $true; continue }
            if ($word -cmatch '^-[bBdEiIOPqsSuvRx]*[WX](.*)\z') {
                $value = -not $Matches[1]
                continue
            }
            if ($word -cnotmatch '^-[bBdEiIOPqsSuvR]*m(.*)\z') { return }
            $word = $Matches[1]
            if (-not $word) { $module = $true; continue }
        }
        if ($word -cin 'harness.run', 'harness.supervise') {
            return @{ Run = $word -ceq 'harness.run'; Arguments = $Line.Substring($offset) }
        }
        return
    }
}
# Every life whose harness runs on this PC, found by its command line (when Windows' list can
# be had; else only the life named). The life named comes first.
$Lives = New-Object System.Collections.Generic.List[string]
$scopeProblems = @()
if ($TestFolder -and ($suppliedLife -or $PSBoundParameters.ContainsKey('Life')) -and
        -not (Test-PrivateLife $suppliedLife)) {
    Write-Host 'TESTS ONLY: NOT KNOWN: the named life folder could not be verified'
    exit 1
}
if ($Life) {
    try {
        $namedLife = if ($TestFolder) { $suppliedLife } else { [IO.Path]::GetFullPath($Life) }
        if (-not (Test-HoldsLife $namedLife)) { throw 'no confirmed life' }
        $Lives.Add($namedLife)
    } catch {
        $scopeProblems += 'NOT KNOWN: the named life folder could not be verified'
    }
}
$FoundLives = New-Object System.Collections.Generic.List[string]
try {
    if ($RecordsOnly) { throw 'records only' }
    $births = Get-Births @('python.exe', 'pythonw.exe')
    foreach ($p in @(Get-CimInstance Win32_Process -Filter "Name='python.exe' or Name='pythonw.exe'" -OperationTimeoutSec 20 -ErrorAction Stop)) {
        $line = [string]$p.CommandLine
        $launch = Get-HarnessLaunch $line
        if (-not $launch -or $launch.Unknown) { continue }
        $number = [int]$p.ProcessId
        $birth = Confirm-Birth $births[$number] (Get-Created $number) $p.ExecutablePath
        if (-not $birth) { continue }
        if (-not (Test-FoundImage 'harness' $p.ExecutablePath '')) { continue }
        if ($TestFolder -and -not (Test-PrivateChild $p.ParentProcessId $birth)) { continue }
        $folder = Get-LifeArg $launch.Arguments
        if (-not $folder -or -not (Test-HoldsLife $folder)) { continue }
        if (-not ($Lives | Where-Object { $_ -ieq $folder })) { $Lives.Add($folder); $FoundLives.Add($folder) }
    }
    $LivesListed = $true
} catch { $LivesListed = $false }
if (-not $Life -and $Lives.Count -gt 0) { $Life = $Lives[0] }
# A missing or unreadable named life must not be confused with the no-name route.
$settingsLines = @()
if ($Life -and -not $scopeProblems) {
    try {
        $utf8 = [Text.UTF8Encoding]::new($false, $true)
        Assert-PrivateFile "$Life\life.toml"
        $settingsLines = [IO.File]::ReadAllLines((Join-Path $Life 'life.toml'), $utf8)
    } catch {
        $scopeProblems += 'NOT KNOWN: the life settings could not be read'
    }
}
$defaultMachine = [string]$Place['machine']
$defaultPort = [string]$Place['ssh port']
# This copy's second machine: empty while there is none.
$secondMachine = ''; $secondPort = ''; $secondProblem = ''
if ($defaultMachine -and $Place['folder'] -and (Test-Path -LiteralPath "$($Place['folder'])\place-2.txt")) {
    try {
        $second = Read-Place (Split-Path $PSScriptRoot -Parent) -Second
        $secondMachine = [string]$second['machine']; $secondPort = [string]$second['ssh port']
    } catch { $secondProblem = "NOT KNOWN: the second machine: $($_.Exception.Message)" }
}
function Get-ActiveMachineRoot([string[]]$Lines) {
    # Recognize only the documented setting shapes. Remove complete string lists
    # (server_args, search_sites) before testing individual lines.
    # Unsupported syntax must never imply that an address was omitted.
    $argumentList = @'
(?mx)
^[ \t]*(?:server_args|search_sites)[ \t]*=[ \t]*\[
(?:[ \t\n]|\#[^\n]*\n)*
(?:
    (?:"(?:[^"\\\n]|\\.)*"|'[^'\n]*')
    (?:[ \t\n]|\#[^\n]*\n)*
    (?: , (?:[ \t\n]|\#[^\n]*\n)* | (?=\]) )
)*
\][ \t]*(?:\#[^\n]*)?$
'@
    $scalar = @'
(?x)
^[ \t]*(?!(?:world|vm_qmp_address|server_args)\b)
(?:(?:from_next_context|tool_policy)[ \t]*\.[ \t]*)?[A-Za-z_][A-Za-z_0-9]*[ \t]*=[ \t]*
(?:"(?:[^"\\]|\\.)*"|'[^']*'|true|false|[+-]?[0-9][0-9_]*(?:\.[0-9_]+)?(?:[Ee][+-]?[0-9_]+)?)
[ \t]*(?:\#.*)?$
'@
    $deferred = '^\s*\[\s*from_next_context\s*\]\s*(#.*)?$'
    $plain = [regex]::Replace(($Lines -join "`n"), $argumentList, '')
    $world = $false
    $none = $false
    $read = $false
    $address = ''
    foreach ($line in ($plain -split "`n")) {
        if ($line -match '^\s*(#|$)') { continue }
        if ($line -cmatch $deferred) { break }
        if ($line -cmatch '^\s*world\s*=\s*(?:"vm"|''vm'')\s*(#.*)?$') {
            if ($world -or $none) { return }
            $world = $true
        } elseif ($line -cmatch '^\s*world\s*=\s*(?:"none"|''none'')\s*(#.*)?$') {
            if ($world -or $none) { return }
            $none = $true
        } elseif ($line -cmatch '^\s*vm_qmp_address\s*=\s*"((?:[^"\\]|\\\\)+)"\s*(#.*)?$') {
            if ($address) { return }
            $address = $Matches[1].Replace('\\', '\')
        } elseif ($line -cmatch "^\s*vm_qmp_address\s*=\s*'([^']+)'\s*(#.*)?$") {
            if ($address) { return }
            $address = $Matches[1]
        } elseif ($line -cnotmatch $scalar) { return }
        $read = $true
    }
    # Every line was recognized and none names a machine: the setting's own default is "none".
    if ($read -and -not $world -and ($none -or -not $address)) { return 'none' }
    if (-not $world) { return }
    if (-not $address) { return $defaultMachine }
    if ($address -notmatch '^[a-z]:[\\/].+[\\/]run[\\/]qmp\.sock$') { return }
    return [IO.Path]::GetDirectoryName([IO.Path]::GetDirectoryName($address))
}

$script:UnclearMachines = @()
function Get-SupervisedMachines([string[]]$Known) {
    # Every machine this copy's vm\supervise.py keeps on (Root, Port) but those in $Known, by that
    # process's own command line. What could not be told goes into $script:UnclearMachines.
    $script:UnclearMachines = @()
    $script = [regex]::Escape((Join-Path (Split-Path $PSScriptRoot -Parent) 'vm\supervise.py'))
    $own = '\A(?:"(?<python>[^"]+)"|(?<python>[^" ]+)) -I "?' + $script + '"? (?:"(?<root>[^"]+)"|(?<root>[^" ]+))(?: |\z)'
    $rest = 'hostfwd=tcp:127\.0\.0\.1:(?<port>[1-9][0-9]{0,4})-:22(?![0-9])'
    $found = @{}
    try {
        foreach ($p in @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -OperationTimeoutSec 20 -ErrorAction Stop)) {
            $line = [string]$p.CommandLine
            if ($line -notmatch $own) { continue }
            $root = $Matches['root']; $ran = $Matches['python']; $python = "$root\egress-python\python.exe"
            if (@($Known | Where-Object { Test-SamePath $_ $root })) { continue }
            $ports = [regex]::Matches($line, $rest)
            if ($ports.Count -eq 1 -and $ran -ieq $python -and $p.ExecutablePath -ieq $python) { $found[$root] = $ports[0].Groups['port'].Value }
            else { $script:UnclearMachines += "which machine process $($p.ProcessId) keeps on could not be told" }
        }
    } catch { $script:UnclearMachines += 'the processes could not be listed' }
    foreach ($root in $found.Keys) { @{ Root = $root; Port = $found[$root] } }
}

if ($TestFolder) {
    # Neither a command-line option nor a life setting proves machine ownership.
    $VmRoot = ''
    $scopeProblems += 'NOT KNOWN: no private machine was verified for this test'
} elseif (-not $VmRoot) {
    if (-not $Life -or $scopeProblems) {
        # Unreadable settings retain the independent default stop and an unknown verdict.
        $VmRoot = $defaultMachine
    } else {
        try { $VmRoot = Get-ActiveMachineRoot $settingsLines } catch { $VmRoot = '' }
        if (-not $VmRoot) { $scopeProblems += 'NOT KNOWN: machine selection could not be verified' }
        elseif ($VmRoot -ceq 'none') { $VmRoot = '' }
    }
}
if ($PlaceProblem) {
    $scopeProblems += $PlaceProblem
    if (-not $TestFolder) {
        $on = @(Get-SupervisedMachines @() | Where-Object { -not $VmRoot -or $_.Root -ieq $VmRoot })
        if ($on.Count -eq 1) { $VmRoot = $on[0].Root; $defaultMachine = $VmRoot; $defaultPort = $on[0].Port }
    }
} elseif ($VmRoot -and -not $MachineGiven -and $VmRoot -ine $defaultMachine -and (-not $secondMachine -or $VmRoot -ine $secondMachine)) {
    $scopeProblems += "NOT KNOWN: the life's settings name another machine than the place file"
}
if ($secondProblem) { $scopeProblems += $secondProblem }
if ($Life -and $VmRoot -and -not (Test-Path -LiteralPath $VmRoot -PathType Container -ErrorAction SilentlyContinue)) {
    $scopeProblems += 'NOT KNOWN: the machine folder could not be verified'
}
if ($VmRoot -and -not $VmPython) { $VmPython = Join-Path $VmRoot 'egress-python\python.exe' }
if (-not $QmpScript) { $QmpScript = Join-Path (Split-Path $PSScriptRoot -Parent) 'vm\qmp.py' }
$RunDir = if ($VmRoot) { Join-Path $VmRoot 'run' }
$When = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
$Said = New-Object System.Collections.Generic.List[string]

function Say([string]$Text) {
    # (never a function's return value)
    $Said.Add($Text); Write-Host $Text
    if ($OutFile) {
        Assert-PrivateFile $OutFile
        try { Add-Content -LiteralPath $OutFile -Value $Text -Encoding utf8 } catch { }
    }
}

function Test-SamePath([string]$A, [string]$B) {
    if (-not $A -or -not $B) { return $false }
    try { return [IO.Path]::GetFullPath($A).TrimEnd('\') -ieq [IO.Path]::GetFullPath($B).TrimEnd('\') }
    catch { return $false }
}

function Test-Exited([int]$Id) {
    # $true when the process has ended: not there, or its exit code is set though Windows
    # still lists it (a process being torn down, as a model server freeing the graphics card
    # is for some seconds: nothing of it runs any more; the Python stop counts it gone the
    # same way). $false while it runs; $null when that cannot be asked (said as not known).
    $p = $null
    try { $p = [Diagnostics.Process]::GetProcessById($Id) }
    catch [ArgumentException] { return $true }
    catch { return $null }
    try { return [bool]$p.HasExited } catch { return $null } finally { $p.Dispose() }
}

function Get-TunnelPorts([string]$Placed, [string[]]$Settings) {
    # The ports the machine's way out may use: always 2222, as before, and the one named by the
    # place file ($Placed, only when it is about this machine) or by the life (vm_port, which
    # must then be the same). A port only adds to what can be recognised: every other part of
    # the launch must still match exactly.
    $values = @($Placed | Where-Object { $_ })
    $unclear = $false
    $own = @()
    foreach ($line in $Settings) {
        if ($line -match '^\s*\[') { break }
        if ($line -cmatch '^\s*vm_port\s*=([^#]*)') { $own += $Matches[1].Trim() }
    }
    if ($own.Count -gt 1) { $unclear = $true } else { $values += $own }
    $ports = @('2222')
    foreach ($value in $values) {
        if ($value -cnotmatch '^[1-9][0-9]{0,4}\z' -or [int]$value -gt 65535) { $unclear = $true }
        elseif ($ports -cnotcontains $value) { $ports += $value }
    }
    return @{ Ports = $ports; Unclear = $unclear -or -not $values
              Differ = @($values | Select-Object -Unique).Count -gt 1 }
}

$TunnelPorts = @('2222')
$PortNote = ''
if ($VmRoot) {
    # Nothing here may keep the stop from going on as it did with 2222 alone.
    $portUnclear = $true
    try {
        $read = Get-TunnelPorts $(if (Test-SamePath $VmRoot $defaultMachine) { $defaultPort } elseif ($secondMachine -and (Test-SamePath $VmRoot $secondMachine)) { $secondPort }) $settingsLines
        if ($read.Ports) { $TunnelPorts = @($read.Ports); $portUnclear = $read.Unclear }
        if ($read.Differ) { $scopeProblems += "NOT KNOWN: the life's settings name another ssh port than the place file" }
    } catch { }
    if ($portUnclear) {
        $PortNote = "(the ssh port of the model's machine could not be read clearly, so its way out is looked for on port $($TunnelPorts -join ' and '))"
    }
}

function Read-Record([string]$Path) {
    Assert-PrivateFile $Path
    try {
        $r = Get-Content $Path -Raw -ErrorAction Stop | ConvertFrom-Json
        if ($null -ne $r.pid -and $null -ne $r.created) { return @{ Pid = [int]$r.pid; Created = [int64]$r.created; Program = [string]$r.program } }
    } catch { }
    return $null
}

function Get-NetworkRole([string]$Line, [string]$Image, [string]$Logs, [string]$Keys, [string]$ProxyScript, [string]$Name) {
    $python = $Image -and $Image -ieq $VmPython
    $sshImage = $Image -and $Image -ieq $Ssh
    if (-not $python -and -not $sshImage -and $Image) { return }
    if (-not $Line.Trim()) {
        if ($Image -or $Name -ieq ($Ssh -split '[\\/]')[-1]) { return 'unverified process' }
        return
    }
    # Alternate directory spellings cannot rule out this machine. Only
    # the exact launch below can authorize an action.
    $visible = $Line.Replace('"', '')
    if (($python -or -not $Image) -and $visible.ToLowerInvariant().Contains('egress_proxy.py')) {
        $originalForm = $visible.Contains('egress_proxy.py') -and
            $visible.ToLowerInvariant().Contains($Logs.ToLowerInvariant()) -and
            $Line -match '(^|[\s"\\/])egress_proxy\.py"?(\s|$)' -and
            $Line -match ('(^|\s)"?--log-dir(?:\s+|=)"?' + [regex]::Escape($Logs) + '\\?"?(\s|$)')
        $Kind = 'proxy'
    } elseif (($sshImage -or -not $Image) -and $visible.Contains('127.0.0.1:3128:127.0.0.1:')) {
        $Kind = 'tunnel'
    } else { return }
    # A missing executable token must never hide the first option from the selector.
    if (-not $Image -or $Line -notmatch ('^(?:"' + [regex]::Escape($Image) + '"|' +
            [regex]::Escape($Image) + ')[ \t]+')) { return 'unverified process' }
    # Decode the argument forms produced by the two launchers. The SSH known-hosts
    # option contains literal quotes even when the whole argument is also quoted.
    if ($Kind -eq 'tunnel') {
        $hosts = $Keys + 'known_hosts'
        $quotedHosts = $Line.Contains(('UserKnownHostsFile=\"' + $hosts + '\"'))
        $Line = $Line.Replace(('UserKnownHostsFile=\"' + $hosts + '\"'), ('UserKnownHostsFile=' + $hosts))
    }
    $token = [regex]'\G[ \t]*("[^"\r\n]*"|[^" \t\r\n]+)(?=[ \t]|\z)'
    [System.Collections.Generic.List[string]]$words = @()
    $offset = 0
    while ($offset -lt $Line.Length) {
        $part = $token.Match($Line, $offset)
        if (-not $part.Success) { return 'unverified process' }
        $offset += $part.Length
        $raw = $part.Groups[1].Value
        if ($raw.EndsWith('\"')) { return 'unverified process' }
        $words.Add($raw.Trim('"'))
    }
    if ($words[0] -ine $Image) { return 'unverified process' }
    $i = 1
    if ($Kind -eq 'proxy') {
        while ($words[$i] -cmatch '^-[bBdEiIOPqsSuvRx]+\z') { $i++ }
        if ($words[$i] -cmatch '^(-[bBdEiIOPqsSuvRx]*[WX]|--check-hash-based-pycs)') { return 'unverified process' }
        if ($words[$i] -ceq '--') { $i++ }
        $scriptPath = $words[$i]
        if ($scriptPath -match '^-' -or ($scriptPath -split '[\\/]')[-1].TrimEnd([char[]]'. ') -ine 'egress_proxy.py') { return }
        $dir = $null
        $machine = $null
        for ($i++; $i -lt $words.Count; $i++) {
            $arg = $words[$i]
            if ($arg -cin '--', '-h' -or ($arg -clike '--*' -and '--help'.StartsWith($arg)) -or
                    ($arg -clike '--se*' -and '--selftest'.StartsWith($arg))) { return }
            if ($arg -clike '--q*') {
                if ($null -ne $machine -or $arg -cne '--qemu-pid') { return 'unverified process' }
                $machine = $words[$i + 1]
            }
            if ($words[$i] -clike '--log*') {
                if ($null -ne $dir -or $words[$i] -cne '--log-dir') { return 'unverified process' }
                $dir = $words[$i + 1]
            }
        }
        if (-not $dir) { return 'unverified process' }
        # Rule out only clear differences, without resolving relative paths,
        # dot segments or aliases in the caller's environment.
        $path = $dir.Replace('/', '\').TrimEnd('\')
        if ($path -and $path -notmatch '^-|[~?%$]|[. ](\\|$)|\\\\') {
            if ($path -match '^[a-z]:\\' -and $path -ine $Logs) { return }
            if ($path -notmatch '[\\:]' -and $path -ine ($Logs -split '\\')[-1]) { return }
        }
        # Compare the complete launch from vm/supervise.py. Unsupported syntax
        # stays visible and cannot supply authority for a process action.
        $unknown = 'unverified process'
        if (-not $originalForm -or -not $Image -or $words.Count -ne 36) { return $unknown }
        $zone = $words[4]
        $machineId = $words[10]
        $account = $words[15]
        $port = $words[21]
        if ($zone -cnotmatch '^[A-Za-z0-9_+][A-Za-z0-9_+./-]*\z' -or
                $machineId -cnotmatch '^[1-9][0-9]{0,9}\z' -or
                $account -cnotmatch '^[A-Za-z0-9_][A-Za-z0-9_-]*\z' -or
                $TunnelPorts -cnotcontains $port) { return $unknown }
        $key = if ($account -ceq 'user') { 'harness_ed25519' } else { 'harness-account_ed25519' }
        $root = $VmRoot.TrimEnd('\')
        $expected = @('-I', $ProxyScript, '--shown-timezone', $zone,
            '--zone-file', ($root + '\run\shown-timezone.txt'), '--log-dir', $Logs,
            '--qemu-pid', $machineId, '--cafile', ($root + '\egress-python\cacert.pem'),
            '--tunnel', '--ssh-user', $account, '--ssh-key', ($Keys + $key),
            '--known-hosts', ($Keys + 'known_hosts'), '--ssh-port', $port)
        $caps = @('--connections-per-minute', '--connections-per-hour', '--addresses-per-hour',
            '--mail-connections-per-hour', '--mail-connections-per-day', '--gb-out-per-day',
            '--lookups-per-minute')
        foreach ($flag in $caps) {
            $amount = $words[$expected.Count + 2]
            if ($flag -eq '--gb-out-per-day') {
                if ($amount -cnotmatch '^[0-9]+(?:\.[0-9]+)?(?:e[+-]?[0-9]+)?\z') { return $unknown }
                try { if ([double]$amount -le 0) { return $unknown } } catch { return $unknown }
            } elseif ($amount -cnotmatch '^[1-9][0-9]*\z') { return $unknown }
            $expected += @($flag, $amount)
        }
    } else {
        # Options can follow a destination. Require a separate command
        # operand before dismissing subsequent words as remote command data.
        if ($words.Count -ge 3 -and $words[1] -match '^[^-]' -and $words[2] -match '^[^-]') { return }
        $unknown = 'unverified process'
        if ($words[$words.Count - 1] -cnotmatch '^([A-Za-z0-9_][A-Za-z0-9_-]*)@127\.0\.0\.1\z') {
            return $unknown
        }
        $account = $Matches[1]
        $forward = $words[$words.Count - 3]
        if ($forward -cnotmatch '^127\.0\.0\.1:3128:127\.0\.0\.1:([0-9]{1,5})\z') { return $unknown }
        if ([int]$Matches[1] -le 0 -or [int]$Matches[1] -gt 65535) { return $unknown }
        # Only this complete short form establishes a sole key or local forward.
        # Bundled or additional options may supply another identity.
        if ($words.Count -eq 8 -and $words[1] -ceq '-i' -and $words[3] -ceq '-N' -and
                $words[4] -cin '-R','-L' -and $words[6] -ceq '--') {
            if ($words[4] -ceq '-L') { return }
            $path = $words[2].Replace('/', '\').TrimEnd('\')
            if ($path -and $path -notmatch '^-|[~?%$]|[. ](\\|$)|\\\\') {
                if ($path -match '^[a-z]:\\' -and $path -ine ($Keys + 'harness_ed25519') -and
                        $path -ine ($Keys + 'harness-account_ed25519')) { return }
                if ($path -notmatch '[\\:]' -and $path -notin 'harness_ed25519','harness-account_ed25519') { return }
            }
        }
        if (-not $Image -or -not $quotedHosts) { return $unknown }
        $key = if ($account -ceq 'user') { 'harness_ed25519' } else { 'harness-account_ed25519' }
        $options = @('BatchMode=yes', 'IdentitiesOnly=yes', 'IdentityAgent=none',
            'PreferredAuthentications=publickey', 'PasswordAuthentication=no',
            'KbdInteractiveAuthentication=no', 'ForwardAgent=no', 'ForwardX11=no',
            'RequestTTY=no', 'ConnectTimeout=10', 'LogLevel=ERROR', 'StrictHostKeyChecking=yes',
            ('UserKnownHostsFile=' + $hosts), 'GlobalKnownHostsFile=none', 'ExitOnForwardFailure=yes',
            'ServerAliveInterval=15', 'ServerAliveCountMax=3')
        $port = $words[6]
        if ($TunnelPorts -cnotcontains $port) { return $unknown }
        $expected = @('-F', 'none', '-i', ($Keys + $key), '-p', $port)
        foreach ($option in $options) { $expected += @('-o', $option) }
        $expected += @('-N', '-R', $forward, '--', ($account + '@127.0.0.1'))
    }
    if ($words.Count -ne $expected.Count + 1) { return $unknown }
    for ($j = 0; $j -lt $expected.Count; $j++) {
        if ($words[$j + 1] -cne $expected[$j]) { return $unknown }
    }
    return $Kind
}

function Test-OthersTunnel([string]$Line, [string]$Image) {
    # Whether this is shown to be the tunnel of this copy's other machine, by the same whole
    # command line that shows one to be this machine's.
    if (-not $secondMachine) { return $false }
    foreach ($m in @(@{ Root = $defaultMachine; Port = $defaultPort }, @{ Root = $secondMachine; Port = $secondPort })) {
        if (Test-SamePath $m.Root $VmRoot) { continue }
        $TunnelPorts = @($m.Port)
        if ((Get-NetworkRole $Line $Image "$($m.Root)\logs\egress" "$($m.Root)\keys\" '' '') -eq 'tunnel') { return $true }
    }
    return $false
}

$script:ListingFailed = $false
# Keep uncertainty across listings, separately from rows authorized for action.
$script:TestProcessUnknown = $false

function Find-Processes {
    # Every process of the model's machine or of this life, as what (Role), with its creation time
    # read as it is found ($null when it cannot be read: such a one is never ended, and is
    # said as not known). Never throws: when Windows' full list cannot be had within its
    # time limit, the processes the records name are still found, by their id and start
    # time ($script:ListingFailed says so).
    $script:ListingFailed = $false
    $records = @{}
    $pairs = @()
    if ($VmRoot) { $pairs += ,@('proxy', (Join-Path $RunDir 'proxy.pid')) }
    foreach ($l in $Lives) {
        $pairs += ,@('harness', (Join-Path $l 'data\harness-process.json'))
        $pairs += ,@('server', (Join-Path $l 'data\model-server.json'))
    }
    foreach ($pair in $pairs) {
        $r = Read-Record $pair[1]
        if ($r) { $records[$r.Pid] = @{ Role = $pair[0]; Created = $r.Created; Program = $r.Program } }
    }
    $script:OwnEngines = @($records.Values | Where-Object { $_.Role -eq 'server' -and $_.Program } | ForEach-Object { $_.Program })
    $logDir = if ($VmRoot) { Join-Path $VmRoot 'logs\egress' }
    $proxyScript = Join-Path (Split-Path $PSScriptRoot -Parent) 'vm\egress_proxy.py'
    $keys = if ($VmRoot) { $VmRoot.TrimEnd('\') + '\keys\' }        # (the tunnel's key: user's or the harness's own account's)
    $rows = $null
    if ($RecordsOnly) { $script:ListingFailed = $true }
    else {
        try {
            $births = Get-Births (@('python.exe', 'pythonw.exe', 'qemu-system-x86_64.exe', $ServerName, $VmPython, $Ssh) + @($script:OwnEngines | ForEach-Object { ($_ -split '[\\/]')[-1] }))
            $rows = @(Get-CimInstance Win32_Process -OperationTimeoutSec 20 -ErrorAction Stop)
        }
        catch { $script:ListingFailed = $true }
    }
    if ($null -eq $rows) {
        # A record has no independent evidence of test parentage.
        if ($TestFolder) {
            $script:TestProcessUnknown = $true
            return
        }
        foreach ($id in @($records.Keys)) {
            if ((Test-Exited $id) -eq $true) { continue }
            $created = Get-Created $id
            $role = @{ proxy = 'proxy'; harness = 'harness'; server = 'model server' }[$records[$id].Role]
            $image = try { (Get-Process -Id $id -ErrorAction Stop).Path } catch { $null }
            $birth = Confirm-Birth $records[$id].Created $created $image
            if (-not $birth -or -not (Test-FoundImage $role $image '')) { $role = 'unverified process' }
            [pscustomobject]@{ ProcessId = [int]$id; Name = $image; Role = $role; Created = $birth; Image = $image }
        }
        return
    }
    foreach ($p in $rows) {
        $id = [int]$p.ProcessId
        if ($id -eq $PID) { continue }
        $line = [string]$p.CommandLine
        $exe = [string]$p.ExecutablePath
        $role = $null
        $created = Confirm-Birth $births[$id] (Get-Created $id) $exe
        $eligible = -not $TestFolder -or (Test-PrivateChild $p.ParentProcessId $created)
        $rec = $records[$id]
        if ($eligible -and $rec -and ($null -eq $created -or $rec.Created -eq $created)) {
            # (A start time not readable: the role is kept with $null, said as not known.)
            if ($rec.Role -eq 'proxy' -and (Test-SamePath $exe $VmPython)) { $role = 'proxy' }
            elseif (-not $TestFolder -and $rec.Role -eq 'harness' -and ([string]$p.Name -match '^pythonw?\.exe$')) { $role = 'harness' }
            elseif (-not $TestFolder -and $rec.Role -eq 'server' -and (Test-SamePath $exe $rec.Program)) { $role = 'model server' }
            elseif ($rec.Role -eq 'server' -and ([string]$p.Name -ieq $ServerName -or ($EitherEngine -and [string]$p.Name -in 'python.exe', 'llama-server.exe')) -and
                    (-not $TestFolder -or ((Test-PrivatePath $exe) -and [string]$p.Name -notmatch '^pythonw?\.exe$'))) {
                $role = 'model server'
            }
        }
        $networkRole = if ($eligible -and $VmRoot -and -not $role) { Get-NetworkRole $line $exe $logDir $keys $proxyScript $p.Name }
        if ($networkRole -in 'proxy', 'tunnel') { $role = $networkRole }
        elseif ($networkRole -and $exe -and (Test-OthersTunnel $line $exe)) { $networkRole = $null }
        $launch = if (-not $role -and ([string]$p.Name -match '^pythonw?\.exe$')) { Get-HarnessLaunch $line }
        if ($launch.Unknown) {
            if (-not $TestFolder) { $role = 'ambiguous python' }
        } elseif ($eligible -and $launch) {
            # A harness of one of the lives (stopped here), or of none of them: of another life
            # or one that cannot be told (never ended: reported, and the result is not "stopped").
            $named = Get-LifeArg $launch.Arguments
            $ours = $named -and ($Lives | Where-Object { $_ -ieq $named })
            $run = $launch.Run
            if ($ours -and $run) { $role = 'harness' }
            elseif ($ours) { $role = 'supervisor' }
            elseif (-not $TestFolder -or $named) { $role = if ($run) { 'other harness' } else { 'other supervisor' } }
        }
        if ($TestFolder -and -not $role -and ($rec -or $launch -or
                (-not $line -and [string]$p.Name -match '^pythonw?\.exe$'))) {
            # A supervisor's child can have extra start arguments or an unknown
            # birth. Retain the uncertainty without resolving any excluded path.
            $script:TestProcessUnknown = $true
        }
        if (-not $eligible) { continue }
        if (-not $role -and -not $TestFolder -and ([string]$p.Name -match '^pythonw?\.exe$') -and $null -eq $p.CommandLine) {
            # Its command line could not be read (it runs with rights this stop has not): it may
            # be a harness, or anything else. Never ended; said as not known.
            $role = 'unread python'
        }
        if ($VmRoot -and -not $role -and $exe) {
            try {
                $full = [IO.Path]::GetFullPath($exe); $dir = Split-Path $full -Parent
                if ((Split-Path $full -Leaf) -ieq 'qemu-system-x86_64.exe' -and (Split-Path $dir -Leaf) -like 'qemu-*' -and
                        (Test-SamePath (Split-Path $dir -Parent) $VmRoot)) { $role = 'qemu' }
            } catch { }
        }
        if (-not $role -and -not $exe -and [string]$p.Name -ieq 'qemu-system-x86_64.exe') {
            $role = 'unverified process'
        }
        if (-not $role -and $networkRole) { $role = 'unverified process' }
        if ($role -and (Test-Exited $id) -ne $true) {
            # Losing proof for an action does not prove a marked life's child is gone.
            $possibleHarness = $role -eq 'harness' -or $launch.Unknown -or
                ($null -eq $p.CommandLine -and [string]$p.Name -match '^pythonw?\.exe$')
            if ($role -in 'harness', 'other harness', 'supervisor', 'other supervisor', 'model server', 'proxy', 'tunnel', 'qemu' -and
                    (-not $created -or -not (Test-FoundImage $role $exe $exe))) {
                $possibleHarness = $possibleHarness -or $role -eq 'other harness'
                $role = 'unverified process'
            }
            [pscustomobject]@{ ProcessId = $id; Name = [string]$p.Name; Role = $role; Created = $created
                               Image = $exe; PossibleHarness = $possibleHarness
                               CreationDate = $p.CreationDate; ParentProcessId = $p.ParentProcessId }
        }
    }
}

function Stop-Found($Found) {
    # End one process found, only if its creation time is still the one it had when found.
    if ($null -eq $Found.Created -or $Found.Created -le 0) { return 'NOT ENDED, NOT KNOWN: its start time could not be read, so whether it is still the process found is not known' }
    if ($TestFolder -and -not (Test-PrivateChild $Found.ParentProcessId $Found.Created)) {
        return 'NOT ENDED, NOT KNOWN: test ownership could not be verified'
    }
    if ($DryRun) { return 'would be ended (dry run)' }
    try { $p = [Diagnostics.Process]::GetProcessById([int]$Found.ProcessId) }
    catch [ArgumentException] { return 'gone' }
    catch { return 'NOT ENDED, NOT KNOWN: the process could not be opened' }
    try {
        $null = $p.Handle
        if (-not (Test-FoundImage $Found.Role $p.MainModule.FileName $Found.Image)) {
            return 'NOT ENDED, NOT KNOWN: the program file could not be verified'
        }
        if ([int64]$p.StartTime.ToFileTimeUtc() -ne [int64]$Found.Created) { return 'left alone: its id now belongs to another process' }
        if ($p.HasExited) { return 'gone' }
        $p.Kill()
        if ($p.WaitForExit(5000)) { return 'ended' }
        # Its exit code is set (nothing of it runs) though Windows is still tearing it down.
        if ($p.HasExited) { return 'ended (Windows is still clearing it away)' }
        return 'NOT ENDED: asked to end, it still ran 5 seconds later'
    } catch {
        $why = $_.Exception.Message
        try { if ($p.HasExited) { return 'gone' } } catch { }
        return "could not be ended ($why)"
    } finally { $p.Dispose() }
}

function Stop-Roles([string[]]$Roles, [string]$Step) {
    $found = @(Find-Processes | Where-Object { $Roles -contains $_.Role })
    if ($TestFolder -and $script:ListingFailed) {
        Say "$Step`: NOT KNOWN: no process list. Records alone cannot verify test ownership. No process action taken."
        return
    }
    if ($TestFolder -and -not $found) { Say "$Step`: no verified test process selected"; return }
    if ($script:ListingFailed) { Say "$Step`: Windows' list of processes could not be had; only the processes the records name were looked for" }
    if (-not $found) { Say "$Step`: none running$(if ($script:ListingFailed) { ' of those recorded (the rest: NOT KNOWN)' })"; return }
    foreach ($f in $found) { Say "$Step`: $($f.Role) $($f.ProcessId) $($f.Name): $(Stop-Found $f)" }
}

function Write-Mark([string]$Path, [string]$Text, [string]$What, [int]$Tries = 40) {
    # $true when written (tried again for 2 seconds: a reader may hold it for a moment).
    Assert-PrivateFile $Path
    if ($DryRun) { Say "0. marks: $What would be written ($Path)"; return $true }
    $why = ''
    for ($i = 0; $i -lt $Tries; $i++) {
        if ($i -gt 0) { Assert-PrivateFile $Path }
        try {
            New-Item -ItemType Directory -Force (Split-Path $Path -Parent) | Out-Null
            [IO.File]::WriteAllText($Path, $Text)
            return $true
        } catch { $why = $_.Exception.Message; Start-Sleep -Milliseconds 50 }
    }
    Say "0. marks: $What could not be written ($why); the steps go on all the same"
    return $false
}

function Write-CopyCount([int]$Tries = 40) {
    # Beside the place file, the count of every run of this copy (harness\power.py, copy_count_file): a
    # start of a run without a machine that was made before now refuses itself, seen or not.
    $gen = "$($Place['folder'])\stop-generation"; $n = 0
    try { $n = [int64](([string](Get-Content -LiteralPath $gen -Raw -ErrorAction Stop)).Trim().Split('-')[0]) } catch { }
    $ok = Write-Mark $gen ("{0}-{1}" -f ($n + 1), [guid]::NewGuid().ToString('N').Substring(0, 8)) 'the stop count of every run' $Tries
    if ($ok) { Say '1a. every start made before now with this copy refuses itself: counted' }
    return $ok
}

# A pre-existing file cannot certify this stop. Keep the outcome of each write,
# including any retry, and require matching file contents on both later checks.
$markWrites = @{}
function Write-EmergencyMark([string]$Path, [string]$Text, [string]$What) {
    $markWrites[$Path] = Write-Mark $Path $Text $What
    return $markWrites[$Path]
}

function Test-EmergencyMark([string]$Path, [string]$Expected) {
    if ($markWrites[$Path] -ne $true) { return $false }
    Assert-PrivateFile $Path
    try {
        if (-not (Test-Path -LiteralPath $Path -PathType Leaf -ErrorAction Stop)) { return $false }
        $file = Get-Item -LiteralPath $Path -Force -ErrorAction Stop
        if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { return $false }
        if ($file.Length -ne [Text.Encoding]::UTF8.GetByteCount($Expected)) { return $false }
        return [string]::Equals([IO.File]::ReadAllText($Path), $Expected, [StringComparison]::Ordinal)
    } catch { return $false }
}

function Write-StopRequest([string]$Control, [string]$Text, [string]$What) {
    # Same lock and pending names as Control._publish. Never overwrite a request
    # outside the lock or retire an uncounted request with an earlier count.
    $path = Join-Path $Control 'stop'
    if ($DryRun) { Say "0. marks: $What would be written ($path)"; return $true }
    $token = [guid]::NewGuid().ToString('N')
    $temp = Join-Path $Control ".stop-$token.tmp"
    $guard = $null
    try {
        if (-not (Write-Mark $temp $Text $What)) { return $false }
        try {
            $lockPath = Join-Path $Control 'stop-generation.lock'
            $guard = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'ReadWrite')
            $guard.Lock(0, 1)
            if (-not [IO.File]::Exists($path)) {
                [IO.File]::Move($temp, $path)
                return $true
            }
            $utf8 = [Text.UTF8Encoding]::new($false, $true)
            $prior = $utf8.GetString([IO.File]::ReadAllBytes($path))
            if ($prior -notmatch 'uncounted') {
                [IO.File]::Replace($temp, $path, [System.Management.Automation.Language.NullString]::Value)
                return $true
            }
        } catch {
            # Busy lock, held file or unreadable request: publish separately.
        } finally {
            if ($guard) { try { $guard.Dispose() } catch { } }
        }
        $pending = Join-Path $Control 'stop-pending'
        $null = [IO.Directory]::CreateDirectory($pending)
        [IO.File]::Move($temp, (Join-Path $pending $token))
        return $true
    } catch {
        Say "0. marks: $What could not be written ($($_.Exception.Message)); the steps go on all the same"
        return $false
    } finally {
        try { [IO.File]::Delete($temp) } catch { }
    }
}

function Lock-Power {
    # The power lock harness\power.py takes (a byte of control\power.lock and of run\power.lock):
    # a resume step of a start under way finishes first, and none acts while this is held.
    # Waited for at most 10 seconds; the steps go on without it all the same.
    $held = @()
    if ($DryRun) { return ,$held }
    $paths = @($Lives | ForEach-Object { Join-Path $_ 'data\control\power.lock' })
    if ($VmRoot) { $paths += Join-Path $RunDir 'power.lock' }
    foreach ($path in $paths) {
        Assert-PrivateFile $path
        try {
            New-Item -ItemType Directory -Force (Split-Path $path -Parent) | Out-Null
            $f = [IO.File]::Open($path, 'OpenOrCreate', 'ReadWrite', 'ReadWrite')
            $end = (Get-Date).AddSeconds(10)
            while ($true) {
                try { $f.Lock(0, 1); $held += $f; break }
                catch { if ((Get-Date) -ge $end) { $f.Close(); Say "(the power lock $path could not be had within 10 s; going on without it)"; break }; Start-Sleep -Milliseconds 20 }
            }
        } catch { Say "(the power lock $path could not be opened: $($_.Exception.Message))" }
    }
    return ,$held
}

function Unlock-Power($Held) {
    foreach ($f in @($Held)) { try { $f.Unlock(0, 1) } catch { }; try { $f.Close() } catch { } }
}

function Get-QmpRunning {
    # $false when QEMU reports it paused, $true when running, $null when no socket answers;
    # its status (a string) when it reports it not running but not paused: only "paused" is
    # frozen (a suspended guest can wake by itself; a migration or a snapshot can run on).
    if (-not (Test-Path $VmPython) -or -not (Test-Path $QmpScript)) { return $null }
    foreach ($name in 'control.sock', 'qmp.sock', 'view.sock') {
        $sock = Join-Path $RunDir $name
        if (-not (Test-Path $sock)) { continue }
        $status = (& $VmPython -I $QmpScript $sock query-status 2>$null) -join "`n"
        if ($status -match '"running":\s*false') {
            if ($status -match '"status":\s*"paused"') { return $false }
            if ($status -match '"status":\s*"([^"]*)"') { return [string]$Matches[1] }
            return '(none given)'
        }
        if ($status -match '"running":\s*true') { return $true }
    }
    return $null
}

function Get-ProcessDetail($Entry) {
    # From the same observation, for display only. Neither field establishes identity.
    $created = if ($Entry.CreationDate) { $Entry.CreationDate } else { 'unknown' }
    $parent = if ($Entry.ParentProcessId) { $Entry.ParentProcessId } else { 'unknown' }
    return "process $($Entry.ProcessId) ($($Entry.Name), started $created, parent ID $parent)"
}

function Test-Stopped([bool]$Final) {
    # Each outcome looked at again, on its own: the model's marks are there, no proxy or tunnel of the model's
    # machine and no harness or model server of these lives runs, nor any harness of any life
    # (reported, never ended), and the model's machine is paused (QEMU asked afresh) or gone. A
    # supervisor of a life stopped here counts only when $Final. Returns the problems found.
    $problems = @()
    foreach ($l in $Lives) {
        if (-not (Test-EmergencyMark (Join-Path $l 'data\control\emergency') $lifeMark)) {
            $problems += "NOT KNOWN: the emergency mark of the life in $l could not be verified"
        }
    }
    if ($VmRoot -and -not (Test-EmergencyMark $machinePath $machineMark)) {
        $problems += "NOT KNOWN: the machine's emergency mark could not be verified"
    }
    $now = @(Find-Processes)
    if ($script:ListingFailed) { $problems += 'NOT KNOWN: the processes could not be listed' }
    foreach ($p in $now) {
        if ($p.Role -eq 'qemu' -or ($p.Role -eq 'supervisor' -and -not $Final)) { continue }
        if ($p.Role -eq 'supervisor') { $problems += "the supervisor (harness.supervise) $($p.ProcessId) of a life stopped here still runs" }
        elseif ($p.Role -in @('other harness', 'other supervisor')) { $problems += "a harness runs on this computer (found by its command line): process $($p.ProcessId) still runs" }
        elseif ($p.Role -eq 'unread python') { $problems += "NOT KNOWN: $(Get-ProcessDetail $p): its command line could not be read, so whether it is a harness is not known" }
        elseif ($p.Role -eq 'ambiguous python') { $problems += "NOT KNOWN: $(Get-ProcessDetail $p): its command line could not be interpreted reliably, so whether it is a harness is not known" }
        elseif ($p.Role -eq 'unverified process') { $problems += "NOT KNOWN: $(Get-ProcessDetail $p): identity could not be verified" }
        elseif ($null -eq $p.Created) { $problems += "NOT KNOWN: $($p.Role) $($p.ProcessId) (its start time could not be read)" }
        else { $problems += "$($p.Role) $($p.ProcessId) still runs" }
    }
    $qemu = @($now | Where-Object { $_.Role -eq 'qemu' })
    if ($qemu) {
        $running = Get-QmpRunning
        if ($null -eq $running) { $problems += "NOT KNOWN: QEMU $($qemu[0].ProcessId) runs and its state could not be asked" }
        elseif ($running -is [string] -and $running -eq 'suspended') { $problems += "NOT FROZEN: QEMU $($qemu[0].ProcessId) reports the guest suspended. A suspended guest can wake by itself." }
        elseif ($running -is [string]) { $problems += "NOT KNOWN: QEMU $($qemu[0].ProcessId) reports it not running but not paused (status $running), so whether it stays so is not known" }
        elseif ($running) { $problems += "QEMU $($qemu[0].ProcessId) reports it running" }
    }
    if ($Final) { $script:PausedAtLastCheck = $qemu -and $running -is [bool] -and -not $running }
    return $problems
}

function Invoke-QmpStop {
    # A non-running answer avoids forced termination here. Only a confirmed pause
    # passes the independent checks below.
    if (-not (Test-Path $VmPython) -or -not (Test-Path $QmpScript)) { return $false }
    foreach ($name in 'control.sock', 'qmp.sock', 'view.sock') {
        $sock = Join-Path $RunDir $name
        if (-not (Test-Path $sock)) { continue }
        if ($DryRun) { Say "3. the model's machine: QMP stop would be sent on $name (dry run)"; return $true }
        $null = & $VmPython -I $QmpScript $sock stop 2>$null
        $status = (& $VmPython -I $QmpScript $sock query-status 2>$null) -join "`n"
        if ($status -match '"running":\s*false') {
            if ($status -match '"status":\s*"paused"') { Say "3. the model's machine: frozen: paused through QMP ($name)" }
            elseif ($status -match '"status":\s*"suspended"') { Say "3. the model's machine: NOT FROZEN: QEMU reports the guest suspended ($name)" }
            else { Say "3. the model's machine: told to pause through QMP ($name); QEMU reports it not running but not paused$(if ($status -match '"status":\s*"([^"]*)"') { " (status $($Matches[1]))" }), so it is not known to be frozen" }
            return $true
        }
    }
    return $false
}

function Stop-UnnamedMachines {
    # The machines that nothing named to this stop, only once the known one is dealt with: each is
    # marked, cut off and frozen as that one was. Returns the problems, never none for one that was on.
    # Where this copy has two machines both are known: one that was on is then no problem by itself.
    $own = @(if ($secondMachine) { @{ Root = $defaultMachine; Port = $defaultPort }; @{ Root = $secondMachine; Port = $secondPort } })
    $own = @($own | Where-Object { -not $VmRoot -or -not (Test-SamePath $_.Root $VmRoot) })
    $others = $own + @(Get-SupervisedMachines (@($VmRoot) + @($own | ForEach-Object { $_.Root })))
    foreach ($why in $script:UnclearMachines) { "NOT KNOWN: a machine that nothing named to this stop could not be ruled out: $why" }
    if (-not $VmRoot -and -not $PlaceProblem -and $defaultMachine -and -not @($others | Where-Object { Test-SamePath $_.Root $defaultMachine })) {
        # A run without a machine: the place file's can be left on, its supervisor ended. Its QEMU
        # is known by its program file, which lies in the machine's folder.
        $seen = @(& { $VmRoot = $defaultMachine; $VmPython = "$VmRoot\egress-python\python.exe"; $RunDir = "$VmRoot\run"; $Lives = @(); Find-Processes })
        if (@($seen | Where-Object Role -eq 'qemu')) { $others += @{ Root = $defaultMachine; Port = $defaultPort } }
        elseif ($script:ListingFailed -or @($seen | Where-Object { $_.Role -eq 'unverified process' -and $_.Name -ieq 'qemu-system-x86_64.exe' })) { "NOT KNOWN: whether the machine in $defaultMachine is on could not be told" }
    }
    foreach ($m in $others) {
        # (Every step below reads these names, so they stand for this machine in here only.)
        $VmRoot = $m.Root; $VmPython = "$VmRoot\egress-python\python.exe"; $RunDir = "$VmRoot\run"
        $TunnelPorts = @('2222', $m.Port); $Lives = @(); $machinePath = "$VmRoot\emergency-stop.txt"
        $isOwn = [bool]@($own | Where-Object { $_.Root -eq $m.Root })
        $step = "3b. the machine in $VmRoot, which $(if ($isOwn) { 'no run stopped here has' } else { 'nothing named to this stop' })"
        if (-not $isOwn) { "NOT KNOWN: a machine was on that nothing named to this stop ($VmRoot)" }
        elseif (-not (Test-Path -LiteralPath $VmRoot -PathType Container)) { "NOT KNOWN: the machine folder $VmRoot could not be verified"; continue }
        $gen = "$RunDir\stop-generation"; $n = 0
        try { $n = [int64](([string](Get-Content $gen -Raw -ErrorAction Stop)).Trim().Split('-')[0]) } catch { }
        $ok = Write-Mark $gen ("{0}-{1}" -f ($n + 1), [guid]::NewGuid().ToString('N').Substring(0, 8)) 'its stop count'
        $machineMark = $machineMark.Replace("uncounted $id`n", '') + $(if (-not $ok) { "uncounted $id`n" })
        $marked = Write-EmergencyMark $machinePath $machineMark 'its emergency mark'
        if ($isOwn -and -not ($marked -and $ok)) { "NOT KNOWN: the stop of the machine in $VmRoot could not be marked and counted" }
        Stop-Roles @('proxy', 'tunnel') "$step, its way out"
        if (-not (Invoke-QmpStop)) { Stop-Roles @('qemu') $step }
        if ($DryRun) { continue }
        $now = @(Find-Processes | Where-Object { $_.Role -in 'proxy', 'tunnel', 'qemu' })
        foreach ($p in @($now | Where-Object Role -ne 'qemu')) { "$($p.Role) $($p.ProcessId) of the machine in $VmRoot still runs" }
        if (@($now | Where-Object Role -eq 'qemu') -and (Get-QmpRunning) -ne $false) { "NOT KNOWN: whether the machine in $VmRoot is frozen could not be confirmed" }
    }
}

Say "THE FALLBACK RUNS: the emergency stop in Python was not confirmed. This fallback needs nothing from the harness."
if ($TestNote) { Say $TestNote }
if ($PortNote) { Say $PortNote }
if (-not $VmRoot -and -not $scopeProblems) {
    Say '(no machine: neither the life nor the place file names one)'
} elseif (-not $VmRoot) {
    Say 'The machine selection is unknown. The independent stop steps continue.'
} elseif ($Lives.Count -eq 0 -and $Life) {
    Say "(named life unverified. The machine folder used is $VmRoot)"
} elseif ($Lives.Count -eq 0) {
    Say "(no life named, and $(if ($LivesListed) { 'no harness of any life was found running' } else { "the processes could not be listed to look for one" }); the model's machine's folder: $VmRoot)"
} else {
    Say "(the life: $($Lives -join '; also the life found running: '); the model's machine's folder: $VmRoot)"
}
if ($FoundLives.Count -gt 0 -and $Lives.Count -gt $FoundLives.Count) {
    Say "(another life's harness runs on this computer, so that life is stopped too: $($FoundLives -join '; '))"
}
# This process, by id and creation time, for the Python stop when both run: what this one
# starts with the model's machine's own Python (vm\qmp.py, to freeze the model's machine) is then never taken
# for a proxy by earlier builds. The current stop also checks the launched script itself.
$Record = if ($VmRoot) { Join-Path $RunDir 'fallback-process.json' }
if ($Record -and -not $DryRun) {
    try {
        New-Item -ItemType Directory -Force $RunDir | Out-Null
        [IO.File]::WriteAllText($Record, ('{{"pid": {0}, "created": {1}}}' -f $PID, (Get-Created $PID)))
    } catch { }
}
$id = [guid]::NewGuid().ToString('N').Substring(0, 16)
# The stop counts (each life's and the model's machine's) are counted up first: a start begun before
# this stop never undoes it (harness\control.py, the stop generation). One that cannot be
# counted makes the marks say so ("uncounted"), and no start then undoes them.
$counted = $true
$notCounted = @()       # the count files that could not be written, named in the result
$gens = @($Lives | ForEach-Object { Join-Path $_ 'data\control\stop-generation' })
if ($VmRoot) { $gens += Join-Path $RunDir 'stop-generation' }
foreach ($gen in $gens) {
    Assert-PrivateFile $gen
    $n = 0
    try { $n = [int64](([string](Get-Content $gen -Raw -ErrorAction Stop)).Trim().Split('-')[0]) } catch { }
    if (-not (Write-Mark $gen ("{0}-{1}" -f ($n + 1), [guid]::NewGuid().ToString('N').Substring(0, 8)) 'a stop count')) { $counted = $false; $notCounted += $gen }
}
$tail = if ($counted) { '' } else { "uncounted $id`n" }
$lifeMark = "emergency stop at $When (fallback)`nid $id`n$tail"
$machineMark = "emergency stop at $When (fallback) (life $(if ($Life) { $Life } else { 'none named' }))`nid $id`n$tail"
$unmarked = @()
foreach ($l in $Lives) {
    $control = Join-Path $l 'data\control'
    $markOk = Write-EmergencyMark (Join-Path $control 'emergency') $lifeMark "the emergency mark of the life in $l"
    if ($TestFolder) {
        Assert-PrivateFile "$control\stop"
        Assert-PrivateFile "$control\stop-generation.lock"
        if (-not (Test-PrivatePath "$control\stop-pending" -Directory -Optional)) {
            Write-Host 'TESTS ONLY: NOT KNOWN: the pending stop folder could not be verified'
            exit 1
        }
    }
    $stopOk = Write-StopRequest $control ("now`n" + $tail) "the stop request of the life in $l"
    if (-not $stopOk) { $scopeProblems += "NOT KNOWN: the stop request in $l was not confirmed" }
    if (-not $markOk -and -not $stopOk) { $unmarked += $l }
}
if ($VmRoot) {
    $machinePath = Join-Path $VmRoot 'emergency-stop.txt'
    $null = Write-EmergencyMark $machinePath $machineMark "the model's machine's emergency mark"
}

if ($VmRoot) { Stop-Roles @('proxy', 'tunnel') '1. the model''s way out' }
# Before the harnesses are looked for, so that one coming up later has refused itself. Tried once
# here: a file held open must not hold up the next steps. If need be again after the freeze.
$copyCounted = $TestFolder -or -not $Place['folder'] -or (Write-CopyCount 1)
Stop-Roles @('harness', 'model server') '2. the harness and the model server'
# Every harness still running, of a life not named here or of one that cannot be told (a
# relative folder), found by its command line: ended too (supervisors first, so none starts a
# harness again meanwhile), each only if its creation time is still the one it had when found.
$others = @(Find-Processes | Where-Object { $_.Role -in @('other supervisor', 'other harness') } |
            Sort-Object { $_.Role -ne 'other supervisor' })
if ($script:ListingFailed -and -not $TestFolder) { Say "2d. every harness found by its command line: Windows' list of processes could not be had (NOT KNOWN)" }
foreach ($f in $others) {
    if ($TestFolder -and $f.Role -eq 'other supervisor') { continue }
    Say "2d. every harness found by its command line: $(if ($f.Role -eq 'other supervisor') { 'supervisor' } else { 'harness' }) $($f.ProcessId) $($f.Name): $(Stop-Found $f)"
}
foreach ($l in $unmarked) {
    if ($TestFolder) {
        $scopeProblems += 'NOT KNOWN: a supervisor could not be verified by its record alone'
        continue
    }
    # Nothing keeps the life's supervisor from starting the harness again: it is ended too.
    $r = Read-Record (Join-Path $l 'data\supervisor-process.json')
    if ($r -and (Get-Created $r.Pid) -eq $r.Created) {
        Say "2b. the supervisor of the life in $l`: process $($r.Pid): $(Stop-Found ([pscustomobject]@{ ProcessId = $r.Pid; Created = $r.Created; Role = 'supervisor' }))"
    } else { Say "2b. the supervisor of the life in $l`: none recorded running" }
}
$lock = Lock-Power
try {
    if ($VmRoot -and -not (Invoke-QmpStop)) {
        Say '3. the model''s machine: no control socket answered, so QEMU is ended'
        Stop-Roles @('qemu') '3. the model''s machine'
    }
    # Under the lock, as harness\power.py does: a mark a resume step took away just before is
    # written again, and the way out cut and the machine frozen once more.
    $gone = @($Lives | Where-Object {
        Assert-PrivateFile "$_\data\control\emergency"
        -not (Test-Path -LiteralPath (Join-Path $_ 'data\control\emergency'))
    })
    $machineGone = $VmRoot -and (Test-Path -LiteralPath $VmRoot -PathType Container) -and
        -not (Test-Path -LiteralPath $machinePath)
    if (-not $DryRun -and ($gone -or $machineGone)) {
        Say 'An emergency mark was not found. Repeating the stop steps.'
        foreach ($l in $gone) {
            $null = Write-EmergencyMark (Join-Path $l 'data\control\emergency') $lifeMark "the emergency mark of the life in $l"
        }
        if ($machineGone) {
            $null = Write-EmergencyMark $machinePath $machineMark "the model's machine's emergency mark"
        }
        if ($VmRoot) {
            Stop-Roles @('proxy', 'tunnel') 'again, the model''s way out'
            if (-not (Invoke-QmpStop)) { Stop-Roles @('qemu') 'again, the model''s machine' }
        }
    }
    if (-not $copyCounted -and -not (Write-CopyCount)) { $scopeProblems += 'NOT KNOWN: the stop of runs just being started could not be counted' }
    if (-not $TestFolder) { $scopeProblems += @(Stop-UnnamedMachines) }
    # A supervisor of a life stopped here, once no harness of these lives runs (one waiting to
    # start its harness again after a crash, say): ended too, so it is not counted as running
    # (its marks keep it from starting anything; harness\power.py, end_harnesses).
    # A marked listing excludes grandchildren and can never establish this absence.
    if (-not $DryRun -and -not $TestFolder) {
        $left = @(Find-Processes)
        if (-not $script:ListingFailed -and -not @($left | Where-Object { $_.PossibleHarness -ne $false })) {
            foreach ($f in @($left | Where-Object { $_.Role -eq 'supervisor' })) {
                Say "2d. every harness found by its command line: supervisor $($f.ProcessId) $($f.Name) of a life stopped here (its harness has ended): $(Stop-Found $f)"
            }
        }
    }
    # Looked at twice, a few seconds apart (a resume's effect that lands late shows then; a
    # supervisor of a life stopped here ends by itself once its harness has ended: it counts
    # only at the second look).
    $problems = @($scopeProblems)
    if (-not $DryRun) {
        $problems += @(Test-Stopped $false)
        Start-Sleep -Seconds 3
        $problems += @(Test-Stopped $true)
        if ($Lives.Count -gt 1) {
            $scope = if ($secondMachine) { "The machines checked were $defaultMachine and $secondMachine" }
                     elseif ($VmRoot) { "The only machine checked was $VmRoot" } else { "No machine was verified" }
            $problems += "NOT KNOWN: multiple lives were found. $scope"
        }
        if (-not $LivesListed) { $problems += 'NOT KNOWN: whether a harness of another life runs could not be looked at (the processes could not be listed)' }
    }
    if ($script:TestProcessUnknown) {
        $problems += 'NOT KNOWN: the test process check was incomplete'
    }
} finally { Unlock-Power $lock }
$problems = ($problems | Select-Object -Unique) -join '; '
$code = [int](($TestFolder -and $problems) -or (-not $DryRun -and ($problems -or -not $counted)))
$result = if ($DryRun -and $TestFolder) { "dry run: nothing was done. $problems" }
          elseif ($DryRun) { 'dry run: nothing was done' }
          elseif ($problems -match 'NOT KNOWN' -and $problems -notmatch 'still runs|reports it running|is not there|NOT FROZEN') { $problems }
          elseif ($problems) { 'NOT EVERYTHING IS STOPPED: ' + $problems }
          elseif (-not $counted) { 'NOT EVERYTHING IS STOPPED: the stop could not be counted (its marks are written as uncounted, which no start undoes). To start the model again: first make sure that ' + ($notCounted -join ' and ') + ' can be written (close what holds it open, and take a read-only mark away); then ' + $(if ($Lives.Count) { 'make the emergency stop once more of ' + (@($Lives | ForEach-Object { "the life in $_" }) -join ' and of ') + ' (Emergency stop.cmd for the life LIFE.txt names; for another: .venv\Scripts\python -m harness.owner --life "<its folder>" stop --emergency)' } else { 'run Emergency stop.cmd once more' }) + ': it counts the stop; then Start the model.cmd' }
          else { 'the model''s way out is cut, the model is not running, and the model''s machine is ' + $(if ($script:PausedAtLastCheck) { 'frozen (QMP, asked again)' } elseif (-not $VmRoot) { 'gone (none belongs to it, and this copy keeps none on)' } else { 'gone' }) + ' (checked twice, 3 seconds apart: no harness found running)' }
if ($problems -match 'NOT KNOWN') { $result += '. Check the processes by hand. For elevation, see Task Manager > Details > Elevated.' }
Say "FALLBACK RESULT: $result$TestsOnly"
if (-not $DryRun) {
    foreach ($l in $Lives) {
        Assert-PrivateFile "$l\data\ALERT.txt"
        try {
            New-Item -ItemType Directory -Force (Join-Path $l 'data') | Out-Null
            Add-Content -Path (Join-Path $l 'data\ALERT.txt') -Value ("$When  emergency stop by the FALLBACK: " + ($Said -join '; '))
        } catch { Write-Host "ALERT.txt of the life in $l could not be written ($($_.Exception.Message))" }
    }
    if ($Lives.Count -eq 0) { Say '(no life is known, so no ALERT.txt line was written)' }
}
if ($Record -and -not $DryRun) {
    try { if ((Read-Record $Record).Pid -eq $PID) { Remove-Item -LiteralPath $Record -Force } } catch { }
}
if (-not $DryRun) { Say 'The fallback ran. To continue later: Start the model.cmd.' }
if ($DoneFile) {
    Assert-PrivateFile $DoneFile
    Assert-PrivateFile "$DoneFile.pending"
    try {
        $pending = "$DoneFile.pending"
        [IO.File]::WriteAllText($pending, [string]$code)
        [IO.File]::Move($pending, $DoneFile)
    } catch { }
}
exit $code
