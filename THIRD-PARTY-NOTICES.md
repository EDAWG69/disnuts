# Third-party notices

Disnuts is MIT-licensed. The Windows build (`disnuts.exe`, compiled with Nuitka) bundles the
components below, and `DisnutsSetup.exe` (made with Inno Setup) installs that exe together with
this file. Each component keeps its own license; full texts ship with each package (in its
`*.dist-info/licenses` folder) and at the linked projects.

| Component | License | Project |
|---|---|---|
| Python runtime | PSF-2.0 | https://www.python.org |
| Nuitka runtime and onefile bootstrap (compiled into `disnuts.exe`) | Apache-2.0 | https://nuitka.net |
| WireGuardNT `wireguard.dll` 1.1 (prebuilt, signed by WireGuard LLC, used only through its `wireguard.h` API) | WireGuard LLC Prebuilt Binaries License (below; not OSI-approved) | https://git.zx2c4.com/wireguard-nt |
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
| Inno Setup (the `DisnutsSetup.exe` installer and uninstaller stub) | Inno Setup License (permissive, see the project) | https://jrsoftware.org/isinfo.php |

| Characters from Mixamo (Adobe): the profile portraits in `disnuts/web/kit/avatars/mixamo-*.jpg` and the in-game overlay's talking-avatar pictures in `disnuts/overlay_assets/mixamo-*.dno`, rendered from Mixamo characters (only the rendered pictures ship; no character files) | Mixamo terms (free to use in projects; raw character files are not redistributed) | https://www.mixamo.com |
| Interface sounds (`disnuts/web/kit/sfx/*.webm`): made from Kenney's "Interface Sounds" and "UI Audio" packs (www.kenney.nl) and Freesound recordings by pillwave (423957), ReadeOnly (47646), magnuswaker (522164), hanneswannerberger (275630), Mihacappy (876593) and Moulaythami (842480); per-file list in `disnuts/web/kit/sfx/CREDITS.md` | CC0 1.0 (public domain) | https://kenney.nl, https://freesound.org |
| Share Tech Mono (the app's typeface, `disnuts/web/kit/fonts/ShareTechMono-Regular.ttf`) | SIL Open Font License 1.1 (full text in `disnuts/web/kit/fonts/OFL.txt`) | https://fonts.google.com/specimen/Share+Tech+Mono |

Not shipped: the build and test tools (Nuitka's compiler itself, PyInstaller, pytest,
pytest-aiohttp, Playwright). The Debian server runs from source and installs its Python packages
(pinned in `requirements.lock`) and `wireguard-tools` (GPL-2.0, from Debian's own repositories)
at setup time; none of those are bundled in the server package.

## Apache-2.0 NOTICE files

propcache and yarl each include this NOTICE:

    Copyright 2016-2021, Andrew Svetlov and aio-libs team
    Licensed under the Apache License, Version 2.0.

## WireGuard

WireGuard is a registered trademark of Jason A. Donenfeld. Disnuts is not made, sponsored or
endorsed by WireGuard LLC or the WireGuard project.

`disnuts.exe` bundles the unmodified `wireguard.dll` from `wireguard-nt-1.1.zip`, downloaded from
download.wireguard.com (pinned SHA-256, Authenticode signature checked at build time by
`fetch-wireguard-nt.ps1`). Disnuts uses it only through the API in `wireguard.h`. Its license:

    Prebuilt Binaries License
    -------------------------

    1. DEFINITIONS. "Software" means the precise contents of the "wireguard.dll"
       files that are included in the .zip file that contains this document as
       downloaded from download.wireguard.com.

    2. LICENSE GRANT. WireGuard LLC grants to you a non-exclusive and
       non-transferable right to use Software for lawful purposes under certain
       obligations and limited rights as set forth in this agreement.

    3. RESTRICTIONS. Software is owned and copyrighted by WireGuard LLC. It is
       licensed, not sold. Title to Software and all associated intellectual
       property rights are retained by WireGuard. You must not:
       a. reverse engineer, decompile, disassemble, extract from, or otherwise
          modify the Software;
       b. modify or create derivative work based upon Software in whole or in
          parts, except insofar as only the API interfaces of the "wireguard.h" file
          distributed alongside the Software (the "Permitted API") are used;
       c. remove any proprietary notices, labels, or copyrights from the Software;
       d. resell, redistribute, lease, rent, transfer, sublicense, or otherwise
          transfer rights of the Software without the prior written consent of
          WireGuard LLC, except insofar as the Software is distributed alongside
          other software that uses the Software only via the Permitted API;
       e. use the name of WireGuard LLC, the WireGuard project, the WireGuard
          project, or the names of its contributors to endorse or promote products
          derived from the Software without specific prior written consent.

    4. LIMITED WARRANTY. THE SOFTWARE IS PROVIDED "AS IS" AND WITHOUT WARRANTY OF
       ANY KIND. WIREGUARD LLC HEREBY EXCLUDES AND DISCLAIMS ALL IMPLIED OR
       STATUTORY WARRANTIES, INCLUDING ANY WARRANTIES OF MERCHANTABILITY, FITNESS
       FOR A PARTICULAR PURPOSE, QUALITY, NON-INFRINGEMENT, TITLE, RESULTS,
       EFFORTS, OR QUIET ENJOYMENT. THERE IS NO WARRANTY THAT THE PRODUCT WILL BE
       ERROR-FREE OR WILL FUNCTION WITHOUT INTERRUPTION. YOU ASSUME THE ENTIRE
       RISK FOR THE RESULTS OBTAINED USING THE PRODUCT. TO THE EXTENT THAT
       WIREGUARD LLC MAY NOT DISCLAIM ANY WARRANTY AS A MATTER OF APPLICABLE LAW,
       THE SCOPE AND DURATION OF SUCH WARRANTY WILL BE THE MINIMUM PERMITTED UNDER
       SUCH LAW. ALL EXPRESS OR IMPLIED CONDITIONS, REPRESENTATIONS AND
       WARRANTIES, INCLUDING ANY IMPLIED WARRANTY OF MERCHANTABILITY, FITNESS FOR
       A PARTICULAR PURPOSE OR NON-INFRINGEMENT ARE DISCLAIMED, EXCEPT TO THE
       EXTENT THAT THESE DISCLAIMERS ARE HELD TO BE LEGALLY INVALID.

    5. LIMITATION OF LIABILITY. To the extent not prohibited by law, in no event
       WireGuard LLC or any third-party-developer will be liable for any lost
       revenue, profit or data or for special, indirect, consequential, incidental
       or punitive damages, however caused regardless of the theory of liability,
       arising out of or related to the use of or inability to use Software, even
       if WireGuard LLC has been advised of the possibility of such damages.
       Solely you are responsible for determining the appropriateness of using
       Software and accept full responsibility for all risks associated with its
       exercise of rights under this agreement, including but not limited to the
       risks and costs of program errors, compliance with applicable laws, damage
       to or loss of data, programs or equipment, and unavailability or
       interruption of operations. The foregoing limitations will apply even if
       the above stated warranty fails of its essential purpose. You acknowledge,
       that it is in the nature of software that software is complex and not
       completely free of errors. In no event shall WireGuard LLC or any
       third-party-developer be liable to you under any theory for any damages
       suffered by you or any user of Software or for any special, incidental,
       indirect, consequential or similar damages (including without limitation
       damages for loss of business profits, business interruption, loss of
       business information or any other pecuniary loss) arising out of the use or
       inability to use Software, even if WireGuard LLC has been advised of the
       possibility of such damages and regardless of the legal or quitable theory
       (contract, tort, or otherwise) upon which the claim is based.

    6. TERMINATION. This agreement is affected until terminated. You may
       terminate this agreement at any time. This agreement will terminate
       immediately without notice from WireGuard LLC if you fail to comply with
       the terms and conditions of this agreement. Upon termination, you must
       delete Software and all copies of Software and cease all forms of
       distribution of Software.

    7. SEVERABILITY. If any provision of this agreement is held to be
       unenforceable, this agreement will remain in effect with the provision
       omitted, unless omission would frustrate the intent of the parties, in
       which case this agreement will immediately terminate.

    8. RESERVATION OF RIGHTS. All rights not expressly granted in this agreement
       are reserved by WireGuard LLC. For example, WireGuard LLC reserves the
       right at any time to cease development of Software, to alter distribution
       details, features, specifications, capabilities, functions, licensing
       terms, release dates, APIs, ABIs, general availability, or other
       characteristics of the Software.
