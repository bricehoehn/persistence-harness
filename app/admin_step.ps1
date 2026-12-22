<#
The application's one administrator step. Setup raises Windows' question once, for only what
is missing, and this does only these four things:

    -Runtime <full path of vc_redist.x64.exe>   Microsoft's Visual C++ runtime
    -Hypervisor                                 Windows' "Windows Hypervisor Platform" feature
    -OpenSsh                                    Windows' own OpenSSH client
    -Walls <full path of vm\walls.ps1> -WallsSha256 <hash> -Group <rule group>
           -Machine <machine folder> -Qemu <qemu-... folder name> [-HomeAddress <IPv4>]
                                                the firewall rules around the model's machine

Everything it is given is checked here again, inside the elevated process, before anything is
done. What it runs is first copied to a new folder that only administrators can change, and
checked there. It never restarts the PC.

-WhatIf only says in plain words what would be done (no administrator needed, nothing changed).

Exit code: 0 done. Otherwise a sum of 1 runtime, 2 hypervisor, 4 OpenSSH, 8 firewall rules
(failed) and 64 (Windows asks for a restart). 100: something given was refused, nothing was
changed. 102: not an administrator, nothing was changed.
#>
[CmdletBinding(PositionalBinding=$false, SupportsShouldProcess=$true)]
param(
    [string]$Runtime,
    [switch]$Hypervisor,
    [switch]$OpenSsh,
    [string]$Walls,
    [string]$WallsSha256,
    [string]$Group,
    [string]$Machine,
    [string]$Qemu,
    [string]$HomeAddress
)
$ErrorActionPreference = 'Stop'
# Load Windows' own modules only, never one from a user's folder.
$env:PSModulePath = [Environment]::SystemDirectory + '\WindowsPowerShell\v1.0\Modules'
# The same lowest version as parts.json names (a test keeps them alike).
$lowestRuntime = [version]'14.44'

function Stop-Refused([string]$Why) {
    Write-Output "Nothing was changed. $Why"
    exit 100
}
function Test-GivenFile([string]$Path, [string]$Name) {
    $Path -match '^[A-Za-z]:\\[^"*?<>|]+\z' -and $Path -notmatch '\\\.\.(\\|\z)' -and
        [IO.Path]::GetFileName($Path) -eq $Name -and (Test-Path -LiteralPath $Path -PathType Leaf)
}
function Get-RuntimeProblem([string]$Path) {
    $signed = Get-AuthenticodeSignature -LiteralPath $Path
    if ("$($signed.Status)" -ne 'Valid') { return 'its signature is not valid' }
    $signer = $signed.SignerCertificate.GetNameInfo('SimpleName', $false)
    if ($signer -ne 'Microsoft Corporation') { return 'it is not signed by Microsoft Corporation' }
    $info = (Get-Item -LiteralPath $Path).VersionInfo
    if ($info.ProductName -notmatch '^Microsoft Visual C\+\+ .*Redistributable \(x64\)') {
        return 'it is not the Visual C++ runtime'
    }
    if ((New-Object Version $info.FileMajorPart, $info.FileMinorPart) -lt $lowestRuntime) {
        return "it is older than version $lowestRuntime"
    }
}
function Get-Hash256([string]$Path) {
    $sha = [Security.Cryptography.SHA256]::Create()
    -join ($sha.ComputeHash([IO.File]::ReadAllBytes($Path)) | ForEach-Object { $_.ToString('x2') })
}

