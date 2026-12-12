# Build the release files in .\release (run build.ps1 first, which makes dist\):
#   DisnutsSetup.exe       (the Windows installer everyone runs; the join page links to this exact name)
#   disnuts.exe            (the same app without installing, for hosts and the command line)
#   disnuts-server.tar.gz  (Debian/Ubuntu server: source + setup.sh + deploy scripts, LF endings)
#   START-HERE.txt
#   SHA256SUMS.txt         (the build isn't code-signed yet: people can check the files against this)
# File names carry no version on purpose: https://github.com/EDAWG69/disnuts/releases/latest/download/DisnutsSetup.exe
# must keep working. The version is in the exe's properties and the release title.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$out = Join-Path $root "release"
$setup = Join-Path $root "dist\DisnutsSetup.exe"
$exe = Join-Path $root "dist\disnuts.exe"
foreach ($f in $setup, $exe) {
    if (-not (Test-Path $f)) { throw "$f is missing: run build.ps1 first (Inno Setup 6 is needed for DisnutsSetup.exe)." }
}
$version = (& $exe --version).Trim()
$stage = Join-Path $env:TEMP "disnuts-pkg\disnuts-server"
Remove-Item -Recurse -Force (Split-Path $stage) -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force $out -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $stage, $out | Out-Null

Copy-Item -Recurse "$root\disnuts" "$stage\disnuts"
Get-ChildItem $stage -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
New-Item -ItemType Directory "$stage\deploy" | Out-Null
foreach ($f in "setup.sh","run_disnuts.py","requirements.txt","requirements.lock","deploy\install-debian.sh",
               "deploy\uninstall-debian.sh","deploy\disnuts-wg.py","START-HERE.txt","LICENSE","THIRD-PARTY-NOTICES.md") {
    # Normalize to LF so bash and python on Debian are happy
    $txt = [IO.File]::ReadAllText("$root\$f") -replace "`r`n", "`n"
    [IO.File]::WriteAllText("$stage\$f", $txt, (New-Object Text.UTF8Encoding $false))
}
tar -czf "$out\disnuts-server.tar.gz" -C (Split-Path $stage) disnuts-server
if ($LASTEXITCODE) { throw "tar failed" }
Remove-Item -Recurse -Force (Split-Path $stage)
Copy-Item $setup, $exe -Destination $out -Force
Copy-Item "$root\START-HERE.txt" $out -Force

$sums = Get-ChildItem $out -File | Where-Object Name -ne "SHA256SUMS.txt" | Sort-Object Name | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash -Algorithm SHA256 $_.FullName).Hash.ToLower(), $_.Name
}
[IO.File]::WriteAllText("$out\SHA256SUMS.txt", ($sums -join "`n") + "`n", (New-Object Text.UTF8Encoding $false))
"$version -> $out"
Get-ChildItem $out | Select-Object Name, Length
