# The packaged Host.exe itself (Update.cs) reads what the Mac signed; a changed text and another key are refused.
param([Parameter(Mandatory)][string]$Version, [Parameter(Mandatory)][string]$Mac)
$ErrorActionPreference = 'Stop'
$root = Split-Path (Split-Path $PSScriptRoot)
$product = Get-Content "$root\app\release\fork-product.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath "$Version\Host.exe").Path))
$built = $assembly.GetType('Product', $true)
foreach ($field in @{Name=$product.name; Id=$product.id; Version=$product.version; UpdateAddress=$product.update_address; UpdateKey=$product.update_keys[0]; SecondUpdateKey=''}.GetEnumerator()) {
    if ($built.GetField($field.Key).GetRawConstantValue() -cne $field.Value) { throw "Host.exe has another $($field.Key)" }
}
$hex = ([IO.File]::ReadAllText("$Mac\modulus.txt").Trim() -replace '^Modulus=')
$bytes = [byte[]](0..($hex.Length / 2 - 1) | ForEach-Object { [Convert]::ToByte($hex.Substring(2 * $_, 2), 16) })
$key = [string[]]@([Convert]::ToBase64String($bytes))
$text = [IO.File]::ReadAllBytes("$Mac\update.json")
$signature = [Convert]::FromBase64String([IO.File]::ReadAllText("$Mac\update.json.sig"))
$read = $assembly.GetType('Offer', $true).GetMethod('Read')
$from = $product.address + '/releases/download/'
$offer = $read.Invoke($null, @($text, $signature, $key, $from, $product.id, '1.0.0', [DateTime]::UtcNow))
if ($offer.Version -cne $product.version) { throw 'the update signed on the Mac is not offered' }
"ok    Host.exe takes what was signed on the Mac: $($offer.Version), $($offer.File)"
function Refused([string]$What, $Text, $Keys) {
    try { $null = $read.Invoke($null, @($Text, $signature, $Keys, $from, $product.id, '1.0.0', [DateTime]::UtcNow)) }
    catch { if ("$($_.Exception)" -match "not the maker's") { return "ok    refused: $What" }; throw }
    throw "taken: $What"
}
$changed = [byte[]]$text.Clone(); $changed[$changed.Length - 5] = $changed[$changed.Length - 5] -bxor 1
Refused 'a changed text' $changed $key
Refused 'the same with the real key of the fork, which did not sign it' $text ([string[]]@($product.update_keys[0]))
