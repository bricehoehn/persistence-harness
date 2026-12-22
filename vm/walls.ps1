<#
The application's firewall rules for the model's machine: a SECOND wall. The machine is
closed off without them (QEMU's restrict=on, and egress_proxy.py, which refuses every
private address and port 25). With them Windows itself refuses the same, so a fault in one
of these two does not open the home network. Same six rules as owner-step.ps1, which is the
owner's own and stays as it is.

    powershell -NoProfile -ExecutionPolicy Bypass -File <full path>\walls.ps1
        -Group <the application's rule group> -Machine <machine folder>
        -Qemu <its qemu-... folder's name>      set the rules (again after a new QEMU)
        -Remove                                 or take them away
        -WhatIf                                 only say what would be done (no administrator)

Needs an administrator, except with -WhatIf. Every rule names one program file of this
machine folder; nothing else on the PC is affected. Only rules of this group that name a
program in this machine folder are ever removed, so another Windows user's stay. New rules
are in place and confirmed before earlier ones go, and a failed set takes back only its own.
Nothing is asked of the internet. -HomeAddress <IPv4> adds the home's public address, if the
caller knows it, to what the proxy may never reach (the proxy itself always looks it up).
Exit code 0: done and confirmed. Anything else: not done; the text says what is in place.

Windows Firewall may not filter 127.0.0.1 at all; that wall is QEMU's and the proxy's.
#>
[CmdletBinding(PositionalBinding=$false, SupportsShouldProcess=$true, DefaultParameterSetName='Set')]
param(
    [Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z0-9][A-Za-z0-9 ._-]{2,60}\z')]
    [ValidateScript({ $_ -notlike 'his-vm*' })][string]$Group,
    [Parameter(Mandatory=$true)][ValidatePattern('^[A-Za-z]:\\[^"*?\[\]`$%/]+\z')][string]$Machine,
    [Parameter(Mandatory=$true, ParameterSetName='Set')][ValidatePattern('^qemu-[A-Za-z0-9._-]+\z')][string]$Qemu,
    [Parameter(ParameterSetName='Set')][ValidatePattern('^([0-9]{1,3}\.){3}[0-9]{1,3}\z')][string]$HomeAddress,
    [Parameter(Mandatory=$true, ParameterSetName='Remove')][switch]$Remove
)
$ErrorActionPreference = 'Stop'
# As administrator, load Windows' own firewall commands only, never a module from a user's folder.
$env:PSModulePath = [Environment]::SystemDirectory + '\WindowsPowerShell\v1.0\Modules'
$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
$elevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $elevated -and -not $WhatIfPreference) { throw 'An administrator is needed. Nothing was changed.' }

$root = [IO.Path]::GetFullPath($Machine).TrimEnd('\') + '\'
function Get-Walls {
    # This machine folder's rules of the group. Unreadable rules are an error, never "none".
    @(Get-NetFirewallRule -PolicyStore PersistentStore | Where-Object { $_.Group -eq $Group } | Where-Object {
        $program = ($_ | Get-NetFirewallApplicationFilter).Program
        "$program".StartsWith($root, [StringComparison]::OrdinalIgnoreCase)
    })
}
function Remove-Walls($Rules) {
    foreach ($rule in $Rules) {
        if ($PSCmdlet.ShouldProcess($rule.DisplayName, 'remove firewall rule')) { $rule | Remove-NetFirewallRule }
    }
}

$earlier = Get-Walls
if ($Remove) {
    Remove-Walls $earlier
    if (-not $WhatIfPreference) {
        $left = Get-Walls
        if ($left) { throw "$($left.Count) rules of '$Group' are still there." }
        Write-Output "Rules removed: $($earlier.Count)."
    }
    exit 0
}

$qemuExe, $qemuW = "$root$Qemu\qemu-system-x86_64.exe", "$root$Qemu\qemu-system-x86_64w.exe"
$egress = "${root}egress-python\python.exe"
foreach ($file in $qemuExe, $qemuW, $egress) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) { throw "Missing: $file. Nothing was changed." }
}
# Every remote address except this PC's own loopback (127.0.0.0/8 and ::1).
$notLoopback = @('0.0.0.0-126.255.255.255', '128.0.0.0-255.255.255.255',
                 '::2-ffff:ffff:ffff:ffff:ffff:ffff:ffff:ffff')
# Where the proxy must never connect. Windows Firewall refuses a rule that names ::1 or
# ff00::/8, so those two are missing here; the proxy refuses all IPv6 itself.
$never = @('0.0.0.0/8', '10.0.0.0/8', '25.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8',
           '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24', '192.168.0.0/16',
           '198.18.0.0/15', '224.0.0.0/4', '240.0.0.0/4', '255.255.255.255',
           '2000::/3', 'fc00::/7', 'fe80::/10')
if ($HomeAddress) { $never += ([ipaddress]$HomeAddress).ToString() }

$walls = @(
    @{ DisplayName = '1: QEMU makes no outbound connection'; Direction = 'Outbound'; Program = $qemuExe }
    @{ DisplayName = '2: QEMU accepts nothing from off this PC'; Direction = 'Inbound'; Program = $qemuExe
       RemoteAddress = $notLoopback }
    @{ DisplayName = '3: web proxy never reaches local or private addresses'; Direction = 'Outbound'
       Program = $egress; RemoteAddress = $never }
    @{ DisplayName = '4: web proxy never reaches port 25'; Direction = 'Outbound'; Program = $egress
       Protocol = 'TCP'; RemotePort = '25' }
    @{ DisplayName = '5: web proxy accepts nothing from off this PC'; Direction = 'Inbound'; Program = $egress
       RemoteAddress = $notLoopback }
    @{ DisplayName = '6: QEMU (no-console build) makes no outbound connection'; Direction = 'Outbound'
       Program = $qemuW }
)
$names = @()
try {
    foreach ($wall in $walls) {
        $wall.DisplayName = "$Group $($wall.DisplayName)"
        if (-not $PSCmdlet.ShouldProcess("$($wall.DisplayName) ($($wall.Program))", 'add firewall rule')) { continue }
        $names += "$Group $([guid]::NewGuid())"
        New-NetFirewallRule @wall -Name $names[-1] -Group $Group -PolicyStore PersistentStore -Profile Any `
            -Action Block -Enabled True | Out-Null
    }
    if (-not $WhatIfPreference) {
        # What Windows applies now, not only what was written.
        $active = @(Get-NetFirewallRule -PolicyStore ActiveStore | Where-Object { $names -contains $_.Name -and
            $_.Enabled -eq 'True' -and $_.Action -eq 'Block' -and $_.PrimaryStatus -eq 'OK' })
        if ($active.Count -ne $walls.Count) { throw "Windows applies $($active.Count) of $($walls.Count) rules." }
    }
} catch {
    $why = $_.Exception.Message
    foreach ($name in $names) { Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue }
    throw "The rules were not set: $why Earlier rules still there: $($earlier.Count)."
}
Remove-Walls $earlier
if (-not $WhatIfPreference) { Write-Output "Rules in place: $($walls.Count), confirmed. Earlier ones removed: $($earlier.Count)." }
exit 0
