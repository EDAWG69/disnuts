# Disnuts 1.0.0 (draft, not published)

The first release meant for everyday use by a small group: one person hosts, friends join with a
link. Everything runs on your own machines; no outside service is involved in connecting.

## What's in it

- **Voice, screen share, text channels and clips** in one window. Screen share up to 1080p 60 fps
  with game sound. Clips up to 8 GB each (the host can change the limit) play right in the chat.
- **Channels and categories**: create, rename, reorder and delete text channels and named voice rooms.
  The server has its own name and icon.
- **Lean while gaming**: when a game has focus, Disnuts pauses its animations, shows other people's
  streams as small previews and lets go of video you aren't watching, so it uses little CPU.
- **One-click invite links**: anyone the host allows clicks Invite, types a name and sends the link.
  The friend clicks it, installs Disnuts and picks a password. A link works once and expires.
- **Built-in private network**: Disnuts runs its own WireGuard network between the host and
  friends. Nothing to install besides Disnuts, no account anywhere, and the server only answers
  inside that network. Disnuts makes its own HTTPS certificate; the app trusts only that one.
- **Debian/Ubuntu host**: `sudo bash setup.sh` installs the server and its private network next to
  whatever else runs there (it leaves DNS and port 53 alone, so Pi-hole keeps working).
- **Windows installer** (`DisnutsSetup.exe`) with Start menu and desktop shortcuts, the invite link
  handler and a small service so friends don't get an admin prompt on every start.
- **Messages**: reply, edit, delete (really deleted from the server), privacy tools for the host.
- **Settings**: mic and speaker choice with a level meter, voice activity or push to talk,
  remappable shortcuts, sounds, per-person volume.

## Hosting

The host forwards one port on the router: UDP 51820 (or the port setup prints) to the host
machine. Nothing else; never forward TCP 7787.

## Known limits

- **Not code-signed yet.** Windows SmartScreen says "Windows protected your PC": click More info,
  then Run anyway. Check the files against `SHA256SUMS` from the release page.
- **No global hotkeys yet.** Push to talk and mute work only while the Disnuts window has focus.
  Voice activity (the default) works while you're in a game.
- **Windows app only.** Friends on other systems can use Chrome or Edge, but they need to join the
  private network and trust the server's certificate by hand.
- **The host's home address is baked into invites.** If it changes, set the new one
  (`disnuts-admin devices --endpoint NEW.ADDRESS:51820`) and send new invites.
- Not independently security-audited. Run it only for people you trust.

## Upgrading from 0.4

Install `DisnutsSetup.exe` over the old version; saved invites and settings are kept. A Windows
host's `server.toml` keeps its `host = "0.0.0.0"` setting; change it to `"auto"` to listen only on
the private network.
