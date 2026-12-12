# Third-party notices

Disnuts is MIT-licensed. The Windows build (`disnuts.exe`, made with PyInstaller) bundles
the components below. Each keeps its own license; full texts ship with each package
(in its `*.dist-info/licenses` folder) and at the linked projects.

| Component | License | Project |
|---|---|---|
| Python runtime | PSF-2.0 | https://www.python.org |
| aiohttp | Apache-2.0 (vendored llhttp: MIT) | https://github.com/aio-libs/aiohttp |
| aiohappyeyeballs | PSF-2.0 | https://github.com/aio-libs/aiohappyeyeballs |
| aiosignal | Apache-2.0 | https://github.com/aio-libs/aiosignal |
| attrs | MIT | https://github.com/python-attrs/attrs |
| frozenlist | Apache-2.0 | https://github.com/aio-libs/frozenlist |
| multidict | Apache-2.0 | https://github.com/aio-libs/multidict |
| propcache | Apache-2.0 (see its NOTICE) | https://github.com/aio-libs/propcache |
| yarl | Apache-2.0 (see its NOTICE) | https://github.com/aio-libs/yarl |
| idna | BSD-3-Clause | https://github.com/kjd/idna |
| cryptography | Apache-2.0 OR BSD-3-Clause, used under Apache-2.0 | https://github.com/pyca/cryptography |
| OpenSSL (inside cryptography wheels) | Apache-2.0 | https://www.openssl.org |
| cffi | MIT-0 | https://github.com/python-cffi/cffi |
| pycparser | BSD-3-Clause | https://github.com/eliben/pycparser |
| PyInstaller bootloader | GPL-2.0 with the bootloader exception (allows bundling into programs under any license) | https://pyinstaller.org |
| Share Tech Mono font (web UI kit, `disnuts/web/kit/fonts/`) | SIL OFL-1.1 (text in `OFL.txt` next to the font) | https://github.com/google/fonts/tree/main/ofl/sharetechmono |
| Avatar portraits (web UI kit, `disnuts/web/kit/avatars/`) | CC0-1.0. Characters: Quaternius (CC0), rendered for Disnuts | https://quaternius.com |

Build and test tools that are not shipped: pytest, pytest-aiohttp, PyInstaller (the
build tool itself).

## Apache-2.0 NOTICE files

propcache and yarl each include this NOTICE:

    Copyright 2016-2021, Andrew Svetlov and aio-libs team
    Licensed under the Apache License, Version 2.0.

## WireGuard

Disnuts is designed to run over WireGuard. WireGuard is a registered trademark of
Jason A. Donenfeld. If a future build bundles WireGuard components, list them here with
their licenses (wireguard-windows and wireguard-go: MIT; the prebuilt `wireguard.dll` and
`wintun.dll` binaries: their own prebuilt-binaries license, which is not OSI-approved).
