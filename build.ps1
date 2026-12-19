# Builds dist\disnuts.exe (one file, no Python or WireGuard needed on the target PC).
#
#   powershell -ExecutionPolicy Bypass -File .\build.ps1              # Nuitka (default)
#   powershell -ExecutionPolicy Bypass -File .\build.ps1 -SkipTests
#   powershell -ExecutionPolicy Bypass -File .\build.ps1 -PyInstaller # the old packager, for comparison
#
# Nuitka compiles the Python to C and builds a native exe. It is slower than PyInstaller
# (first build ~5-10 min while it downloads its compiler into its own cache; later builds
# reuse the cache) but its output is flagged far less often by antivirus heuristics, because it
# doesn't use PyInstaller's widely abused stock bootloader.
#
# wireguard.dll (WireGuardNT, signed by WireGuard LLC) is fetched at build time from
# download.wireguard.com by fetch-wireguard-nt.ps1 (pinned version + SHA-256, signature checked)
# and only bundled into the exe; it is never committed (its license is not the repo's).
#
# The app window is WebView2 through pywebview + pythonnet (requirements-dev.txt, Windows only), bundled with
# Nuitka's pywebview plugin. Without them, or without the WebView2 runtime on the PC, disnuts.exe opens
# Chrome/Edge in app mode instead (disnuts\appwindow.py).
#
# Per-person exes are not rebuilt: package-for.ps1 appends that person's profile to dist\disnuts.exe.
#
# Then dist\DisnutsSetup.exe (the installer friends get) is compiled from installer\disnuts.iss with
# Inno Setup 6 (free). Install it once with:  winget install --id JRSoftware.InnoSetup --scope user
# (-NoInstaller skips this step.)
param([switch]$SkipTests, [switch]$PyInstaller, [switch]$NoInstaller)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$started = Get-Date

if (-not (Test-Path .venv\Scripts\python.exe)) {
    Write-Host 'Creating .venv ...'
    python -m venv .venv
}
$py = Resolve-Path .venv\Scripts\python.exe
& $py -m pip install --quiet --disable-pip-version-check -r requirements-dev.txt
if ($LASTEXITCODE) { throw 'pip install failed' }

& "$PSScriptRoot\fetch-wireguard-nt.ps1"
$dll = Resolve-Path vendor\wireguard-nt\bin\amd64\wireguard.dll

if (-not $SkipTests) {
    & $py -m pytest -q
    if ($LASTEXITCODE) { throw 'tests failed' }
}

$version = (& $py -c "import disnuts; print(disnuts.__version__)").Trim()
New-Item -ItemType Directory -Force dist | Out-Null

if ($PyInstaller) {
    # Unpack under %LOCALAPPDATA%\Disnuts\run, not %TEMP%: Temp cleanups (Storage Sense, cleaners, antivirus
    # installers) delete a running exe's unpacked files and it loses its portraits, sounds and fonts until restarted.
    & $py -m PyInstaller --noconfirm --clean --onefile --console --name disnuts `
        --runtime-tmpdir "%LOCALAPPDATA%\Disnuts\run" `
        --distpath dist --workpath build --specpath build `
        --add-data "$PSScriptRoot\disnuts\hangout.html;disnuts" `
        --add-data "$PSScriptRoot\disnuts\web;disnuts\web" `
        --add-data "$PSScriptRoot\disnuts\overlay_assets;disnuts\overlay_assets" `
        --add-data "$PSScriptRoot\disnuts\disnuts.ico;disnuts" `
        --icon "$PSScriptRoot\disnuts\disnuts-file.ico" `
        --collect-all webview --hidden-import clr `
        --add-binary "$dll;." `
        run_disnuts.py
    if ($LASTEXITCODE) { throw 'PyInstaller failed' }
} else {
    $nv = $version + '.0'
    & $py -m nuitka --onefile --assume-yes-for-downloads --remove-output `
        --onefile-tempdir-spec="{CACHE_DIR}\Disnuts\run\{PID}_{TIME}" `
        --output-dir=build\nuitka --output-filename=disnuts.exe `
        --include-package=disnuts `
        --include-data-files="$PSScriptRoot\disnuts\hangout.html=disnuts\hangout.html" `
        --include-data-dir="$PSScriptRoot\disnuts\web=disnuts\web" `
        --include-data-dir="$PSScriptRoot\disnuts\overlay_assets=disnuts\overlay_assets" `
        --include-data-files="$dll=disnuts\wireguard.dll" `
        --include-data-files="$PSScriptRoot\disnuts\disnuts.ico=disnuts\disnuts.ico" `
        --enable-plugin=pywebview `
        --windows-icon-from-ico="$PSScriptRoot\disnuts\disnuts-file.ico" `
        --windows-console-mode=force `
        --company-name=Disnuts --product-name=Disnuts `
        --file-version=$nv --product-version=$nv `
        --file-description="Disnuts private chat, voice and screen share" `
        --copyright="MIT License" `
        run_disnuts.py
    if ($LASTEXITCODE) { throw 'Nuitka failed' }
    Copy-Item -Force build\nuitka\disnuts.exe dist\disnuts.exe
}

$exe = Get-Item dist\disnuts.exe
'{0}  ({1:N1} MB)' -f $exe.FullName, ($exe.Length / 1MB)
& $exe --version

if (-not $NoInstaller) {
    $iscc = @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Inno Setup 6\ISCC.exe'),
        (Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6\ISCC.exe'),
        (Join-Path $env:ProgramFiles 'Inno Setup 6\ISCC.exe')
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $iscc) { $c = Get-Command ISCC.exe -ErrorAction SilentlyContinue; if ($c) { $iscc = $c.Source } }
    if (-not $iscc) {
        Write-Warning 'Inno Setup 6 not found: skipping DisnutsSetup.exe (winget install --id JRSoftware.InnoSetup --scope user)'
    } else {
        & $iscc /Q "/DMyVersion=$version" installer\disnuts.iss
        if ($LASTEXITCODE) { throw 'Inno Setup failed' }
        $setup = Get-Item dist\DisnutsSetup.exe
        '{0}  ({1:N1} MB)' -f $setup.FullName, ($setup.Length / 1MB)
    }
}
'Build took {0:N0} s' -f ((Get-Date) - $started).TotalSeconds
