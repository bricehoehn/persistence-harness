<#
Start the model's virtual machine headless (no window) and wait until ssh answers.

    powershell -ExecutionPolicy Bypass -File vm\start.ps1
    ... -Internet       also run the egress proxy and its tunnel (the model's only way out). What it
                        lets out is the run's switch, internet.json in the machine's folder, which
                        "Start the model.cmd" sets (harness\internet_switch.py). Without it: nothing
    ... -NormalIntegrity  run QEMU at the owner's normal (medium) integrity. Without it
                          QEMU runs at low integrity, the default: a bug
                          in QEMU then cannot write to the owner's files. The harness
                          writes screenshots into the machine's run\screens, labelled low here
                          (harness setting vm_screens_dir). -LowIntegrity is still accepted
                          and changes nothing.
    ... -Accel tcg      plain emulation instead of the Windows hypervisor (WHPX)
    ... -ShownTimezone Europe/Berlin     the zone of the times the proxy's refusals tell
                        the model's machine: the life's shown_timezone ("Start the model.cmd" passes
                        it). "local" (this PC's own zone) if not given; "UTC" as before.
    ... -TunnelUser harness   the proxy's tunnel logs in to the machine as the harness's own
                        account (vm\README.txt), with keys\harness-account_ed25519, so that, while
                        the tunnel is up, the model's account cannot take the port the web comes
                        through there without root (it has sudo). "Start the model.cmd" passes the life's vm_harness_user. "user" if
                        not given, as before. This script's own looks at the machine (whether ssh
                        answers; port 3128 inside) log in as the same account, each ended after
                        $GuestSeconds seconds (config.ps1).

supervise.py runs QEMU and, with -Internet, the proxy, for exactly as long as QEMU
runs. The network walls are in the QEMU command line below and in egress_proxy.py.
Nothing here listens on anything but 127.0.0.1.
#>
param(
    [switch]$Internet,
    [switch]$LowIntegrity,       # the default now; kept so that older commands still work
    [switch]$NormalIntegrity,
    [ValidateSet('whpx', 'tcg')][string]$Accel = 'whpx',
    [int]$WaitSeconds = 300,
    [string]$ShownTimezone = 'local',
    [ValidatePattern('^[a-z_][a-z0-9_-]{0,31}$')][string]$TunnelUser = 'user',
    # Start the model.cmd: an emergency stop's mark here means a stop made after that start's own
    # resume, so nothing is started (a start by hand takes the mark back, below).
    [switch]$RefuseDuringEmergencyStop,
    # Start the model.cmd: the start recorded the stop counts it began at (run\start-authorized.json);
    # they are looked at again right before QEMU starts, and by supervise.py before every
    # start of QEMU or a proxy (stopcount.py lists each such act and its guard).
    [switch]$Authorized,
    [ValidateRange(1, 255)][int]$ProfileCpus,
    [ValidateRange(1024, 4194304)][int]$ProfileMemoryMB,
    # By hand, where every run has a disk of its own: the folder of the run whose disk is meant.
    [string]$ForLife
)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
# Compare with the desktop that runs Emergency stop.cmd on double-click.
# An elevated start must remain reachable by that desktop's token.
if (-not ('VmStartRights' -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;

public static class VmStartRights {
    private const uint TokenQuery = 0x0008, TokenDuplicate = 0x0002;
    private const uint QueryLimited = 0x1000;
    // Match harness/startguard.py STOP_NEEDS: inspect, read, end and wait.
    private const uint StopNeeds = 0x0400 | 0x0010 | 0x0001 | QueryLimited | 0x00100000;

    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentProcessId();
    [DllImport("kernel32.dll", SetLastError=true)]
    private static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll", SetLastError=true)]
    private static extern bool CloseHandle(IntPtr handle);
    [DllImport("user32.dll")]
    private static extern IntPtr GetShellWindow();
    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
    [DllImport("advapi32.dll", SetLastError=true)]
    private static extern bool OpenProcessToken(IntPtr process, uint access, out SafeAccessTokenHandle token);
    [DllImport("advapi32.dll", SetLastError=true)]
    private static extern bool GetTokenInformation(SafeAccessTokenHandle token, int info,
        out int value, int length, out int size);
    [DllImport("advapi32.dll", SetLastError=true)]
    private static extern bool ImpersonateLoggedOnUser(SafeAccessTokenHandle token);
    [DllImport("advapi32.dll", SetLastError=true)]
    private static extern bool RevertToSelf();

    private static bool IsElevated(SafeAccessTokenHandle token) {
        int value, size;
        if (!GetTokenInformation(token, 20, out value, 4, out size)) // TokenElevation
            throw new Win32Exception(Marshal.GetLastWin32Error());
        if (size != 4) throw new InvalidOperationException("Windows returned an invalid token elevation size.");
        return value != 0;
    }

    public static bool Elevated() {
        SafeAccessTokenHandle token;
        if (!OpenProcessToken(GetCurrentProcess(), TokenQuery, out token))
            throw new Win32Exception(Marshal.GetLastWin32Error());
        using (token) { return IsElevated(token); }
    }

    public static bool ElevatedShellCanStop() {
        uint shellPid;
        IntPtr window = GetShellWindow();
        if (window == IntPtr.Zero || GetWindowThreadProcessId(window, out shellPid) == 0 || shellPid == 0)
            return false;
        IntPtr shell = OpenProcess(QueryLimited, false, shellPid);
        if (shell == IntPtr.Zero) return false;
        try {
            SafeAccessTokenHandle token;
            if (!OpenProcessToken(shell, TokenQuery | TokenDuplicate, out token)) return false;
            using (token) {
                if (!IsElevated(token) || !ImpersonateLoggedOnUser(token)) return false;
                try {
                    // Ask Windows whether the shell can actually reach this exact process.
                    IntPtr target = OpenProcess(StopNeeds, false, GetCurrentProcessId());
                    if (target == IntPtr.Zero) return false;
                    CloseHandle(target);
                    return true;
                } finally {
                    if (!RevertToSelf()) throw new Win32Exception(Marshal.GetLastWin32Error());
                }
            }
        } finally {
            CloseHandle(shell);
        }
    }
}
"@
}
if ([VmStartRights]::Elevated() -and -not [VmStartRights]::ElevatedShellCanStop()) {
    throw 'Start refused. File Explorer is not elevated or cannot reach this process. Start from your desktop so the stop can reach the machine.'
}
if ($LowIntegrity -and $NormalIntegrity) { throw "give -NormalIntegrity or -LowIntegrity, not both" }
$LowIntegrity = -not $NormalIntegrity
$profileArgs = @()
if ($PSBoundParameters.ContainsKey('ProfileCpus') -or $PSBoundParameters.ContainsKey('ProfileMemoryMB')) {
    if (-not ($Authorized -and $RefuseDuringEmergencyStop -and $LowIntegrity -and
              $ProfileCpus -and $ProfileMemoryMB)) {
        throw 'A resource profile requires both values and an authorized low-integrity start.'
    }
    $Cpus = $ProfileCpus
    $MemoryMB = $ProfileMemoryMB
    $profileArgs = @("$Cpus", "$MemoryMB")
}

if (-not (Test-Path $VmPython)) { throw "missing $VmPython; nothing was started (no other Python is used)" }
if ($Internet -and $TunnelUser -ne 'user' -and -not (Test-Path $AccountKey)) {
    throw "missing $AccountKey, the key the tunnel logs in with as $TunnelUser; nothing was started"
}
function Deny-Start([int]$Code, [string]$Why) {
    # harness\startwindow.py tells the owner the reason by this code. By hand it is an error as usual.
    if (-not $Authorized) { throw $Why }
    Write-Output $Why
    exit $Code
}
try { $left = @(Get-VmLeftovers) }
catch { Deny-Start 3 "$($_.Exception.Message) Nothing was started." }
if ($left) {
    Deny-Start 4 ("still running from an earlier start, so nothing was started; run stop.ps1 first:`n" +
                  (($left | ForEach-Object { "  $($_.Role) $($_.ProcessId) $($_.Name)" }) -join "`n"))
}
New-Item -ItemType Directory -Force $RunDir, $LogDir, "$LogDir\egress", $ViewDir | Out-Null
Remove-Item -Force -ErrorAction SilentlyContinue $QmpSocket, $ControlSocket, $ViewSocket, $PidFile, "$RunDir\events.sock", "$RunDir\proxy.pid", "$RunDir\supervisor.pid"
if ($RefuseDuringEmergencyStop) {
    # Start the model.cmd: its resume has taken back the stop it began after; a mark here now is a
    # stop made since, so nothing is started, and the mark is never taken away here (a
    # mark written after this look stays too: supervise.py then starts nothing).
    if (Test-Path $EmergencyMark) { throw "an emergency stop is in force ($EmergencyMark), so nothing was started" }
} else {
    # A start by hand takes back an emergency stop's mark (nothing of this machine runs now).
    Remove-Item -Force -ErrorAction SilentlyContinue $EmergencyMark
}
# The zone the proxy tells times in (it reads this file; Start the model.cmd writes it too).
Set-Content -Encoding ascii -NoNewline -Path "$RunDir\shown-timezone.txt" -Value $ShownTimezone

# The disk is this start's run's (harness\run_disks.py has put it there, under the same lock).
. "$PSScriptRoot\disks.ps1"
try { Assert-DiskOwner $(if ($Authorized) { Get-StartedLife } else { $ForLife }) }
catch { Deny-Start 5 $_.Exception.Message }

# Integrity labels. The proxy always runs at low integrity, so its log folder is
# labelled low. QEMU's sockets and disk are labelled low only when QEMU runs low:
# otherwise a low-integrity program could open the sockets of a normal QEMU.
$qemuLabel = if ($LowIntegrity) { 'low' } else { 'medium' }
function Set-VmLabel([string]$Path, [string]$Label) {
    & "$env:SystemRoot\System32\icacls.exe" $Path /setintegritylevel "(OI)(CI)$Label" /T /Q | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Could not set $Label integrity on $Path (exit $LASTEXITCODE). Nothing was started."
    }
}
Set-VmLabel "$LogDir\egress" low
Set-VmLabel $RunDir $qemuLabel
Set-VmLabel "$VmRoot\disk" $qemuLabel

# -cpu max: with WHPX the guest sees this PC's own CPU features (the plain qemu64
# model does not even get through the BIOS under WHPX here).
# Match setup (whpx.py). Keep WHPX acceleration without nested Intel VMX.
if ($Accel -eq 'whpx') { $accelArgs = @('-accel', 'whpx', '-cpu', 'max,-vmx') }
else                   { $accelArgs = @('-accel', 'tcg,thread=multi', '-cpu', 'max') }

$qemuArgs = @(
    '-name', $MachineName,
    '-nodefaults',                       # no device we did not ask for (no default NIC, CD, floppy, serial, monitor)
    '-no-user-config',                   # ignore any QEMU config file on this PC
    # Fewer built-in devices: no SATA controller, no SMBus, no VMware backdoor port, no HPET.
    '-machine', 'q35,sata=off,smbus=off,vmport=off,hpet=off'
) + $accelArgs + @(
    '-smp', "$Cpus",
    '-m', "$MemoryMB",                   # fixed memory, and no balloon device below
    '-rtc', 'base=utc',
    # The model's own disk: a growable qcow2 image (64 GB at most).
    '-drive', "file=$Disk,if=virtio,format=qcow2,cache=writeback,discard=unmap",
    # The network. user = QEMU's built-in user-mode stack (no host adapter, no driver).
    #   restrict=on : the guest is isolated. No packet it sends is passed to the host
    #                 or anywhere else: not the host's loopback through 10.0.2.2, not the
    #                 DNS forwarder at 10.0.2.3, not the router, the LAN or the internet.
    #                 Only the forward below still works.
    #   ipv6=off    : no IPv6 at all.
    #   hostfwd     : the harness's one way in: 127.0.0.1:$SshPort on the host -> guest port 22.
    # Written as -netdev and -device, not as the short -nic: -nic leaves the card's `vectors` at 0
    # (QEMU's net.c zeroes it), so the card had no message interrupts (MSI-X; the disk and USB
    # have them), only a shared interrupt line. After an emergency stop's freeze the machine
    # could stay unreachable for minutes, until a key was pressed on it: that this line got
    # stuck is inferred. Walls, forward and card are the same; first among the -device
    # lines, so it keeps its place.
    '-netdev', "user,id=net0,restrict=on,ipv6=off,hostfwd=tcp:127.0.0.1:${SshPort}-:22",
    '-device', 'virtio-net-pci,netdev=net0',
    # Screen, pointer, keyboard: worked from outside over QMP; nothing inside the guest.
    '-device', "bochs-display,xres=$ScreenW,yres=$ScreenH",  # simple framebuffer, no VGA legacy
    '-device', 'qemu-xhci',
    '-device', 'usb-tablet',             # absolute pointer, so clicks land where aimed
                                         # (the keyboard is the machine's own PS/2 one)
    '-display', 'none',                  # headless: no window, no VNC, no SPICE
    # Control sockets: Unix socket files, on no network; only the owner's account can open
    # them. QEMU serves one client per socket, and the harness keeps its connection open,
    # so the scripts have a socket of their own, and so does the owner's window (ui\),
    # which only takes pictures of the screen (screendump into $ViewDir).
    '-qmp', "unix:$QmpSocket,server=on,wait=off",
    '-qmp', "unix:$ControlSocket,server=on,wait=off",
    '-qmp', "unix:$ViewSocket,server=on,wait=off",
    '-serial', 'none', '-parallel', 'none', '-monitor', 'none',
    # A reboot inside the guest makes QEMU exit (WHPX cannot reset a running guest
    # here); supervise.py then starts it again.
    '-action', 'reboot=shutdown'
)
# Not present, on purpose: no shared folders (-virtfs, smb=), no clipboard or
# drag and drop (no SPICE, no vdagent channel), no guest agent channel, no sound.

Clear-Content -ErrorAction SilentlyContinue "$LogDir\qemu-stderr.log"
$started = Get-Date
$flags = @($(if ($Internet) { '1' } else { '0' }), $(if ($LowIntegrity) { '1' } else { '0' }),
           "--shown-timezone=$ShownTimezone", "--tunnel-user=$TunnelUser") + $(if ($Authorized) { @('--guarded') } else { @() })
if ($Authorized) {
    # Immediately before anything starts: a stop of any kind made since the start began.
    $why = & $VmPython -I "$Scripts\stopcount.py" check $RunDir @profileArgs
    if ($LASTEXITCODE -ne 0) { throw "start authorization failed ($why), so nothing was started" }
    if (Test-Path $EmergencyMark) { throw "an emergency stop is in force ($EmergencyMark), so nothing was started" }
}
# (Start-Process joins its arguments with spaces and quotes none of them: the two paths, and what
# of QEMU's holds a space, are quoted here, so a folder with a space in its name stays one argument.)
$qemuArgs = @($qemuArgs | ForEach-Object { if ($_ -match ' ') { "`"$_`"" } else { $_ } })
$s = Start-Process -FilePath $VmPython -WindowStyle Hidden -PassThru `
        -ArgumentList (@('-I', "`"$Scripts\supervise.py`"", "`"$VmRoot`"") + $flags + $qemuArgs)
Write-Output "started under supervise.py (pid $($s.Id), accel $Accel, QEMU at $qemuLabel integrity); waiting for ssh..."

$up = $false
while (((Get-Date) - $started).TotalSeconds -lt $WaitSeconds) {
    if ($s.HasExited) { throw "the machine stopped: $(Get-Content "$LogDir\qemu-stderr.log" -Tail 5)" }
    # (as the account the tunnel logs in as: the harness's own one, when the life has it)
    $ready = Invoke-Guest -Detailed 'echo up' $TunnelUser
    if ($ready.Cleanup) { throw $ready.Cleanup }
    if ($ready.Status -eq 'ok' -and $ready.Text -ceq 'up') { $up = $true; break }
    Start-Sleep -Seconds 2
}
if (-not $up) { throw "ssh did not answer within $WaitSeconds seconds (the machine is still running; stop.ps1 stops it)" }
Write-Output ("ssh answered after {0:N0} seconds" -f ((Get-Date) - $started).TotalSeconds)

# Say what is true about the model's way out, after checking it. What the machine answers says only
# whether something listens on port 3128 inside, never which program: the tunnel is the one found
# on this PC.
$look = "ss -Htln 'sport = :3128'"
if ($Internet) {
    $deadline = (Get-Date).AddSeconds(60)
    $tunnel = @()
    while ((Get-Date) -lt $deadline) {
        $tunnel = @(Get-VmLeftovers | Where-Object { $_.Role -eq 'tunnel' })
        if ($tunnel -and (Invoke-Guest $look $TunnelUser)) { break }
        Start-Sleep 2
    }
    if ($tunnel -and (Invoke-Guest $look $TunnelUser)) {
        Write-Output ("internet: the egress proxy's ssh tunnel runs (process $(($tunnel | ForEach-Object { $_.ProcessId }) -join ', ')), " +
                      "and port 3128 inside is listened on")
        $on = $false
        try { $on = (Get-Content -Raw "$VmRoot\internet.json" | ConvertFrom-Json).on } catch { }
        if ($on -isnot [bool] -or -not $on) { Write-Output "The internet of this run is switched off: the proxy lets nothing out." }
    }
    else { Write-Output "WARNING: -Internet was asked for, but the tunnel and listener were not confirmed together; see $LogDir\egress-stderr.log" }
} else {
    # Keep confirmed stop evidence even when another identity is uncertain.
    $inventory = @(Get-VmLeftovers -IncludeUnknown)
    $unknown = @($inventory | Where-Object Role -eq 'unverified' | ForEach-Object ProcessId)
    if ($unknown) {
        # Any Python or ssh on this PC that is just closing is listed without its program and
        # command line. Look once more: it counts while that very process still cannot be told.
        Start-Sleep -Seconds 1
        $inventory = @($inventory | Where-Object Role -ne 'unverified') +
                     @(Get-VmLeftovers -IncludeUnknown |
                       Where-Object { $_.Role -ne 'unverified' -or $unknown -contains $_.ProcessId })
    }
    $proxies = @($inventory | Where-Object { 'proxy', 'tunnel' -contains $_.Role })
    if (-not $proxies) { $inside = Invoke-Guest -Detailed $look $TunnelUser }
    if ($proxies -or $inside.HasOutput) {
        try { & "$PSScriptRoot\stop.ps1" | Out-Null }
        finally {
            if (-not $proxies -and $inside.Cleanup) { Write-Output "WARNING: $($inside.Cleanup)" }
        }
        if ($proxies) { throw "an egress proxy or tunnel was found on this PC although no way out was asked for; a stop was requested" }
        if ($inside.Status -ne 'ok' -or -not $inside.Text) {
            throw "the port 3128 check was incomplete but returned output; a stop was requested"
        }
        throw "the guest reported a listener on port 3128 although no way out was asked for; a stop was requested"
    }
    if ($inside.Cleanup) { throw "Port 3128 inside was not confirmed. $($inside.Cleanup)" }
    if ($inventory.Role -contains 'unverified') {
        throw "Offline startup was not confirmed. A host process could not be identified."
    }
    if ($inside.Status -ne 'ok') {
        Write-Output "WARNING: no egress proxy or tunnel found on the host. Port 3128 inside was not confirmed ($($inside.Status))."
        return
    }
    Write-Output "no internet: checked (no egress proxy or tunnel on the host, nothing on port 3128 inside)"
}
