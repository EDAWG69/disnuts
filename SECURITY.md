# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue.

Report privately through GitHub: Security tab > Report a vulnerability.

Include what you found, how to reproduce it, and the version (`disnuts --version`).
We aim to reply within 7 days and to fix confirmed issues before disclosing them.

## Supported versions

Only the latest release gets security fixes.

## Scope

Disnuts is meant to run on a private network (a WireGuard VPN), not on the open
internet. Reports about the server, the web app, logins and sessions, the built-in
HTTPS certificate authority and clip uploads are all in scope.

## Threat model: the easy-join pieces

These are the parts added so a friend can join with one link and no admin prompts.
Each lists what it trusts, what an attacker could try, and what stops them.

### Tunnel service (`DisnutsTunnel`, runs `disnuts.exe tunnel-service` as SYSTEM)

Why it exists: bringing a WireGuard adapter up needs admin. The installer (already
elevated) registers this service once so later starts don't show a UAC prompt.

What it can do: bring **one** Disnuts tunnel up or down. Nothing else: there is no
"run this", no file path, no config text in a request.

- **Who can talk to it.** Named pipe `\\.\pipe\disnuts-tunnel`, created with
  `FILE_FLAG_FIRST_PIPE_INSTANCE` (no other process can squat the name first while the
  service runs) and `PIPE_REJECT_REMOTE_CLIENTS` (local only). ACL: SYSTEM and
  Administrators full, the service itself (owner) full, **interactive users** read/write only
  (no create-instance, no WRITE_DAC). Network logons, services and other non-interactive
  tokens can't open it.
- **What a request may contain.** One JSON line, at most 4 KB, an object with only `op`
  (`up` / `down` / `status`) and optionally `profile`. Any other key, type or op is refused.
  `profile`, if sent, must equal the caller's own path; it is never used to pick a file.
- **Which file it reads.** Always `<caller's LocalAppData>\Disnuts\profile.json`, where
  LocalAppData comes from the caller's own token (impersonation +
  `SHGetKnownFolderPath(token)`), not from anything the caller sends. The file is opened
  **while impersonating the caller**, so Windows checks the caller's rights: a link or
  junction can only point at files that user could already read. At most 32 KB is read.
- **What it accepts from that file.** The profile goes through the same DN1/profile
  validation as the app, then `tunnel.check_wg`: private IPv4 address (/16 to /30), at most
  4 allowed ranges, each private and no wider than /16 (no default route, no public ranges),
  32-byte keys, `host:port` endpoint, numeric keepalive (0-3600) and MTU (1280-1500). Nothing
  from the file reaches a shell or command line: the adapter is driven through
  WireGuardNT's API in-process.
- **Who owns the tunnel.** The first account to bring it up owns it; another account gets
  "in use by another account" and can't change or stop it. The service watches the owning
  app process and takes the tunnel down when it exits.
- **Spoofed server.** The app checks the pipe's server process id against the
  `DisnutsTunnel` service's process id (from the service manager) before sending anything,
  and every call has a timeout, so a fake pipe server can't hang or impersonate it.
- **Replacing the binary.** The service runs `"<Program Files>\Disnuts\disnuts.exe"
  tunnel-service`, quoted. `tunnel-service --install` refuses any exe outside Program Files,
  so the SYSTEM service never points at a user-writable file.
- **What a local user can still do.** Any interactive user can bring up a tunnel to a
  WireGuard server of their choice that routes up to four private ranges (for example
  their own LAN-like range) while their app runs. That's the same power the UAC helper
  gives an admin, minus public routes. Treat the service as "a local user may join a
  private VPN"; if that's not acceptable on a shared PC, an admin can turn it off with
  `sc config DisnutsTunnel start= disabled` (or `disnuts tunnel-service --uninstall`) and the
  app falls back to the UAC prompt.
- **Fallback.** If the service is missing, stopped, or refuses, the app uses the old
  per-start UAC helper (`tunnel-up`), unchanged.

### `disnuts://` link handler

Registered by the installer: `disnuts.exe open-link "<link>"`. The link is parsed as a DN1
invite only (size-capped, strict decode and validation); anything else is ignored. On the
host's own PC it does nothing. If a profile is already saved, Disnuts asks before replacing
it, so a web page can't silently switch someone to another server.

### Clipboard read on first start

The generic exe reads the clipboard once, only when it has no saved profile, and only keeps
text that decodes to a valid DN1 invite (anything else is ignored and never logged or
stored). The paste box is a local page on 127.0.0.1 behind a random path, checks the
`Origin`, and shuts down once an invite is saved or the window is closed.

### Invite links and slots

- `docs/join.html` (GitHub Pages) reads the invite only from `location.hash`, which browsers
  never send to a server, removes it from the address bar right away, and has a CSP of
  `default-src 'none'` with `connect-src 'none'`: no requests, no analytics. The download
  link carries `rel=noreferrer`. A test checks the page makes no request containing the code.
- A link holds a one-time **claim** secret, not a WireGuard key. Claiming (rate limited)
  hands out a fresh key pair from the pool and **retires** the link's own slot at once:
  the server refuses requests from a retired address immediately, and a second claim gets
  "This invite was already used". Expired links are retired by a sweeper.
- Unused slot keys live in `slots.json` next to the host's WireGuard config, readable only
  by the host account, SYSTEM and Administrators, and are never logged.
- Removing a person refuses their logins and their address immediately; dropping their
  WireGuard peer is queued until the host next approves an admin prompt (Add slots / Clean
  up). Until then the peer can still reach the host's tunnel address but every Disnuts
  request from it gets 403.
- Adding slots and removing people only work from the host PC (loopback) and for the host
  account.

### Debian host network (`disnuts-wg.py`, runs as root under systemd)

The Disnuts server runs as the unprivileged `disnuts` user and only edits its own WireGuard
file (`/var/lib/disnuts/wireguard/disnuts.conf`). A root-only helper loads it into the
`disnuts` interface when it changes. It passes only WireGuard keys to `wg` (no `PostUp`,
`DNS`, `Table` or other `wg-quick` lines, so nothing in that file can run a command or change
DNS), takes the interface address from root-owned `/etc/disnuts/wg.env`, drops any peer
range outside the Disnuts network, and refuses the file if it is a link or not owned by
`disnuts`. The server listens only on 127.0.0.1 and its private-network address.

### Plain sign-up codes in the first-run box

A plain code comes with a server address and no network key. Disnuts fetches that server's
own CA certificate once and pins it (trust on first use), so the app window trusts that
server only. Use a DN1 invite where possible: its pin comes from the host.

### Avatars

Uploads are capped at 64 KB, must start with PNG/JPEG/WebP magic bytes, are stored as
`data/avatars/<user id>.img` (no user-chosen names), and are served to logged-in members
only with `nosniff` and a sandboxing CSP.
