# Build the files to send to whoever hosts the server, in .\release:
#   disnuts-server.tar.gz  (server source + setup.sh + Debian scripts, LF endings)
#   disnuts.exe            (Windows client)
#   START-HERE.txt
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$out = Join-Path $root "release"
$stage = Join-Path $env:TEMP "disnuts-pkg\disnuts-server"
Remove-Item -Recurse -Force (Split-Path $stage) -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $stage, $out | Out-Null

Copy-Item -Recurse "$root\disnuts" "$stage\disnuts"
Get-ChildItem $stage -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
New-Item -ItemType Directory "$stage\deploy" | Out-Null
foreach ($f in "setup.sh","run_disnuts.py","requirements.txt","deploy\install-debian.sh","deploy\uninstall-debian.sh","START-HERE.txt") {
    # Normalize to LF so bash on Debian is happy
    $txt = [IO.File]::ReadAllText("$root\$f") -replace "`r`n", "`n"
    [IO.File]::WriteAllText("$stage\$f", $txt, (New-Object Text.UTF8Encoding $false))
}
tar -czf "$out\disnuts-server.tar.gz" -C (Split-Path $stage) disnuts-server
Copy-Item "$root\dist\disnuts.exe" $out -Force
Copy-Item "$root\START-HERE.txt" $out -Force
Get-ChildItem $out | Select-Object Name, Length
