# Offline check of the packaged Windows updater. No installation or network access.
param([Parameter(Mandatory)][string]$VersionFolder)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$product = Get-Content -LiteralPath "$root\app\product.json" -Raw -Encoding UTF8 | ConvertFrom-Json
$revision = git -C $root rev-parse HEAD
if ($LASTEXITCODE -or (Get-Content -LiteralPath "$VersionFolder\BUILD.txt") -cnotcontains "source $revision") {
    throw 'The Windows package is from another revision.'
}
$assembly = [Reflection.Assembly]::Load([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath "$VersionFolder\Host.exe").Path))
$compiled = $assembly.GetType('Product', $true)
foreach ($field in @{Version=$product.version; UpdateAddress=$product.update_address; Id=$product.id; UpdateKey=$product.update_keys[0]}.GetEnumerator()) {
    if ($compiled.GetField($field.Key).GetRawConstantValue() -cne $field.Value) {
        throw "Packaged $($field.Key) differs from product.json."
    }
}
$read = $assembly.GetType('Offer', $true).GetMethod('Read')
$base = $product.address + '/releases/download/'
$now = [DateTime]::UtcNow
$v = [Version]$product.version
$next = "$($v.Major).$($v.Minor).$($v.Build + 1)"
$record = @{
    id=$product.id; file='Test-setup.exe'; follows='1.0.0'; size=1; sha256=('0' * 64)
    notes='Offline check'; ends=$now.AddDays(1).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
}
# Use a throwaway signing pair in memory. Never access the publisher's private key.
$rsa = [Security.Cryptography.RSACng]::new(3072)
try {
    $keys = [string[]]@([Convert]::ToBase64String($rsa.ExportParameters($false).Modulus))
    function Read-TestOffer([string]$current, [string]$available) {
        $record.version = $available
        $record.address = $base + 'v' + $available + '/' + $record.file
        $text = [Text.Encoding]::UTF8.GetBytes(($record | ConvertTo-Json -Compress))
        $sig = $rsa.SignData($text, [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)
        $read.Invoke($null, @($text, $sig, $keys, $base, $product.id, $current, $now))
    }
    if ((Read-TestOffer '1.2.1' $product.version).Version -ne $product.version) { throw 'Upgrade not offered' }
    if ($null -ne (Read-TestOffer $product.version $product.version)) { throw 'Same version offered' }
    if ($null -ne (Read-TestOffer $next $product.version)) { throw 'Older version offered' }
    if ((Read-TestOffer $product.version $next).Version -ne $next) { throw 'Next update not offered' }
    "Windows $v matches $revision. Upgrade, current version, downgrade and future version checks passed."
}
finally { $rsa.Dispose() }
