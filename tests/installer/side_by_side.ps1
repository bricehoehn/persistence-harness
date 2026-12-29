# Installs the original's installer and the fork's one after the other on an empty Windows machine and proves
# that neither touches the other. For a throwaway machine only (GitHub's), never for a PC with a real installation.
param([Parameter(Mandatory)][string]$Original, [Parameter(Mandatory)][string]$Fork)
$ErrorActionPreference = 'Stop'
if ($env:GITHUB_ACTIONS -ne 'true') { throw 'This is only for a throwaway machine at GitHub.' }
$A = 'Persistence Harness'; $B = 'Luda Persistence Harness'
$programs = "$env:LOCALAPPDATA\Programs"; $menu = [Environment]::GetFolderPath('Programs')
$keys = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall'
$failed = 0
function Check([string]$What, [bool]$Good) { if ($Good) { "ok    $What" } else { "FAIL  $What"; $script:failed++ } }
function Marks([string]$Folder) {
    (Get-ChildItem -LiteralPath $Folder -Recurse -File -Force | Sort-Object FullName | ForEach-Object { "$($_.FullName) $($_.Length) $((Get-FileHash -LiteralPath $_.FullName).Hash)" }) -join "`n"
}
function Setup([string]$File, [string]$Log) {
    $done = Start-Process -FilePath $File -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', "/LOG=$env:RUNNER_TEMP\$Log.log" -PassThru -Wait
    if ($done.ExitCode) { Get-Content "$env:RUNNER_TEMP\$Log.log" -Tail 40 | Out-Host }
    $done.ExitCode
}

# The original, with a made-up run in its data folder.
Check 'the original installs' ((Setup $Original 'original') -eq 0)
New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\$A\storage\runs\made-up\data" | Out-Null
Set-Content "$env:LOCALAPPDATA\$A\storage\runs\made-up\data\words.txt" 'a run of the original'
$programA = Marks "$programs\$A"; $dataA = Marks "$env:LOCALAPPDATA\$A"
$keyA = (Get-ItemProperty "$keys\PersistenceHarness_is1" | Out-String)

# The fork beside it.
Check 'the fork installs beside it' ((Setup $Fork 'fork') -eq 0)
Check 'the fork has its own program folder' (Test-Path "$programs\$B\$B.exe")
Check 'the fork has its own data folder' (Test-Path "$env:LOCALAPPDATA\$B")
Check 'the fork has its own entry in the list of programs' (Test-Path "$keys\LudaPersistenceHarness_is1")
Check 'the fork has its own shortcuts' ((Test-Path "$menu\$B.lnk") -and (Test-Path "$menu\$B - Emergency stop.lnk"))
Check 'the program files of the original are unchanged' ((Marks "$programs\$A") -ceq $programA)
Check 'the data of the original is unchanged' ((Marks "$env:LOCALAPPDATA\$A") -ceq $dataA)
Check 'the entry of the original is unchanged' ((Get-ItemProperty "$keys\PersistenceHarness_is1" | Out-String) -ceq $keyA)
Check 'the fork points to its own data folder' ((Get-Content (Get-ChildItem "$programs\$B\app-*\place-pointer.txt").FullName -Raw).Trim() -ceq "%LOCALAPPDATA%\$B\place.txt")

# The fork opens: its background host answers on this machine. Then it quits.
$version = @(Get-Content "$programs\$B\current.txt")[0].Trim()
$folder = "$programs\$B\$version"
Start-Process "$programs\$B\$B.exe" -ArgumentList '--hidden'
$answer = $null
foreach ($n in 1..60) {
    Start-Sleep 2
    $file = Get-ChildItem "$env:LOCALAPPDATA\$B\host" -Filter *.json -ErrorAction SilentlyContinue | Where-Object { (Get-Content $_.FullName -Raw) -match '"address"' } | Select-Object -First 1
    if (-not $file) { continue }
    $address = (Get-Content $file.FullName -Raw | ConvertFrom-Json).address
    try { $answer = Invoke-WebRequest $address -UseBasicParsing -TimeoutSec 5; break } catch { if ($_.Exception.Response) { $answer = $_.Exception.Response; break } }
}
Check "the fork's page answers" ($null -ne $answer)
if ($null -eq $answer) { Get-ChildItem "$env:LOCALAPPDATA\$B" -Recurse -File | Select-Object -First 40 FullName, Length | Out-Host; Get-ChildItem "$env:LOCALAPPDATA\$B\logs" -File -ErrorAction SilentlyContinue | ForEach-Object { $_.Name; Get-Content $_.FullName -Tail 30 } | Out-Host }
Push-Location $folder
$hours = & "$folder\.venv\Scripts\python.exe" -B -c "from pathlib import Path; from app import night_mode; print(night_mode.hours(Path('.')))"
Pop-Location
Check "night mode is in it ($hours)" ($hours -eq '01:00 to 06:00')
$quit = Start-Process "$folder\Host.exe" -ArgumentList '--quit' -PassThru -Wait -WorkingDirectory $folder
Check "the fork quits when asked (code $($quit.ExitCode))" ($quit.ExitCode -eq 0)
Check 'the data of the original is still unchanged' ((Marks "$env:LOCALAPPDATA\$A") -ceq $dataA)

# The same installer again, as an update would do it, then the fork is removed. The original stays.
Set-Content "$env:LOCALAPPDATA\$B\mine.txt" 'kept'
Check 'the fork installs over itself' ((Setup $Fork 'fork-again') -eq 0)
Check 'its data stays when it is installed again' (Test-Path "$env:LOCALAPPDATA\$B\mine.txt")
$gone = Start-Process "$programs\$B\unins000.exe" -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART' -PassThru -Wait
Check "the fork uninstalls (code $($gone.ExitCode))" ($gone.ExitCode -eq 0)
foreach ($n in 1..15) { if (Test-Path "$programs\$B\$version") { Start-Sleep 1 } }
Check 'its program files are gone' (-not (Test-Path "$programs\$B\$version"))
Check 'its data stays after uninstalling' (Test-Path "$env:LOCALAPPDATA\$B\mine.txt")
Check 'the program files of the original are still unchanged' ((Marks "$programs\$A") -ceq $programA)
Check 'the data of the original is the same to the end' ((Marks "$env:LOCALAPPDATA\$A") -ceq $dataA)
"$failed failed"
exit [int]($failed -gt 0)
