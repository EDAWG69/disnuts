# Downloads the official WireGuardNT SDK (wireguard.dll) into .\vendor\wireguard-nt and verifies it.
# Source: https://download.wireguard.com/wireguard-nt/ (the only place it is fetched from).
# Checks: the zip's SHA-256 matches the pinned value below, and the DLL carries a valid
# Authenticode signature from WireGuard LLC.
# Usage:  powershell -ExecutionPolicy Bypass -File .\fetch-wireguard-nt.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

$Version = '1.1'
$ZipSha256 = 'DCEB30A9BC4BE48CCE0F74160FC88A585A2C2627366E8F846FC6658F9038DACE'
$Url = "https://download.wireguard.com/wireguard-nt/wireguard-nt-$Version.zip"
$dest = Join-Path $PSScriptRoot 'vendor'
$dll = Join-Path $dest 'wireguard-nt\bin\amd64\wireguard.dll'

function Test-WireGuardDll($path) {
    $sig = Get-AuthenticodeSignature $path
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch '^CN=WireGuard LLC,') {
        throw "$path is not validly signed by WireGuard LLC (status $($sig.Status))"
    }
}

if (Test-Path $dll) {
    Test-WireGuardDll $dll
    "wireguard.dll already present and signed by WireGuard LLC: $dll"
    return
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("wgnt-" + [guid]::NewGuid())
New-Item -ItemType Directory $tmp | Out-Null
try {
    $zip = Join-Path $tmp "wireguard-nt-$Version.zip"
    Invoke-WebRequest -UseBasicParsing $Url -OutFile $zip
    $hash = (Get-FileHash -Algorithm SHA256 $zip).Hash
    if ($hash -ne $ZipSha256) { throw "SHA-256 mismatch for $Url`n  got      $hash`n  expected $ZipSha256" }
    New-Item -ItemType Directory -Force $dest | Out-Null
    Expand-Archive -Force $zip $dest
    Test-WireGuardDll $dll
    "Fetched and verified wireguard-nt $Version -> $dll"
} finally {
    Remove-Item -Recurse -Force $tmp -ErrorAction SilentlyContinue
}
