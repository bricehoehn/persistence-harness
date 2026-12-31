<#
Put the model's disk back to a snapshot. Everything written to the disk after that
snapshot is lost (the model's files, the model's notes file, the model's journal copies on that disk;
never the archive, which is on the host). The model's next wake must say so plainly
(the owner says it).

    restore.ps1 -Name before-first-life_20261212-093000
    (snapshot.ps1 -List shows the names. Where every run has a disk of its own, -ForLife <run's
    folder> says whose disk is meant, and any other disk in the machine is refused)

The machine must be stopped. Before restoring, the current state is kept as a
snapshot of its own named pre-restore_<time>, so a restore can itself be undone.
-Second: the disk of this copy's second machine (config.ps1).
#>
param([Parameter(Mandatory)][string]$Name, [string]$ForLife, [switch]$Second)
$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\config.ps1"
. "$PSScriptRoot\disks.ps1"
Assert-DiskOwner $ForLife

# Any process of the machine (config.ps1, Get-VmLeftovers), not QEMU alone: between two
# QEMU runs after a guest reboot only its supervisor runs, about to open the disk again.
if (@(Get-VmLeftovers)) { throw 'the machine is running (a process of it runs): run stop.ps1 first' }
$names = (& $QemuImg snapshot -l $Disk) | Select-Object -Skip 2 | ForEach-Object { ($_ -split '\s+')[1] }
if ($names -notcontains $Name) { throw "no snapshot named $Name; snapshot.ps1 -List shows them" }

Assert-DiskOwner $ForLife  # (once more: a start may have changed the disk meanwhile)
$keep = "pre-restore_{0:yyyyMMdd-HHmmss}" -f (Get-Date)
& $QemuImg snapshot -c $keep $Disk
if ($LASTEXITCODE -ne 0) { throw "could not keep the current state; nothing was restored" }
Assert-DiskOwner $ForLife
& $QemuImg snapshot -a $Name $Disk
if ($LASTEXITCODE -ne 0) { throw "qemu-img could not restore $Name (the current state is kept as $keep)" }
Write-Output "disk restored to $Name (the state before is kept as $keep)"
