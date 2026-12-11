# Host: make one double-click file for a friend: release\disnuts-NAME.exe
# (Usually simpler: `disnuts invite NAME` prints a text code the friend pastes into the generic
#  disnuts.exe from GitHub Releases. Some file-sharing services block per-friend exes; text isn't.)
#
#   powershell -ExecutionPolicy Bypass -File .\package-for.ps1 NAME [-Endpoint PUBLIC.IP:51820] [-Conf PATH]
#
# 1. adds NAME to the private network if new (`disnuts add-device`: new keys + next free address
#    in the host's WireGuard .conf, applied to the running tunnel with one UAC prompt)
# 2. appends NAME's profile to dist\disnuts.exe (build it first with build.ps1):
#    their WireGuard key and address, the host's public key and endpoint, the Disnuts address
#    inside the network, the pin for the server's HTTPS certificate authority, and a login
#    (a permanent login link if NAME already has an account, else a 14-day invite).
#
# Host-specific values (public endpoint, addresses, keys) come from the host's WireGuard .conf and
# devices.json next to it (git-ignored, outside the repo). -Endpoint is needed only the first time.
# The output file holds NAME's network key and login: send it privately, like a password.
param(
    [Parameter(Mandatory = $true, Position = 0)][string]$Name,
    [string]$Endpoint,
    [string]$ServerUrl,
    [string]$Conf,
    [string]$Exe = "$PSScriptRoot\dist\disnuts.exe"
)
$ErrorActionPreference = 'Stop'
if (-not (Test-Path $Exe)) { throw "$Exe not found: run build.ps1 first." }
$opts = @()
if ($Conf) { $opts += @('--conf', $Conf) }
if ($Endpoint) { $opts += @('--endpoint', $Endpoint) }
if ($ServerUrl) { $opts += @('--server-url', $ServerUrl) }

& $Exe add-device $Name @opts
if ($LASTEXITCODE) { throw 'add-device failed' }

$outDir = Join-Path $PSScriptRoot 'release'
New-Item -ItemType Directory -Force $outDir | Out-Null
$out = Join-Path $outDir ("disnuts-{0}.exe" -f $Name.ToLower())
& $Exe package $Name --exe $Exe --out $out @opts
if ($LASTEXITCODE) { throw 'package failed' }
