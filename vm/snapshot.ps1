<#
Take, list or delete snapshots of the model's disk. Snapshots are kept inside the disk
image itself (qcow2 internal snapshots), so they need no extra files and take
room only for what changes afterwards.

    snapshot.ps1 -Name before-first-life      take one (the machine must be stopped)
    snapshot.ps1 -List                        list them
    snapshot.ps1 -Delete -Name old-one        delete one

The machine must be stopped: a disk snapshot taken while the guest is writing
would be like pulling the plug at that moment. Run stop.ps1 first, then
start.ps1 afterwards. Where every run has a disk of its own, -ForLife <run's folder> says whose
disk is meant, and any other disk in the machine is refused. (A snapshot with the running memory, QEMU's savevm, is
also possible but was not made the default; see README.txt.) -Second: the disk of this copy's
second machine (config.ps1).
#>
param([string]$Name, [switch]$List, [switch]$Delete, [switch]$Exact, [string]$ForLife, [switch]$Second)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
. "$PSScriptRoot\disks.ps1"
Assert-DiskOwner $ForLife

if ($List) { & $QemuImg snapshot -l $Disk; exit $LASTEXITCODE }
if (-not $Name) { throw 'give -Name (letters, digits, - and _), or -List' }
if ($Name -notmatch '^[A-Za-z0-9_-]+$') { throw "use only letters, digits, - and _ in the name" }
# Any process of the machine (config.ps1, Get-VmLeftovers), not QEMU alone: between two
# QEMU runs after a guest reboot only its supervisor runs, about to open the disk again.
if (@(Get-VmLeftovers)) { throw 'the machine is running (a process of it runs): run stop.ps1 first' }

Assert-DiskOwner $ForLife  # (once more: a start may have changed the disk meanwhile)
if ($Delete) {
    & $QemuImg snapshot -d $Name $Disk
    if ($LASTEXITCODE -ne 0) { throw "qemu-img could not delete snapshot $Name" }
    Write-Output "snapshot $Name deleted"
} else {
    # (-Exact: the page's checkpoints, whose name is never used twice and is kept in their record)
    $stamped = if ($Exact) { $Name } else { "{0}_{1:yyyyMMdd-HHmmss}" -f $Name, (Get-Date) }
    & $QemuImg snapshot -c $stamped $Disk
    if ($LASTEXITCODE -ne 0) { throw "qemu-img could not take the snapshot" }
    Write-Output "snapshot $stamped taken"
}
