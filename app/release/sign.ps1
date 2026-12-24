# Signs one finished installer for the update address. Done by hand, with the maker's own key.
#
#   sign.ps1 -Setup <installer.exe> -Key <private key, PEM> -Out <new folder> [-Product <product.json>]
#            [-Follows 1.0.0] [-Days 180] [-Notes <text file>]
#   sign.ps1 -Key <private key, PEM> -ShowPublic        the line for "update_keys" in product.json
#
# The key: RSA, 3072 bits, PKCS#8. Either in PEM without a password, on a drive that is only put in for this, or
# in a file ending in .protected, which only the Windows user who made it can open on that PC. This file makes
# none and copies none. Made once with OpenSSL:
#   openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 -out <drive>\update-key.pem
# Whoever has it can put programs on every user's PC. Lost: no update reaches anyone any more.
#
# Result in <Out>: update.json and update.json.sig. They go to the release page with the installer: tag v<version>, all
# three in the same release. -Setup is the very file that is uploaded, under the name it has there: the text names it.
# Nothing is uploaded here. check_update.py proves the three together, before and after that, without the key.
param([Parameter(Mandatory)][string]$Key, [string]$Setup, [string]$Out,
    [string]$Product, [string]$Follows = '1.0.0', [int]$Days = 180, [string]$Notes, [switch]$ShowPublic)
$ErrorActionPreference = 'Stop'
if (-not $Product) { $Product = "$PSScriptRoot\..\product.json" }     # (among the parameters the folder is not known yet with -File)

if ([IO.Path]::GetExtension($Key) -eq '.protected') {
    Add-Type -AssemblyName System.Security
    $inner = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes((Resolve-Path -LiteralPath $Key).ProviderPath), $null, 'CurrentUser')
}
else {
    $pem = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $Key).ProviderPath)
    if ($pem -notmatch '(?s)-----BEGIN PRIVATE KEY-----(.+?)-----END PRIVATE KEY-----') { throw 'the key is not a PKCS#8 key in PEM without a password' }
    $inner = [Convert]::FromBase64String(($Matches[1] -replace '\s'))
    Remove-Variable pem
}
$rsa = New-Object Security.Cryptography.RSACng ([Security.Cryptography.CngKey]::Import($inner, [Security.Cryptography.CngKeyBlobFormat]::Pkcs8PrivateBlob))
[Array]::Clear($inner, 0, $inner.Length)
try {
    $public = $rsa.ExportParameters($false)
    if ($rsa.KeySize -ne 3072 -or [BitConverter]::ToString($public.Exponent) -ne '01-00-01') { throw 'the key must be RSA with 3072 bits and the exponent 65537' }
    $modulus = [Convert]::ToBase64String($public.Modulus)
    if ($ShowPublic) { $modulus; return }

    $info = Get-Content -LiteralPath $Product -Raw -Encoding UTF8 | ConvertFrom-Json
    if (@($info.update_keys) -cnotcontains $modulus) { throw 'this key is not one of the update_keys in product.json, so no installed program would believe it' }
    $page = [string]$info.update_address -creplace '/releases/latest/download/[A-Za-z0-9._-]+$'
    if (-not $page -or $page -ceq [string]$info.update_address) { throw "product.json has no 'update_address' of a release page" }
    if ($Follows -notmatch '^\d+\.\d+\.\d+$') { throw '-Follows must be like 1.0.0' }
    if ($Days -lt 1 -or $Days -gt 730) { throw '-Days: 1 to 730' }
    $file = Get-Item -LiteralPath $Setup
    $version = [Diagnostics.FileVersionInfo]::GetVersionInfo($file.FullName)
    $number = '{0}.{1}.{2}' -f $version.FileMajorPart, $version.FileMinorPart, $version.FileBuildPart
    if ($number -ne $info.version) { throw "the installer is version $number, product.json says $($info.version)" }
    $words = if ($Notes) { [IO.File]::ReadAllText((Resolve-Path -LiteralPath $Notes).ProviderPath).Trim() } else { '' }
    if ($words.Length -gt 2000) { throw 'the notes may have 2000 characters' }

    # GitHub keeps a file under a name with dots in place of spaces. "file" stays its real name: the installer knows
    # itself by that.
    $address = "$page/releases/download/v$number/$($file.Name -replace '[^A-Za-z0-9._-]+', '.')"
    $now = [DateTime]::UtcNow
    $text = [ordered]@{
        id = $info.id; version = $number; built = $now.ToString("yyyy-MM-dd'T'HH:mm:ss'Z'"); ends = $now.AddDays($Days).ToString("yyyy-MM-dd'T'HH:mm:ss'Z'")
        follows = $Follows; address = $address; file = $file.Name; size = $file.Length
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
