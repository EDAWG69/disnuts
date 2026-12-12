# Disnuts

A private, self-hosted hangout for a few friends: voice chat, text channels, clip sharing
(any size) and screen sharing. One of you runs the server on a home PC; everyone else opens
it in Chrome or Edge, or with `disnuts.exe` on Windows.

## Invite links (one click for friends)

Anyone on the server (if the host allows it) clicks **Invite**, types a friend's name and gets a
link like `https://edawg69.github.io/disnuts/join#DN1-...`. The friend clicks it, clicks
**Get Disnuts**, opens the download, and lands on a sign-up page with their name filled in:
they pick a password and a picture, and they're in. A link works once and expires (48 hours by
default); the inviter gets a notice when it's used.

Host setup, once, on the host PC: open **Settings > People** and click **Add 5 invite slots**
(or run `disnuts add-slots 5`). That registers a batch of private-network spots with one
Windows admin prompt; each invite uses two. The People page shows who invited whom, open
requests (if "Ask me first" is on), the invite limits and how many slots are left, and offers
more when they run low. Removing someone blocks them at once; their old network spot is
dropped the next time you approve an admin prompt there (**Clean up**).

`DisnutsSetup.exe` installs Disnuts to Program Files with shortcuts and a small background
service so friends don't see an admin prompt on each start (see [SECURITY.md](SECURITY.md)).
The plain `disnuts.exe` still works on its own.

## v0.4: built-in private network (WireGuard, one text invite per friend)

Friends download the same `disnuts.exe` from
[Releases](https://github.com/EDAWG69/disnuts/releases/latest), double-click it, paste the invite
code the host texted them, click **Yes** on the Windows prompt, and the Disnuts window opens.
No WireGuard install, no Tailscale, no certificate to install. The code is saved, so later starts
go straight to the Windows prompt and the window.

How it works:
- The exe carries the official **WireGuardNT** driver library (`wireguard.dll`, signed by WireGuard LLC).
  A small hidden helper runs as admin just to create a "Disnuts" network adapter with the friend's
  key and address. Only the private subnet (e.g. `10.x.y.0/24`) goes through it; normal internet
  traffic does not. The adapter is removed when the Disnuts window closes.
- The window is Chrome/Edge in app mode with its own profile folder (`%LOCALAPPDATA%\Disnuts\browser`)
  that trusts only the server's own certificate authority (`--ignore-certificate-errors-spki-list`
  pinned to the CA key), so the mic and screen share work and the person's normal browser is unchanged.
- First start logs them in (asks them to pick a password), or opens the sign-up form with an invite
  filled in if they don't have an account yet.

Host (Windows, with WireGuard for Windows running a tunnel from a `.conf`):

```powershell
disnuts invite alice --endpoint YOUR.PUBLIC.IP:51820    # adds alice if new, prints her invite code
disnuts devices                                         # who is on the network
disnuts remove-device alice                             # her code (and any file) stops working
```

`disnuts invite NAME` adds NAME to the network if they're new (same as `disnuts add-device`: new
keys, next free address, `[Peer]` appended to the host `.conf` and applied live, one UAC prompt),
then prints one line, `DN1-...`, and copies it to the clipboard. It carries everything a friend's
exe used to: their WireGuard key and address, the host's public key and endpoint, the Disnuts
address inside the network, the pin for the server's HTTPS certificate authority and a login (a
permanent login if NAME already has an account, else a 14-day sign-up invite; `--invite-days`).
It is base64url of compressed JSON with a checksum, so a code that got cut short is caught.
**The code holds the friend's network key and login: send it privately (a text to that one
person, not a group chat) and treat it like a password.** Disnuts never logs it. On the friend's
PC it is saved to `%LOCALAPPDATA%\Disnuts\profile.json`, readable only by that Windows user.
To swap in a new code later: `disnuts use-code`. `disnuts invite` with no name still makes a
web sign-up code as before.

The old way still works: one exe per friend with the profile built in.

```powershell
.\build.ps1                                                    # dist\disnuts.exe (Nuitka)
.\package-for.ps1 alice -Endpoint YOUR.PUBLIC.IP:51820          # -> release\disnuts-alice.exe
```

`package-for.ps1` runs `disnuts add-device` (new keys, next free address, `[Peer]` appended to the
host `.conf` and applied live with `wg syncconf`, one UAC prompt) and `disnuts package` (appends the
friend's profile to a copy of `dist\disnuts.exe`). Host-specific values (endpoint, addresses, keys) live
only in the host's `.conf` and the `devices.json` next to it, never in this repo. The default `.conf`
path is `%LOCALAPPDATA%\Programs\Disnuts\wireguard\disnuts.conf` (or `--conf` / `DISNUTS_WG_CONF`).
**A friend's exe holds their network key and login: send it privately.** (Some file-sharing
services block these per-friend exes as suspicious; a text invite code never gets blocked.)

The server needs HTTPS on its private-network address: in `server.toml` set
`tls_hosts = ["10.x.y.1"]` and `public_url = "https://10.x.y.1:7787"`.

`wireguard.dll` is not in the repo (its license differs): `build.ps1` runs `fetch-wireguard-nt.ps1`,
which downloads a pinned version from download.wireguard.com, checks its SHA-256 and the WireGuard
LLC signature, and the DLL is only bundled into the built exe.


- **No third-party servers.** Disnuts talks only to your own server. Voice and screen share
  go straight between friends' browsers (WebRTC, peer-to-peer).
- **Private network.** The server is meant to be reached over a WireGuard VPN between your
  PCs, never opened to the internet.
