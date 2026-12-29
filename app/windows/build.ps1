# Builds the launcher and Host.exe with the C# compiler of Windows itself.
#   build.ps1 -Out <folder> -WebView2 <unpacked Microsoft.Web.WebView2 package> [-Product <product.json>]
#   -Check: for tests/test_app_windows.py only, never for a release: links are written down, not opened.
# Result: <Out>\<name>.exe and <Out>\Emergency stop.cmd for the program folder, <Out>\version\* for app-<version>.
param([Parameter(Mandatory)][string]$Out, [Parameter(Mandatory)][string]$WebView2, [string]$Product, [switch]$Check)
$ErrorActionPreference = 'Stop'
if (-not $Product) { $Product = "$PSScriptRoot\..\product.json" }     # (among the parameters the folder is not known yet with -File)
$info = Get-Content -LiteralPath $Product -Raw -Encoding UTF8 | ConvertFrom-Json
if ($info.name -notmatch '^[\w][\w .-]{0,38}[\w]$') { throw "product.json: 'name' must do as a file name" }
if ($info.id -notmatch '^[A-Za-z0-9][A-Za-z0-9.-]{0,99}$') { throw "product.json: 'id' may hold letters, digits, dots and dashes" }
$publisher = [string]$info.publisher
if ($publisher -match '["\\{}\x00-\x1f]') { throw "product.json: 'publisher' may hold no quotes, backslashes or braces" }
$copyright = if ($info.copyright) { [string]$info.copyright } elseif ($publisher) { "Copyright 2026 $publisher" } else { '' }
if ($copyright -match '["\\{}\x00-\x1f]') { throw "product.json: 'copyright' may hold no quotes, backslashes or braces" }
if ($info.version -notmatch '^\d+\.\d+\.\d+$') { throw "product.json: 'version' must be like 1.0.0" }
# Updates exist only with an address, update.json of the newest release of the product's page, AND the maker's public
# key: no text without its signature counts (see app/release/sign.ps1). A second key may stand ready.
$update = [string]$info.update_address
$keys = @($info.update_keys | Where-Object { $_ })
if ([bool]$keys.Count -ne [bool]$update) { throw "product.json: 'update_address' and 'update_keys' only together: an update without a signature is never believed" }
if ($update -and $update -notmatch $(if ($Check) { '^(https|http://127\.0\.0\.1:\d+/)[!-~]*$' } else { '^https://[A-Za-z0-9.-]+(:\d+)?/[A-Za-z0-9/_.~%+-]+$' })) { throw "product.json: 'update_address' must be a plain https address" }
# An installer is loaded from a release of the same page, and from nowhere else.
$from = $update -creplace '/releases/latest/download/[A-Za-z0-9._-]+$', '/releases/download/'
if ($update -and $from -ceq $update) { throw "product.json: 'update_address' must end with /releases/latest/download/<file>" }
if ($keys.Count -gt 2) { throw "product.json: at most two 'update_keys'" }
foreach ($key in $keys) {
    if ($key -notmatch '^[A-Za-z0-9+/]{512}$' -or [Convert]::FromBase64String($key)[0] -lt 128) { throw "product.json: an update key is the modulus of an RSA key of 3072 bits, in base64" }
}

$version = Join-Path $Out 'version'
$work = Join-Path $Out 'work'
New-Item -ItemType Directory -Force $version, $work | Out-Null
$source = @"
using System.Reflection;
using System.Runtime.Versioning;
[assembly: AssemblyTitle("$($info.name)")]
[assembly: AssemblyProduct("$($info.name)")]
[assembly: AssemblyCompany("$publisher")]
[assembly: AssemblyCopyright("$copyright")]
[assembly: AssemblyVersion("$($info.version).0")]
[assembly: AssemblyFileVersion("$($info.version).0")]
[assembly: AssemblyInformationalVersion("$($info.version)")]
[assembly: TargetFramework(".NETFramework,Version=v4.8", FrameworkDisplayName = ".NET Framework 4.8")]
internal static class Product
{
    public const string Name = "$($info.name)", Id = "$($info.id)", Version = "$($info.version)";
    public const string UpdateAddress = "$update", UpdateFrom = "$from", UpdateKey = "$($keys[0])", SecondUpdateKey = "$($keys[1])";
}
"@
$made = Join-Path $work 'Product.cs'
[IO.File]::WriteAllText($made, $source, (New-Object Text.UTF8Encoding $true))

$csc = Join-Path $env:SystemRoot 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$common = '/nologo', '/noconfig', $(if ($Check) { '/define:CHECK' } else { '/define:RELEASE' }), '/target:winexe', '/platform:x64', '/optimize+', '/debug-', '/highentropyva+', '/warn:4', '/warnaserror+', '/codepage:65001',
    "/win32manifest:$PSScriptRoot\app.manifest", "/win32icon:$PSScriptRoot\icons\app.ico", '/r:System.dll', '/r:System.Core.dll', '/r:System.Management.dll', '/r:System.Windows.Forms.dll', '/r:System.Drawing.dll'
function Compile([string[]]$Arguments) {
    $said = & $csc $common $Arguments
    if ($LASTEXITCODE) { throw ($said -join "`n") }
}
Compile "/out:$Out\$($info.name).exe", $made, "$PSScriptRoot\Shared.cs", "$PSScriptRoot\Launcher.cs"

$parts = "$WebView2\lib\net462\Microsoft.Web.WebView2.Core.dll", "$WebView2\lib\net462\Microsoft.Web.WebView2.WinForms.dll", "$WebView2\runtimes\win-x64\native\WebView2Loader.dll"
$icons = 'app', 'idle', 'working', 'attention' | ForEach-Object { "/res:$PSScriptRoot\icons\$_.ico,$_.ico" }
Compile ("/out:$version\Host.exe", '/r:System.Web.Extensions.dll', "/r:$($parts[0])", "/r:$($parts[1])", $made,
    "$PSScriptRoot\Shared.cs", "$PSScriptRoot\Native.cs", "$PSScriptRoot\Host.cs", "$PSScriptRoot\Window.cs", "$PSScriptRoot\Tray.cs", "$PSScriptRoot\Update.cs" + $icons)

foreach ($part in $parts) {
    $signed = Get-AuthenticodeSignature -LiteralPath $part
    if ($signed.Status -ne 'Valid' -or $signed.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') { throw "not signed by Microsoft: $part" }
}
Copy-Item -LiteralPath $parts -Destination $version
Copy-Item -LiteralPath "$WebView2\LICENSE.txt" -Destination "$version\WebView2-LICENSE.txt"
Copy-Item -LiteralPath "$PSScriptRoot\Emergency stop.cmd" -Destination $Out
Remove-Item -LiteralPath $work -Recurse
