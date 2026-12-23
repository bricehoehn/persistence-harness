# Whose disk is in the machine, for the scripts that open it (after config.ps1). Only looks. The
# rules and the moves are harness\run_disks.py's. A machine folder without disks\ and without the
# mark one-disk-per-run.txt has one disk for one run, and nothing is asked.

function Get-StartedLife {
    # The run of the start under way (written under the start lock), or nothing.
    try { return [string]([IO.File]::ReadAllText("$RunDir\start-authorized.json") | ConvertFrom-Json).life_folder }
    catch { return '' }
}

function Assert-DiskOwner([string]$Life) {
    $kept = "$VmRoot\disks"
    if (-not (Test-Path -LiteralPath $kept) -and -not (Test-Path -LiteralPath "$VmRoot\one-disk-per-run.txt")) { return }
    $owner = ''
    try {
        $record = [IO.File]::ReadAllText("$kept\owners.json") | ConvertFrom-Json
        $id = [string]$record.slot
        # At rest and in the machine at once, or in neither: not known whose the one in it is.
        if ($id -cmatch '\A[0-9a-f]{32}\z' -and (Test-Path -LiteralPath $Disk -PathType Leaf) -and
            -not (Test-Path -LiteralPath "$kept\$id.qcow2")) {
            $owner = [string]$record.runs.$id.life
            # The folder must hold the run's own id too: it may have been exchanged or used again.
            if ([IO.File]::ReadAllText("$owner\machine-disk-id.txt").Trim() -cne $id) { $owner = '' }
        }
    } catch { $owner = '' }
    if (-not $owner) { throw 'It is not known whose disk is in the machine, so it was left alone.' }
    if (-not $Life) { throw "The disk in the machine is that of the run in $owner. Give -ForLife with that folder to use it." }
    if (-not (Test-SamePath $Life $owner)) {
        throw "The disk in the machine is that of the run in $owner, not of the one in $Life, so it was left alone."
    }
}
