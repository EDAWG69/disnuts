# Disnuts

A private, self-hosted hangout for a few friends: voice chat, text channels, clip sharing
(up to 8 GB a clip) and screen sharing. One of you runs the server at home (a Debian box or a
Windows PC); everyone else uses the Disnuts app on Windows.

## How it connects

Disnuts runs its own private network (WireGuard) between the host and friends, and makes its own
HTTPS certificate. No outside service, VPN account or certificate install is involved:

- **The host** forwards one port on the router: **UDP 51820** to the host machine. Nothing else.
  Never forward TCP 7787: the Disnuts server only listens on its private-network address (and
  127.0.0.1), not on your LAN or the internet.
- **Friends** install Disnuts on Windows. The app carries the official **WireGuardNT** driver
  library (`wireguard.dll`, signed by WireGuard LLC) and creates a "Disnuts" network adapter with
  that person's own key. Only the private range (e.g. `10.x.y.0/24`) goes through it; normal
  internet traffic does not.
- The app window is Chrome/Edge in app mode with its own profile folder
  (`%LOCALAPPDATA%\Disnuts\browser`) that trusts only the server's own certificate authority
  (pinned by the invite), so the mic and screen share work and the person's normal browser is unchanged.

## Host on Debian / Ubuntu (the usual way)

Copy `disnuts-server.tar.gz` to the box (it can be the one running Pi-hole), then:

```
tar xzf disnuts-server.tar.gz && cd disnuts-server
sudo bash setup.sh
```

`setup.sh` runs `deploy/install-debian.sh`, asks for the box's public address and two names, and
prints an invite link for each person. It is safe to run again (it keeps all data, keys and invites).
What gets installed:

- Python packages in `/opt/disnuts/venv` (exact versions and hashes from `requirements.lock`),
  and `wireguard-tools` from Debian's own repositories.
- The private network: a key, a free `10.x.y.0/24` range and a WireGuard interface called
  `disnuts` (`disnuts-wg.service`). Only WireGuard keys are loaded: no DNS change, nothing on
  port 53, no routes outside that range, so Pi-hole keeps working. The network settings live in
  `/etc/disnuts/wg.env` (root) and `/var/lib/disnuts/wireguard/` (the Disnuts user). When Disnuts
  adds or removes someone, `disnuts-wg-apply.path` applies it without dropping anyone.
- The Disnuts server (`disnuts.service`, data in `/var/lib/disnuts`, capped at half a CPU and
  512 MB of RAM, runs as its own unprivileged user). Its HTTPS certificate covers the private
  address.

Afterwards:

```
sudo disnuts-admin invite NAME                       # invite link + DN1- code for NAME
sudo disnuts-admin devices --endpoint NEW.IP:51820   # your home address changed (then send new invites)
sudo disnuts-admin remove-device NAME                # their key stops working
sudo disnuts-admin kick NAME                         # and their account
sudo disnuts-admin add-slots 6                       # spare slots for in-app invite links
```

`deploy/uninstall-debian.sh` removes it (`--purge` also deletes the data and keys).

## Host on Windows

The Windows host runs the official WireGuard for Windows tunnel from a `.conf`
(`%LOCALAPPDATA%\Programs\Disnuts\wireguard\disnuts.conf`, or `--conf` / `DISNUTS_WG_CONF`) and
`disnuts.exe serve`. Set the private address once in `server.toml`
(`tls_hosts = ["10.x.y.1"]`, `public_url = "https://10.x.y.1:7787"`), then:

```powershell
disnuts invite alice --endpoint YOUR.PUBLIC.IP:51820    # adds alice if new, prints her invite
disnuts devices                                         # who is on the network
disnuts remove-device alice                             # her invite stops working
```

Adding someone edits the `.conf` and applies it live (`wg syncconf`, one UAC prompt). **Settings >
People > Add 5 invite slots** (or `disnuts add-slots 5`) registers spare network spots with one
admin prompt, so members can then invite friends from the app. If Windows Firewall asks, allow
Disnuts on **Private** networks only.

## Invites

`disnuts invite NAME` prints a one-click link (`https://edawg69.github.io/disnuts/join#DN1-...`)
and the same invite as a `DN1-...` code. It holds NAME's network key and address, the host's key
and public address, the server's address inside the network, the pin for its certificate and a
login. **Send it privately (a text to that one person) and treat it like a password.** Disnuts
never logs it. The friend opens the link, clicks **Get Disnuts**, runs `DisnutsSetup.exe`, and
Disnuts opens and picks up the invite (or they paste it). They click **Yes** on the Windows prompt
and pick a password. The first account is the host's.

People already on the server can also click **Invite** in the app (if the host allows it). Those
links work once and expire (48 hours by default); the inviter gets a notice when one is used.

The paste box also accepts a plain sign-up code from `disnuts invite` (no name) together with the
server's address, for a PC that can already reach the server another way.

`DisnutsSetup.exe` installs Disnuts to Program Files with shortcuts and a small background
service so friends don't see an admin prompt on each start (see [SECURITY.md](SECURITY.md)).
The plain `disnuts.exe` still works on its own.

## Other devices

Any device with Chrome or Edge can use the web app, but it has to be on the private network
itself (a WireGuard config from the host) and trust the server's certificate once
(`https://<server>:7787/ca.crt`; check the fingerprint with `disnuts ca` on the host). Then open
`https://<server>:7787/` and sign up with an invite code. `disnuts.exe` also has a terminal client:
`disnuts join`, `chat`, `say`, `send`, `clips`, `get` (`disnuts --help`).

## Server settings (`server.toml`)

- `host = "auto"` (default): listen on 127.0.0.1 and the private-network address only.
  `"0.0.0.0"` (or `disnuts serve --all-interfaces`) listens on every network card, the old behaviour.
- `max_clip_gb = 8`, `clips_total_gb = 100`, `keep_free_gb = 2`: clip size, total clip space and
  disk space kept free. Uploads that don't fit get a plain message saying why.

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
- It listens only on its private network by default. It hasn't had an independent security audit.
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

`package.ps1` then puts the release files in `release\`: `DisnutsSetup.exe`, `disnuts.exe`,
`disnuts-server.tar.gz`, `START-HERE.txt` and `SHA256SUMS.txt`.

On Debian you don't need to build anything: `deploy/install-debian.sh` runs from source.
GitHub Actions runs the tests on every push (`.github/workflows/tests.yml`).

Python packages are pinned: `requirements.lock` (with hashes, used by the Debian install and CI)
and `requirements-pins.txt` (the same versions, for the Windows build). Regenerate both with
`pip-compile --generate-hashes --strip-extras --no-emit-index-url --output-file requirements.lock requirements.txt`.

## License

MIT, see [LICENSE](LICENSE). Third-party components are listed in
[THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md).