# ---- everything given is checked before anything is done
$wallsAsked = [bool]($Walls -or $WallsSha256 -or $Group -or $Machine -or $Qemu -or $HomeAddress)
if (-not ($Runtime -or $Hypervisor -or $OpenSsh -or $wallsAsked)) { Stop-Refused 'Nothing was asked for.' }
if ($Runtime) {
    if (-not (Test-GivenFile $Runtime 'vc_redist.x64.exe')) { Stop-Refused 'The runtime installer is not where it was said to be.' }
    $problem = Get-RuntimeProblem $Runtime
    if ($problem) { Stop-Refused "The runtime installer is refused: $problem." }
}
if ($wallsAsked) {
    if ($Group -notmatch '^[A-Za-z0-9][A-Za-z0-9 ._-]{2,60}\z' -or $Group -like 'his-vm*') { Stop-Refused 'The name of the rule group is not usable.' }
    if ($Machine -notmatch '^[A-Za-z]:\\[^"*?\[\]`$%/<>|]+\z' -or $Machine -match '\\\.\.(\\|\z)') { Stop-Refused 'The machine folder is not a full plain path.' }
    if ($Qemu -notmatch '^qemu-[A-Za-z0-9._-]+\z') { Stop-Refused 'The QEMU folder name is not usable.' }
    if ($HomeAddress -and $HomeAddress -notmatch '^([0-9]{1,3}\.){3}[0-9]{1,3}\z') { Stop-Refused 'The home address is not an IPv4 address.' }
    if ($HomeAddress) { try { [void][ipaddress]$HomeAddress } catch { Stop-Refused 'The home address is not an IPv4 address.' } }
    $Machine = $Machine.TrimEnd('\')
    foreach ($file in "$Qemu\qemu-system-x86_64.exe", "$Qemu\qemu-system-x86_64w.exe", 'egress-python\python.exe') {
        if (-not (Test-Path -LiteralPath "$Machine\$file" -PathType Leaf)) { Stop-Refused "The machine folder lacks $file." }
    }
    if (-not (Test-GivenFile $Walls 'walls.ps1') -or (Get-Hash256 $Walls) -ne $WallsSha256) { Stop-Refused 'The firewall script is not the expected one.' }
}

# ---- said before it is done
Write-Output 'With one administrator approval, and nothing else, this will:'
if ($Runtime) { Write-Output "- install Microsoft's Visual C++ runtime, which the model engine needs." }
if ($Hypervisor) { Write-Output "- turn on the Windows feature 'Windows Hypervisor Platform', which the model's machine needs." }
if ($OpenSsh) { Write-Output "- add Windows' own OpenSSH client, which the application uses to reach the model's machine." }
if ($wallsAsked) {
    Write-Output "- add six firewall rules in the group '$Group' as a second wall around the model's machine. They block connections for the programs in $Machine only."
    if (-not $HomeAddress) { Write-Output "  These rules do not cover your home's public internet address. The machine's own proxy refuses it." }
}
if ($Hypervisor -or $OpenSsh -or $Runtime) { Write-Output 'Windows may then ask for a restart. The PC is not restarted by itself.' }
if ($WhatIfPreference) { exit 0 }

$principal = [Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()
$elevated = $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $elevated) { Write-Output 'An administrator is needed. Nothing was changed.'; exit 102 }

$stageRoot = [Environment]::GetFolderPath('Windows') + '\Temp'
$stageRights = 'D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)'
$stage = "$stageRoot\app-admin-step-" + [guid]::NewGuid().ToString('N')
$security = New-Object Security.AccessControl.DirectorySecurity
$security.SetSecurityDescriptorSddlForm($stageRights)
[void][IO.Directory]::CreateDirectory($stage, $security)
$failed = 0
$restart = $false
try {
    if ($Runtime) {
        try {
            $copy = "$stage\vc_redist.x64.exe"
            Copy-Item -LiteralPath $Runtime -Destination $copy
            $problem = Get-RuntimeProblem $copy
            if ($problem) { throw "the installer was refused: $problem" }
            $done = Start-Process -FilePath $copy -ArgumentList '/install', '/quiet', '/norestart' -Wait -PassThru
            if ($done.ExitCode -eq 3010) { $restart = $true }
            elseif ($done.ExitCode -notin 0, 1638) { throw "its installer ended with $($done.ExitCode)" }
            Write-Output 'The Visual C++ runtime is installed.'
        } catch { $failed = $failed -bor 1; Write-Output "The Visual C++ runtime was not installed: $($_.Exception.Message)" }
    }
    if ($Hypervisor) {
        try {
            $done = Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform -All -NoRestart
            if ($done.RestartNeeded) { $restart = $true }
            Write-Output 'Windows Hypervisor Platform is turned on.'
        } catch { $failed = $failed -bor 2; Write-Output "Windows Hypervisor Platform was not turned on: $($_.Exception.Message)" }
    }
    if ($OpenSsh) {
        try {
            $done = Add-WindowsCapability -Online -Name 'OpenSSH.Client~~~~0.0.1.0'
            if ($done.RestartNeeded) { $restart = $true }
            Write-Output 'The OpenSSH client is added.'
        } catch { $failed = $failed -bor 4; Write-Output "The OpenSSH client was not added: $($_.Exception.Message)" }
    }
    if ($wallsAsked) {
        try {
            $copy = "$stage\walls.ps1"
            Copy-Item -LiteralPath $Walls -Destination $copy
            if ((Get-Hash256 $copy) -ne $WallsSha256) { throw 'the firewall script changed' }
            $line = "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$copy`" -Group `"$Group`" -Machine `"$Machine`" -Qemu $Qemu"
            if ($HomeAddress) { $line += " -HomeAddress $HomeAddress" }
            $shell = [Environment]::SystemDirectory + '\WindowsPowerShell\v1.0\powershell.exe'
            $done = Start-Process -FilePath $shell -ArgumentList $line -Wait -PassThru -NoNewWindow
            if ($done.ExitCode -ne 0) { throw "the firewall script ended with $($done.ExitCode)" }
            Write-Output 'The firewall rules are in place.'
        } catch { $failed = $failed -bor 8; Write-Output "The firewall rules were not set: $($_.Exception.Message)" }
    }
} finally {
    Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue
}
if ($restart) { $failed = $failed -bor 64 }
exit $failed