- **Small.** Python, aiohttp and SQLite. About 50 MB of RAM and almost no CPU when idle.

## Host a server

### Windows

1. Download `disnuts.exe` (or build it, see below).
2. Run `disnuts.exe serve`. It listens on port 7787 with HTTPS from its own certificate
   authority. Settings: `%APPDATA%\disnuts\server.toml`. Data: `%APPDATA%\disnuts\data\`.
3. Make an invite for each friend: `disnuts.exe invite`. Codes work once and expire.
4. If Windows Firewall asks, allow it on **Private** networks only.

### Debian / Ubuntu

```
sudo ./deploy/install-debian.sh            # port 7787; DISNUTS_PORT=NNNN to change it
sudo disnuts-admin invite                  # make an invite code
```

It installs a systemd service (data in `/var/lib/disnuts`, capped at half a CPU and 512 MB
of RAM). Re-running it upgrades and keeps all data. `deploy/uninstall-debian.sh` removes it.
`setup.sh` is a guided version of the same steps.

The host can do the same from the app, without a terminal: **Invite** (top bar) asks for a name and
shows the code with a Copy button; **Settings > People (host)** lists everyone with **New code** and
**Remove**. These only work for the host account *and* only in Disnuts on the host PC itself
(loopback or the PC's own addresses), so a friend's account can never change the host's network.

### Network

Put the server and your friends on one WireGuard network and add the server's VPN address
to `tls_hosts` and `public_url` in `server.toml`. **Never forward the port on your router.**

## Join as a friend

If the host invited you with a code (the usual way on Windows): download `disnuts.exe` from
[Releases](https://github.com/EDAWG69/disnuts/releases/latest), double-click it, paste the code
they texted you, click **Yes** on the Windows prompt and pick a password. Keep the code private.

Without the built-in network (any device, any browser):

1. Join the host's WireGuard network.
2. Trust the server's certificate once: open `https://<server>:7787/ca.crt` and install it
   (the host can check the fingerprint with `disnuts ca`).
3. Open `https://<server>:7787/` and sign up with your invite code, a name and a password.
   After that, log in from any device with name and password.

On Windows, `disnuts.exe` (double-click, or `disnuts app`) opens the same app in its own
window, and also has a terminal client: `disnuts join`, `chat`, `say`, `send`, `clips`, `get`.
Run `disnuts --help` for the full list.

## Settings, mic help and reconnecting

The gear (or Ctrl+,) opens Settings: microphone and speaker choice with a level meter and a mic test,
voice activity or push to talk (any key, key combo or mouse side button), echo/noise/gain switches,
per-person volume and mute, sound effects (made in code, two packs or off), every keyboard shortcut
(remappable, with conflict warnings), account (password, where you're logged in, log out everywhere)
and Advanced (Opus bitrate/FEC/DTX, screen-share resolution/fps/bitrate/codec, a connection stats
overlay, a local-only debug log). Settings are saved per person on the server and in the browser.
Shortcuts work while the Disnuts window has focus; global in-game hotkeys aren't supported yet.

If the microphone doesn't work, the voice bar shows **NO MIC** with the reason and a fix button. In
the Windows app, **Reset mic permission** reopens the window with a blocked mic permission cleared
(a blocked permission is also cleared at every start). Chat and voice reconnect by themselves after
a network blip or a server restart.

### Messages: reply, edit, delete

Hover a message (or right-click it) to reply, edit, copy or delete it; Up arrow in an empty box
edits your last message. You can edit and delete your own messages and clips; the host can delete
anyone's. Deleting really deletes: the message is removed from the server (and a clip's file from
disk) and disappears from every open window. Edits show "(edited)" and keep no old versions.
Delete asks first; hold Shift to skip the question. **Settings > Privacy** has "Delete all my
messages and clips", and for the host: clear a channel, delete messages older than N days, and an
optional "message deleted" marker (off by default).

### Hotfix folder (host)

Copies of `app.html`, `app.js` or `app.css` placed in the `web` folder next to `server.toml`
(or `web_dir` in it) are served instead of the built-in ones, file by file, with no restart.
Open windows show "A new version of Disnuts is ready" with a Reload button.

## Privacy

Disnuts keeps no access log, no IP addresses, no login history and no "last seen". It does
not record calls. Deleted messages and clips are removed from the server, not hidden; edited messages keep no
old versions. Messages and clips are stored only on the host's server, so the host can
read them; only invite people you trust to host. There is no analytics or telemetry, and the
app makes no requests to anyone but your server.

## Security notes

- Passwords are stored as scrypt hashes; session ids are stored hashed. Wrong passwords are
  rate-limited.
- HTTPS uses a private certificate authority made on the host (`data/tls/ca.crt`). Keep the
  `data/tls` folder private; anyone with the CA key could impersonate the server.
- The first user is the host (admin): they can invite, kick and reset passwords. Changing the
  private network from the app (invite, remove) also requires being on the host PC itself.
- Run it only on a private network. It hasn't had an independent security audit.
- Report vulnerabilities privately, see [SECURITY.md](SECURITY.md).

## Build

Needs Python 3.13 (the version it's tested with) on Windows.

```
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest -q
powershell -ExecutionPolicy Bypass -File .\build.ps1     # makes dist\disnuts.exe and dist\DisnutsSetup.exe
```

The installer step needs Inno Setup 6 (free): `winget install --id JRSoftware.InnoSetup --scope user`.

On Debian you don't need to build anything: `deploy/install-debian.sh` runs from source.
Every push is also built by GitHub Actions (`.github/workflows/build.yml`).

## License

MIT, see [LICENSE](LICENSE). Third-party components are listed in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
