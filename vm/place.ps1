# Where the machine, its port and the programs are, for the machine's own scripts (config.ps1) and
# for the emergency stop's fallback. The same rules as harness\place.py, which says them, checked
# against the same examples (tests\place_cases.py). It needs nothing of the harness and no Python.

function Read-PlaceLines([string]$Path, [string]$What) {
    try { $raw = [IO.File]::ReadAllBytes($Path); $text = [Text.UTF8Encoding]::new($false, $true).GetString($raw) }
    catch { throw "$What is missing or could not be read" }
    if ($raw.Length -gt 65536) { throw "$What is too large" }
    foreach ($line in $text.Split([char]10)) {
        if ($line.EndsWith("`r", [StringComparison]::Ordinal)) { $line = $line.Substring(0, $line.Length - 1) }
        if ($line -and $line[0] -cne '#') { $line }
    }
}

function Test-PlacePath([string]$Path) {
    $part = '[^\\/:*?"<>|\x00-\x1f]*[^\\/:*?"<>|\x00-\x1f. ]'
    return $Path -cmatch "\A[A-Za-z]:(?:\\$part)+\z"
}

function Test-PlaceValue([string]$Name, [string]$Value) {
    if ($Name -ceq 'ssh port') { return $Value -cmatch '\A[1-9][0-9]{0,4}\z' -and [int]$Value -le 65535 }
    if ($Name -ceq 'machine name') { return $Value -cmatch '\A[A-Za-z0-9][A-Za-z0-9_-]{0,63}\z' }
    if ($Name -ceq 'machine' -and ($Value -cnotmatch '\A[ -~]*\z' -or $Value -match '[%,]')) {
        return $false
    }
    return Test-PlacePath $Value
}

function Test-FolderLink([string]$Path) {
    # Whether a folder is a link to another one. A folder that is not there is none.
    try { return [bool]([IO.File]::GetAttributes($Path) -band [IO.FileAttributes]::ReparsePoint) }
    catch [IO.FileNotFoundException], [IO.DirectoryNotFoundException] { return $false }
    catch { return $true }
}

function Read-Place([string]$Folder, [switch]$Second) {
    # The place file of the copy in $Folder, by name. Throws when it cannot be used. With -Second
    # the file beside it that names the copy's second machine: always the folder machine-2 beside
    # the first one's, with a port of its own, and neither a link (harness\place.py, second).
    $lines = @(Read-PlaceLines "$Folder\place-pointer.txt" 'place-pointer.txt')
    $line = if ($lines.Count -eq 1) { [string]$lines[0] } else { '' }
    $whole = $line
    if ($line.StartsWith('%LOCALAPPDATA%\', [StringComparison]::Ordinal)) { $whole = $env:LOCALAPPDATA + $line.Substring(14) }
    elseif ($line.StartsWith('.\', [StringComparison]::Ordinal)) { $whole = $Folder + $line.Substring(1) }
    if ($line -cmatch '[^\x00-\x7f]' -or -not (Test-PlacePath $whole)) { throw 'place-pointer.txt does not name one file' }
    if ($Second) { $whole = (Split-Path $whole -Parent) + '\place-2.txt' }
    $needed = @('machine', 'ssh port', 'engine', 'model', 'embedding')
    $known = $needed + @('machine name', 'vision', 'lora', 'runs', 'backups')
    $values = @{}
    foreach ($line in @(Read-PlaceLines $whole 'the place file')) {
        $at = $line.IndexOf('=')
        $name = if ($at -gt 0) { $line.Substring(0, $at) } else { '' }
        # (By bytes: PowerShell's own comparison leaves signs without a width out.)
        if ([Array]::IndexOf($known, $name) -lt 0 -or $values.ContainsKey($name)) { throw 'the place file has a line that could not be read' }
        $value = $line.Substring($at + 1)
        if ($value -and -not (Test-PlaceValue $name $value)) { throw "`"$name`" in the place file could not be read" }
        $values[$name] = $value
    }
    foreach ($name in $needed) { if (-not $values.ContainsKey($name)) { throw 'a line of the place file is missing' } }
    if ([bool]$values['machine'] -ne [bool]$values['ssh port']) { throw 'the place file names a machine without its port, or the reverse' }
    if (-not $values['machine name']) { $values['machine name'] = 'his-machine' }
    $values['folder'] = Split-Path $whole -Parent
    if ($Second) {
        $first = Read-Place $Folder
        if (-not $first['machine'] -or $values['machine'] -ine ((Split-Path $first['machine'] -Parent).TrimEnd('\') + '\machine-2')) {
            throw 'place-2.txt does not name the folder machine-2 beside the first machine'
        }
        if ($values['machine'] -ieq $first['machine'] -or $values['ssh port'] -eq $first['ssh port']) {
            throw 'place-2.txt names the folder or the port of the first machine'
        }
        if ((Test-FolderLink $values['machine']) -or (Test-FolderLink $first['machine'])) {
            throw 'the folder of a machine is a link to another one'
        }
    }
    return $values
}

function Get-PlacedMachine($Place) {
    if (-not $Place['machine']) { throw 'the place file names no machine' }
    return $Place['machine']
}
