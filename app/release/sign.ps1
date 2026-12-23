# Signs one finished installer for the update address. Done by hand, with the maker's own key.
#
#   sign.ps1 -Setup <installer.exe> -Address <https address the installer will have>
#            -Key <private key, PEM> -Out <new folder> [-Product <product.json>]
#            [-Follows 1.0.0] [-Days 180] [-Notes <text file>]
#   sign.ps1 -Key <private key, PEM> -ShowPublic        the line for "update_keys" in product.json
#
# The key: RSA, 3072 bits, PKCS#8 without a password, on a drive that is only put in for this. This file makes
# none and copies none. Made once with OpenSSL:
#   openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out <drive>\update-key.pem
# Whoever has it can put programs on every user's PC. Lost: no update reaches anyone any more.
#
# Result in <Out>: update.json and update.json.sig, both to be laid at product.json's "update_address" (and the
# same with ".sig"). The installer goes to -Address first, these two last. Nothing is uploaded here.
param([Parameter(Mandatory)][string]$Key, [string]$Setup, [string]$Address, [string]$Out,
    [string]$Product = "$PSScriptRoot\..\product.json", [string]$Follows = '1.0.0', [int]$Days = 180, [string]$Notes, [switch]$ShowPublic)
$ErrorActionPreference = 'Stop'

$pem = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $Key).ProviderPath)
if ($pem -notmatch '(?s)-----BEGIN PRIVATE KEY-----(.+?)-----END PRIVATE KEY-----') { throw 'the key is not a PKCS#8 key in PEM without a password' }
$inner = [Convert]::FromBase64String(($Matches[1] -replace '\s'))
Remove-Variable pem
$rsa = New-Object Security.Cryptography.RSACng ([Security.Cryptography.CngKey]::Import($inner, [Security.Cryptography.CngKeyBlobFormat]::Pkcs8PrivateBlob))
[Array]::Clear($inner, 0, $inner.Length)
try {
    $public = $rsa.ExportParameters($false)
    if ($rsa.KeySize -ne 3072 -or [BitConverter]::ToString($public.Exponent) -ne '01-00-01') { throw 'the key must be RSA with 3072 bits and the exponent 65537' }
    $modulus = [Convert]::ToBase64String($public.Modulus)
    if ($ShowPublic) { $modulus; return }

    $info = Get-Content -LiteralPath $Product -Raw -Encoding UTF8 | ConvertFrom-Json
    if (@($info.update_keys) -cnotcontains $modulus) { throw 'this key is not one of the update_keys in product.json, so no installed program would believe it' }
    if ($Address -notmatch '^https://[!-~]+$' -and $Address -notmatch '^http://127\.0\.0\.1:\d+/') { throw '-Address must be the https address of the installer' }
    if ($Follows -notmatch '^\d+\.\d+\.\d+$') { throw '-Follows must be like 1.0.0' }
    if ($Days -lt 1 -or $Days -gt 730) { throw '-Days: 1 to 730' }
    $file = Get-Item -LiteralPath $Setup
    $version = [Diagnostics.FileVersionInfo]::GetVersionInfo($file.FullName)
    $number = '{0}.{1}.{2}' -f $version.FileMajorPart, $version.FileMinorPart, $version.FileBuildPart
    if ($number -ne $info.version) { throw "the installer is version $number, product.json says $($info.version)" }
    $words = if ($Notes) { [IO.File]::ReadAllText((Resolve-Path -LiteralPath $Notes).ProviderPath).Trim() } else { '' }
    if ($words.Length -gt 2000) { throw 'the notes may have 2000 characters' }

    $now = [DateTime]::UtcNow
    $text = [ordered]@{
        id = $info.id; version = $number; built = $now.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'"); ends = $now.AddDays($Days).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        follows = $Follows; address = $Address; file = $file.Name; size = $file.Length
        sha256 = (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant(); notes = $words
    } | ConvertTo-Json
    $bytes = (New-Object Text.UTF8Encoding $false).GetBytes($text)
    $signature = $rsa.SignData($bytes, [Security.Cryptography.HashAlgorithmName]::SHA256, [Security.Cryptography.RSASignaturePadding]::Pkcs1)
}
finally { $rsa.Dispose() }

New-Item -ItemType Directory $Out | Out-Null
$to = (Resolve-Path -LiteralPath $Out).ProviderPath
[IO.File]::WriteAllBytes("$to\update.json", $bytes)
[IO.File]::WriteAllText("$to\update.json.sig", [Convert]::ToBase64String($signature))
"signed: version $number, valid until $($now.AddDays($Days).ToString('yyyy-MM-dd'))"
