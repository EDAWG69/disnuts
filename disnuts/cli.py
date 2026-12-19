"""`disnuts` command line, plus a simple menu when started with no arguments."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from datetime import datetime

from . import __version__, client
from .config import DEFAULT_PORT, home, load_client_config, load_server_config, set_home

RELEASES_URL = "https://github.com/EDAWG69/disnuts/releases/latest"


# ---- host-side admin (talks to the local database directly) ----------------------
def _db():
    from .db import DB
    cfg = load_server_config()
    return cfg, DB(cfg.db_path)


def cmd_invite(args):
    if getattr(args, "name", None):
        cmd_invite_device(args)
        return
    from .config import base_url
    cfg, db = _db()
    minutes = args.minutes if args.minutes else cfg.invite_minutes
    code, expires = db.create_invite(minutes)
    db.close()
    base = base_url(cfg)
    print(f"Invite code: {code}")
    print(f"(single use, expires at {datetime.fromtimestamp(expires):%H:%M})")
    print()
    print(f"For the Disnuts app (paste this whole line into its first-start box):  {base} {code}")
    print(f"In a browser instead: open {base}/ , pick 'Sign up', and enter the code, a name and a password.")
    print(f"(Command-line join instead: disnuts join {base} {code} --name <their-name>)")


def cmd_reset_password(args):
    _, db = _db()
    pw = db.reset_password(args.name)
    db.close()
    if not pw:
        raise SystemExit(f"No user named {args.name!r}. See `disnuts users`.")
    print(f"Temporary password for {args.name}: {pw}")
    print("They log in with it and must pick a new one right away. Their other logins were ended.")


def cmd_ca(args):
    from .tls import ca_fingerprint, ensure_ca
    cfg = load_server_config()
    ensure_ca(cfg.tls_dir)
    src = cfg.tls_dir / "ca.crt"
    print(f"Disnuts certificate authority: {src}")
    print(f"SHA-256 fingerprint: {ca_fingerprint(cfg.tls_dir)}")
    if args.out:
        from pathlib import Path
        Path(args.out).write_bytes(src.read_bytes())
        print(f"Copied to {args.out}")
    elif args.pem:
        print()
        print(src.read_text(encoding="ascii"))
    print()
    print("Install it once on each device as a trusted root certificate:")
    print("  Windows: double-click the .crt > Install Certificate > Current User >")
    print("           'Place all certificates in' > Trusted Root Certification Authorities.")
    print("  Android: Settings > Security > Encryption & credentials > Install a certificate > CA certificate.")
    print("  iPhone:  open the file, Settings > Profile Downloaded > Install, then")
    print("           Settings > General > About > Certificate Trust Settings > turn it on.")
    print("  Debian:  copy to /usr/local/share/ca-certificates/disnuts.crt && sudo update-ca-certificates")


def cmd_publish_update(args):
    """(host) Offer an installer to every friend's app: they download it in the background and show
    "Update ready"; each person still approves the install (Windows' admin prompt)."""
    from pathlib import Path
    from . import appupdate
    cfg = load_server_config()
    version = args.version
    if not version:
        from . import __version__
        version = __version__
    try:
        info = appupdate.publish(cfg.data_dir, Path(args.setup), version)
    except (OSError, ValueError) as e:
        raise SystemExit(f"Couldn't publish the update: {e}")
    print(f"Published Disnuts {info['version']} ({info['size'] / 1e6:.1f} MB, SHA-256 {info['sha256'][:16]}...).")
    print("Friends' apps pick it up within a few hours, or the next time they open Disnuts.")


def cmd_users(args):
    _, db = _db()
    users = db.list_users()
    db.close()
    if not users:
        print("No users yet. Make an invite with `disnuts invite`.")
        return
    print(f"{'name':<24} {'joined':<17} {'password':<9} {'role':<5} shown as")
    for u in users:
        print(f"{u['name']:<24} {client.fmt_time(u['created_at'], True):<17} "
              f"{'set' if u['has_password'] else 'NOT SET':<9} {'host' if u['is_admin'] else '':<5} "
              f"{u['display_name'] or ''}".rstrip())


def cmd_kick(args):
    _, db = _db()
    ok = db.kick(args.name)
    db.close()
    if not ok:
        raise SystemExit(f"No user named {args.name!r}.")
    print(f"Removed {args.name}. Their login no longer works (live sessions drop within ~5 seconds).")


def cmd_serve(args):
    from .server import run_server
    cfg = load_server_config()
    if args.port:
        cfg.port = args.port
    if args.normal_priority:
        cfg.low_priority = False
    if args.http:
        cfg.tls = False
    if getattr(args, "all_interfaces", False):
        cfg.host = "0.0.0.0"
    run_server(cfg)


# ---- client commands --------------------------------------------------------------
def cmd_join(args):
    r = asyncio.run(client.join(args.server, args.code, args.name))
    print(f"Joined {r['server']} as {r['name']}. Try: disnuts chat")


def cmd_chat(args):
    asyncio.run(client.chat(args.channel, args.history))


def cmd_say(args):
    asyncio.run(client.say(args.channel, args.text))


def cmd_channels(args):
    for c in asyncio.run(client.channels()):
        print(f"#{c['channel']:<20} {c['messages']:>6} messages   last {client.fmt_time(c['last_at'], True)}")


def print_channels(st: dict):
    cats = {c["id"]: c["name"] for c in st["categories"]}
    groups: dict = {}
    for c in st["channels"]:
        groups.setdefault(c["category_id"], []).append(c)
    order = [None] + [c["id"] for c in st["categories"]]
    print(f"{st['server']['name']}")
    for gid in order:
        rows = groups.get(gid, [])
        print(f"\n  {cats[gid].upper() if gid else '(no category)'}")
        for c in rows:
            mark = "#" if c["kind"] == "text" else "~"
            extra = f"{c['messages']} messages" if c["kind"] == "text" else "voice"
            topic = f"  - {c['topic']}" if c.get("topic") else ""
            print(f"    {mark}{c['name']:<24} {extra}{topic}")


def cmd_channel(args):
    a = args.action
    if a == "list":
        print_channels(asyncio.run(client.channel_state()))
    elif a == "create":
        c = asyncio.run(client.create_channel(args.name, "voice" if args.voice else "text", args.category, args.topic or ""))
        print(f"Made {'voice' if c['kind'] == 'voice' else 'text'} channel {c['name']}.")
    elif a == "rename":
        changes = {}
        if args.new_name:
            changes["name"] = args.new_name
        if args.topic is not None:
            changes["topic"] = args.topic
        if args.category is not None:
            changes["category_id"] = args.category or None
        if args.position is not None:
            changes["position"] = args.position
        if not changes:
            raise SystemExit("Nothing to change: give a new name, --topic, --category or --position.")
        c = asyncio.run(client.update_channel(args.name, **changes))
        print(f"Saved {c['name']}.")
    elif a == "delete":
        if not args.yes and input(f"Delete {args.name} and every message in it? Type yes: ").strip().lower() != "yes":
            print("Kept it.")
            return
        r = asyncio.run(client.delete_channel(args.name))
        print(f"Deleted {r['deleted']} ({r['messages']} messages).")


def cmd_category(args):
    a = args.action
    if a == "create":
        print(f"Made category {asyncio.run(client.create_category(args.name))['name']}.")
    elif a == "rename":
        changes = {"name": args.new_name} if args.new_name else {}
        if args.position is not None:
            changes["position"] = args.position
        if not changes:
            raise SystemExit("Nothing to change: give a new name or --position.")
        print(f"Saved category {asyncio.run(client.update_category(args.name, **changes))['name']}.")
    elif a == "delete":
        asyncio.run(client.delete_category(args.name))
        print(f"Deleted category {args.name}. Its channels are still there, without a category.")


def cmd_server(args):
    if args.action == "rename":
        print(f"This server is now called {asyncio.run(client.rename_server(args.name))['name']}.")
    elif args.action == "icon":
        if not (args.file or args.remove):
            raise SystemExit("Give a picture file (PNG, JPEG or WebP), or --remove.")
        s = asyncio.run(client.server_icon(None if args.remove else args.file))
        print("Icon saved." if s["icon"] else "Icon removed.")


def cmd_send(args):
    clip = asyncio.run(client.send_file(args.file, args.channel))
    print(f"Sent. Clip id {clip['id']} ({client.fmt_size(clip['size'])}), posted in #{clip['channel']}.")
    print(f"Others can download it with: disnuts get {clip['id']}")


def cmd_clips(args):
    cl = asyncio.run(client.clips(args.limit))
    if not cl:
        print("No clips yet. Share one with: disnuts send <file>")
        return
    print(f"{'id':<9} {'size':>9}  {'when':<16} {'from':<12} file")
    for c in cl:
        print(f"{c['id']:<9} {client.fmt_size(c['size']):>9}  {client.fmt_time(c['created_at'], True):<16} "
              f"{c['uploader']:<12} {c['filename']}")


def cmd_get(args):
    dest = asyncio.run(client.get_clip(args.id, args.out))
    print(f"Saved {dest} (checksum OK)")


def cmd_whoami(args):
    c = load_client_config()
    print(f"Disnuts {__version__}")
    print(f"settings folder: {home()}")
    if c.get("token"):
        print(f"joined {c['server']} as {c['name']}")
    else:
        print("not joined to any server yet")


def cmd_set_server(args):
    from .config import normalize_server_url, save_client_config
    c = load_client_config()
    if not c.get("token"):
        raise SystemExit("Not joined to a server yet: use `disnuts join` instead.")
    raw = args.server.strip()
    c["server"] = normalize_server_url(raw)
    if "://" not in raw or raw.startswith("https://"):
        https = "https://" + c["server"].split("://", 1)[1]
        ca = asyncio.run(client.fetch_ca(https))
        if ca:
            c["server"], c["ca"] = https, ca
            print(f"Server certificate authority fingerprint: {client.ca_fingerprint_of(ca)}")
    save_client_config(c)
    print(f"Now using {c['server']} (same login as {c['name']}).")


def hangout_url(server: str, code: str, https_url: str | None, local_ips: set[str]) -> tuple[str, str | None]:
    """Pick the page address for `disnuts hangout`. Returns (url, warning or None).

    Browsers only allow the mic and screen share on HTTPS or localhost, so:
      1. the server's HTTPS address (built-in certificate, or `public_url`) when it has one,
      2. the login's own address when it is already https (also when that server runs on this PC:
         an HTTPS server doesn't answer plain http, so http://localhost would never load),
      3. http://localhost:<port> when a plain-http server runs on this PC,
      4. otherwise the plain http address, with a note about the Chrome flag.
    """
    from urllib.parse import urlsplit
    parts = urlsplit(server)
    port = parts.port or DEFAULT_PORT
    if https_url:
        return f"{https_url.rstrip('/')}/hangout#t={code}", None
    if server.startswith("https://"):
        return f"{server.rstrip('/')}/hangout#t={code}", None
    if (parts.hostname or "") in local_ips:
        return f"http://localhost:{port}/hangout#t={code}", None
    return f"{server.rstrip('/')}/hangout#t={code}", (
        "The server has no HTTPS yet, so the browser will block the mic and screen share on this address.\n"
        "Fix (Chrome/Edge): open chrome://flags/#unsafely-treat-insecure-origin-as-secure, add\n"
        f"  {parts.scheme}://{parts.netloc}\n"
        "set it to Enabled, relaunch the browser, then run `disnuts hangout` again.")


def cmd_hangout_for(name: str, remember: bool = False):
    """Host only: a one-time hangout link for a friend (works with any disnuts.exe version)."""
    from .config import base_url
    from .hangout import HOST_CODE_SECONDS
    cfg, db = _db()
    user = db.user_by_name(name)
    if not user:
        db.close()
        raise SystemExit(f"No user named {name!r}. See `disnuts users`.")
    if remember:
        # A permanent login link: gives the user a fresh token (their old login stops working).
        import secrets
        from .db import sha
        token = secrets.token_urlsafe(32)
        db.conn.execute("UPDATE users SET token_hash=? WHERE id=?", (sha(token), user["id"]))
        db.close()
    else:
        code = db.create_hangout_code(user["id"], HOST_CODE_SECONDS)
        db.close()
    base = base_url(cfg)
    https = base.startswith("https://")
    if remember:
        print(f"Permanent login link for {user['name']} (keeps them logged in; `disnuts kick {user['name']}` revokes it):")
        print(f"  {base}/#k={token}")
    else:
        print(f"Login link for {user['name']} (works once, for {HOST_CODE_SECONDS // 60} minutes):")
        print(f"  {base}/#t={code}")
    if not https:
        print()
        print("HTTPS is off, so they must first allow this address in Chrome/Edge:")
        print("  chrome://flags/#unsafely-treat-insecure-origin-as-secure  ->  add " + base + "  ->  Enabled  ->  Relaunch")


def cmd_hangout(args, page: str = "hangout"):
    if getattr(args, "for_user", None):
        cmd_hangout_for(args.for_user, getattr(args, "remember", False))
        return
    from .tls import local_names
    c = client.require_login()
    r = asyncio.run(client.api("POST", "/api/hangout/code", c))
    url, warning = hangout_url(c["server"], r["code"], r.get("https_url"), local_names())
    if page == "app":   # the full app: same one-time code, logs this window in with a cookie
        url = url.replace("/hangout#t=", "/#t=", 1)
    if warning:
        print(warning)
        print()
    print(f"Opening {'Disnuts' if page == 'app' else 'the hangout'} (the link works once, for 2 minutes):")
    print(f"  {url}")
    if not getattr(args, "no_browser", False):
        if page == "app":
            from .appwindow import pin_from_pem
            open_app_window(url, pin=pin_from_pem(c.get("ca")), tray=getattr(args, "tray", False),
                            force_browser=getattr(args, "browser_mode", False))
        else:
            open_app_window(url, force_browser=True)


def open_app_window(url: str, pin: str | None = None, tray: bool = False, force_browser: bool = False):
    """Open url in Disnuts' own window: WebView2 on Windows (blocks until Quit), else Chrome or Edge in
    app mode (no tabs/address bar), else the default browser."""
    import os, subprocess, webbrowser
    from .appwindow import WEBVIEW, WindowSpec, choose_window, launch_after
    if choose_window(force_browser)[0] == WEBVIEW:
        from urllib.parse import urlsplit
        from .connect import claim_window
        from .webshell import ShellUnavailable, run_shell
        inst = claim_window()
        if inst is None:
            print("Disnuts is already open: bringing its window to the front.")
            return
        u = urlsplit(url)
        try:
            from .selfupdate import updater_for
            server_url = f"{u.scheme}://{u.netloc}"
            result = run_shell(WindowSpec(url=url, server_url=server_url, pin=pin, start_hidden=tray),
                               updater_for(server_url, pin), instance=inst)
            launch_after(result.after)
            return
        except ShellUnavailable as e:
            print(f"The Disnuts window couldn't start ({e}); using Chrome or Edge instead.")
        finally:
            inst.release()
    pf = [os.environ.get(k, "") for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    candidates = [os.path.join(p, *rel) for p in pf if p for rel in (
        ("Google", "Chrome", "Application", "chrome.exe"),
        ("Microsoft", "Edge", "Application", "msedge.exe"))]
    for exe in candidates:
        if os.path.exists(exe):
            try:
                from .connect import window_creationflags   # below-normal priority: the game comes first
                subprocess.Popen([exe, f"--app={url}", "--window-size=1400,900"], creationflags=window_creationflags())
                return
            except OSError:
                pass
    webbrowser.open(url)


def cmd_voice(args):
    cmd_hangout(args)


def _host_port():
    from .config import load_server_config
    try:
        return load_server_config(create=False).port
    except Exception:
        return None


def cmd_app(args):
    """Open the Disnuts app in its own window: logged in via this PC's saved login, or the host's local server."""
    from .config import server_config_path
    from urllib.parse import urlsplit
    c = load_client_config()
    login_port = urlsplit(c["server"]).port if c.get("token") and c.get("server") else None
    if server_config_path().exists() and (login_port is None or login_port == _host_port()):
        # This PC is the host: open localhost, logged in as this PC's user via a one-time code.
        from .hangout import CODE_SECONDS
        cfg, db = _db()
        user = db.user_by_name(c.get("name", "")) if c.get("name") else None
        code = db.create_hangout_code(user["id"], CODE_SECONDS) if user else None
        db.close()
        url = f"{'https' if cfg.tls else 'http'}://localhost:{cfg.port}/" + (f"#t={code}" if code else "")
        print(f"Opening {url.split('#')[0]}")
        if not getattr(args, "no_browser", False):
            pin = None
            if cfg.tls and (cfg.tls_dir / "ca.crt").exists():
                from .appwindow import pin_from_pem
                pin = pin_from_pem((cfg.tls_dir / "ca.crt").read_bytes())
            open_app_window(url, pin=pin, tray=getattr(args, "tray", False),
                            force_browser=getattr(args, "browser_mode", False))
        return
    if c.get("token"):
        cmd_hangout(args, page="app")
        return
    raise SystemExit("Not joined to a server yet. Open the address the host gave you in a browser and sign up.")



# ---- private network (WireGuard) -----------------------------------------------------------
def _registry(args):
    from .wg import Registry, default_conf_path
    reg = Registry(args.conf or default_conf_path())
    changed = False
    for key in ("endpoint", "server_url", "interface"):
        val = getattr(args, key, None)
        if val:
            reg.settings[key] = val
            changed = True
    reg.settings.setdefault("interface", reg.conf.stem)
    if changed and reg.path.parent.exists():
        reg.save()
    return reg


def _apply_or_elevate(reg) -> bool:
    """Apply the conf to the running tunnel: directly when admin, else via one UAC prompt.
    On a Linux host the root network service applies it; this only waits for it."""
    from .wg import apply_conf
    if os.name != "nt":
        try:
            apply_conf(reg.conf, reg.settings["interface"])
        except SystemExit as e:
            print(f"NOT applied yet. {e.code}")
            return False
        print(f"Applied to the private network '{reg.settings['interface']}'.")
        return True
    from .tunnel import is_admin, run_elevated
    if is_admin():
        apply_conf(reg.conf, reg.settings["interface"])
        print(f"Applied to the running tunnel '{reg.settings['interface']}'.")
        return True
    print("Applying it to the running tunnel needs admin: click Yes on the Windows prompt...")
    try:
        code = run_elevated(["apply-wg", "--conf", str(reg.conf)], wait=True)
    except PermissionError:
        code = 1
    if code:
        print(f'NOT applied yet. From an admin terminal run:  disnuts apply-wg --conf "{reg.conf}"')
        return False
    print(f"Applied to the running tunnel '{reg.settings['interface']}'.")
    return True


def cmd_add_device(args):
    reg = _registry(args)
    existed = args.name.lower() in reg.devices
    dev = reg.add(args.name)
    print(f"{'Already had' if existed else 'Added'} device {dev['name']}: {dev['ip']}  (public key {dev['public_key']})")
    if not existed and not args.no_apply:
        _apply_or_elevate(reg)


def cmd_remove_device(args):
    reg = _registry(args)
    dev = reg.remove(args.name)
    if not dev:
        raise SystemExit(f"No device named {args.name!r}. See `disnuts devices`.")
    print(f"Removed device {dev['name']} ({dev['ip']}). Their invite code and any disnuts-{dev['name']}.exe "
          "can no longer connect.")
    if not args.no_apply:
        _apply_or_elevate(reg)


def cmd_add_slots(args):
    """Host: register invite slots so members can invite friends without an admin prompt here."""
    from .hostadmin import HostError, apply_pending
    from .slots import SlotError, SlotPool
    reg = _registry(args)
    pool = SlotPool(reg.conf)
    try:
        new = pool.add(reg, args.count)
    except SlotError as e:
        raise SystemExit(str(e))
    print(f"Added {len(new)} invite slots to {reg.conf}.")
    if args.no_apply:
        print("Not applied yet: they become usable after `disnuts apply-wg` (as admin) or the next Add slots.")
        return
    try:
        ok = apply_pending(pool, reg)
    except HostError as e:
        raise SystemExit(str(e))
    c = pool.counts()
    print(f"Free invite slots: {c['free']}" + ("" if ok else " (the new ones work once the change is applied)"))


def cmd_slots(args):
    from .slots import SlotPool
    reg = _registry(args)
    c = SlotPool(reg.conf).counts()
    print(f"invite slots: {c['free']} free, {c['invite']} in open invites, {c['member']} in use by people, "
          f"{c['retired']} waiting to be removed, {c['unapplied']} not applied yet")
    if c["pending_cleanup"]:
        print("Removed people are already refused; `disnuts add-slots` or Settings > People > Clean up "
              "drops their network keys for good.")


def cmd_devices(args):
    reg = _registry(args)
    info = reg.info()
    print(f"conf: {reg.conf}   server {info['address']} on {info['network']}")
    for k in ("endpoint", "server_url", "interface"):
        print(f"  {k}: {reg.settings.get(k) or '(not set)'}")
    for d in reg.devices.values():
        print(f"  {d['name']:<20} {d['ip']}")


def cmd_apply_wg(args):
    from .wg import apply_conf
    reg = _registry(args)
    if os.name != "nt":
        apply_conf(reg.conf, reg.settings["interface"])
        print(f"Applied {reg.conf} to the private network '{reg.settings['interface']}'.")
        return
    from .tunnel import is_admin
    if not is_admin():
        raise SystemExit("This needs admin: open Terminal (Admin) and run it again.")
    apply_conf(reg.conf, reg.settings["interface"])
    print(f"Applied {reg.conf} to the running tunnel '{reg.settings['interface']}'.")


def _friend_profile(args) -> tuple[dict, dict, list[str], float | None]:
    """Host: NAME's profile (network key + address, host key + endpoint, server URL, CA pin, login).
    Returns (device, profile, summary lines, login expiry or None)."""
    import secrets
    import time
    from .db import sha
    from .tls import ensure_ca
    from .wg import make_profile
    reg = _registry(args)
    dev = reg.devices.get(args.name.lower())
    if not dev:
        raise SystemExit(f"No device named {args.name!r}: run `disnuts add-device {args.name}` first.")
    info = reg.info()
    s = dict(reg.settings)
    if not s.get("endpoint"):
        raise SystemExit("Set the public address once: --endpoint YOUR.PUBLIC.IP:" + str(info.get("listen_port") or 51820))
    cfg, db = _db()
    if not s.get("server_url"):
        s["server_url"] = cfg.public_url or f"https://{info['address']}:{cfg.port}"
    if not s["server_url"].startswith("https://"):
        db.close()
        raise SystemExit("server_url must be https:// (the app window needs HTTPS for the mic).")
    ensure_ca(cfg.tls_dir)
    ca_pem = (cfg.tls_dir / "ca.crt").read_bytes()
    user = db.user_by_name(args.name)
    expires = None
    if user:
        token = secrets.token_urlsafe(32)   # a fresh permanent login (`disnuts kick NAME` revokes it)
        db.conn.execute("UPDATE users SET token_hash=? WHERE id=?", (sha(token), user["id"]))
        login = {"token": token}
        how = f"logs in as {user['name']} (asked to pick a password if none is set; their older login stops working)"
    else:
        code, expires = db.create_invite(args.invite_days * 24 * 60)
        login = {"invite": code}
        how = f"opens the sign-up form with an invite filled in (valid {args.invite_days:g} days)"
    db.close()
    profile = make_profile(dev, info, s, ca_pem, login)
    lines = [f"network address {dev['ip']}, server {s['server_url']}, endpoint {s['endpoint']}",
             f"first start {how}"]
    return dev, profile, lines, expires


def cmd_package(args):
    """Host: make disnuts-NAME.exe = this exe + NAME's network profile and login (see package-for.ps1)."""
    from pathlib import Path
    from .wg import embed_profile
    dev, profile, lines, _ = _friend_profile(args)
    src = Path(args.exe) if args.exe else Path(sys.executable)
    out = Path(args.out or f"disnuts-{dev['name']}.exe")
    embed_profile(src, out, profile)
    print(f"Built {out.resolve()}")
    for line in lines:
        print(f"  {line}")
    print("  Treat this file like a password: it holds their network key and login.")


def cmd_invite_device(args):
    """Host: `disnuts invite NAME`: add NAME to the network if new, then print their text invite code."""
    from .invitecode import copy_to_clipboard, encode, link_for
    reg = _registry(args)
    if args.name.lower() not in reg.devices:
        dev = reg.add(args.name)
        print(f"Added device {dev['name']}: {dev['ip']}")
        if not args.no_apply:
            _apply_or_elevate(reg)
    dev, profile, lines, expires = _friend_profile(args)
    code = encode(profile, expires)
    print()
    print(f"One-click link (send it privately): {link_for(code)}")
    print()
    print(f"Invite code for {dev['name']}. Send it privately, e.g. by text: it holds their network key")
    print("and login, so treat it like a password (don't post it in a group chat or anywhere public).")
    print()
    print(code)
    print()
    if not args.no_clipboard and copy_to_clipboard(code):
        print("(Copied to the clipboard.)")
    print(f"They download disnuts.exe from {RELEASES_URL}, run it and paste the code.")
    for line in lines:
        print(f"  {line}")
    print(f"Cut them off any time: disnuts remove-device {dev['name']}")


def cmd_use_code(args):
    """Friend: save a pasted invite code (replacing any saved one) and connect."""
    from .invitecode import InviteError, first_run, save_profile
    from .joinparse import profile_from_text
    if args.code:
        try:
            profile = profile_from_text(" ".join(args.code))
        except InviteError as e:
            raise SystemExit(str(e))
        where = save_profile(profile)
        print(f"Invite OK{': you are ' + profile['name'] if profile.get('name') else ''}. Saved in {where.parent}.")
        if profile.get("note"):
            print(profile["note"])
    elif not first_run(ask=_ask_raw):
        return
    if args.no_connect or os.name != "nt":
        return
    from .connect import connect
    raise SystemExit(connect())


def cmd_tunnel_up(args):
    from .connect import tunnel_up
    tunnel_up(args.parent, args.profile, args.adapter)


def cmd_tunnel_service(args):
    from . import tunsvc
    if args.install:
        from .connect import exe_path
        print("Registered:", tunsvc.install_service(exe_path()))
    elif args.uninstall:
        tunsvc.uninstall_service()
    else:
        tunsvc.run_service()


def cmd_open_link(args):
    """disnuts://... (and plain join links): the link handler DisnutsSetup registers."""
    from .config import server_config_path
    from .firstrun import friendly, hide_console, message_box
    from .invitecode import InviteError, decode, load_saved_profile, save_profile
    hide_console()
    if server_config_path().exists():
        message_box("This PC runs its own Disnuts server, so invites are for your friends' PCs.")
        return
    try:
        profile = decode(args.url or "")
    except InviteError as e:
        message_box(friendly(e))
        return
    old = load_saved_profile()
    if old and old.get("wg", {}).get("private_key") != profile["wg"]["private_key"] and not _confirm_switch(profile):
        return
    save_profile(profile)
    if os.name == "nt":
        from .connect import connect
        raise SystemExit(connect())


def _confirm_switch(profile: dict) -> bool:
    """A link must never quietly replace someone's Disnuts with another server: ask first."""
    import ctypes
    who = profile.get("from") or "someone"
    text = (f"{who} invited you to their Disnuts.\n\nUse this invite instead of the Disnuts you have now? "
            "Your current one will stop working on this PC.")
    try:
        return ctypes.windll.user32.MessageBoxW(None, text, "Disnuts", 0x4 | 0x20 | 0x100 | 0x10000) == 6  # YES
    except Exception:
        return False


def cmd_connect(args):
    from .connect import connect
    raise SystemExit(connect(args.profile, args.no_browser, force_browser=getattr(args, "browser_mode", False),
                             tray=getattr(args, "tray", False)))

# ---- menu (double-click) ---------------------------------------------------------------
def _ask_raw(prompt: str) -> str:
    return input(prompt)


def _ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def menu():
    while True:
        c = load_client_config()
        print()
        print(f"=== Disnuts {__version__} ===")
        print(f"  {'Joined ' + c['server'] + ' as ' + c['name'] if c.get('token') else 'Not joined to a server yet'}")
        print()
        print("  1) Open chat")
        print("  2) Join a server with an invite code")
        print("  3) Send a clip")
        print("  4) List and download clips")
        print("  5) Start the server (host only)")
        print("  6) Make an invite code (host only)")
        print("  7) Open the Disnuts app (chat, voice, screen share)")
        print("  0) Quit")
        choice = _ask("> ")
        try:
            if choice in ("0", "q") or (choice == "" and not sys.stdin.isatty()):
                return
            elif choice == "1":
                ch = _ask("Channel [general]: ") or "general"
                asyncio.run(client.chat(ch.lstrip("#")))
            elif choice == "2":
                server = _ask("Server address (from the host, e.g. 100.x.y.z): ")
                code = _ask("Invite code: ")
                name = _ask("Your name: ")
                if server and code and name:
                    r = asyncio.run(client.join(server, code, name))
                    print(f"Joined {r['server']} as {r['name']}. Opening the hangout...")
                    try:
                        cmd_hangout(argparse.Namespace())
                    except Exception as e:
                        print(f"Couldn't open the hangout: {e}")
            elif choice == "3":
                path = _ask("Drag the file into this window (or type its path), then press Enter:\n").strip('"').strip("'")
                ch = _ask("Channel [general]: ") or "general"
                if path:
                    clip = asyncio.run(client.send_file(path, ch.lstrip("#")))
                    print(f"Sent. Clip id {clip['id']}.")
            elif choice == "4":
                cmd_clips(argparse.Namespace(limit=20))
                cid = _ask("Clip id to download (Enter to skip): ")
                if cid:
                    dest = asyncio.run(client.get_clip(cid, str(_downloads())))
                    print(f"Saved {dest} (checksum OK)")
            elif choice == "5":
                print("Starting the server. Close this window or press Ctrl+C to stop it.")
                cmd_serve(argparse.Namespace(port=None, normal_priority=False, http=False, all_interfaces=False))
            elif choice == "6":
                cmd_invite(argparse.Namespace(minutes=None))
            elif choice == "7":
                cmd_app(argparse.Namespace(no_browser=False))
        except SystemExit as e:
            if e.code not in (None, 0):
                print(f"\n{e.code}")
        except KeyboardInterrupt:
            print()


def _downloads():
    from pathlib import Path
    d = Path.home() / "Downloads"
    return d if d.is_dir() else Path.cwd()


# ---- argparse ------------------------------------------------------------------------------
def window_opts(s):
    # SUPPRESS: given before the command (disnuts --browser app) or after it (disnuts app --browser)
    s.add_argument("--browser", dest="browser_mode", action="store_true", default=argparse.SUPPRESS,
                   help="Chrome/Edge app mode instead of Disnuts' own window (Windows)")
    s.add_argument("--tray", action="store_true", default=argparse.SUPPRESS, help="start in the tray, no window")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="disnuts", description="Disnuts: private chat, voice and clip sharing for friends on a private VPN.")
    p.add_argument("--version", action="version", version=f"disnuts {__version__}")
    p.add_argument("--home", help="settings/data folder (default: %%APPDATA%%\\disnuts or ~/.local/share/disnuts)")
    p.add_argument("--browser", dest="browser_mode", action="store_true",
                   help="open Disnuts in Chrome/Edge app mode instead of its own window (Windows)")
    p.add_argument("--tray", action="store_true", help="start in the tray with no window (Start with Windows uses this)")
    sub = p.add_subparsers(dest="cmd", metavar="command")

    s = sub.add_parser("serve", help="run the server (host)")
    s.add_argument("--port", type=int, help=f"port (default from server.toml, normally {DEFAULT_PORT})")
    s.add_argument("--normal-priority", action="store_true", help="don't lower CPU priority")
    s.add_argument("--all-interfaces", action="store_true",
                   help="listen on every network card (0.0.0.0), not only 127.0.0.1 and the private network")
    s.add_argument("--http", action="store_true", help="plain HTTP, no certificate (local testing only)")
    s.set_defaults(func=cmd_serve)

    s = sub.add_parser("invite", help="(host) invite NAME: text code for the generic disnuts.exe; "
                                      "no NAME: a sign-up code for the web page")
    s.add_argument("name", nargs="?", help="friend/device name: adds them to the private network if new "
                                           "and prints the code to send them privately")
    s.add_argument("--minutes", type=float, help="(no NAME) how long the sign-up code stays valid (default 30)")
    s.add_argument("--invite-days", type=float, default=14, help="(NAME without an account) sign-up validity")
    s.add_argument("--no-apply", action="store_true", help="(new NAME) only edit the .conf; apply later with apply-wg")
    s.add_argument("--no-clipboard", action="store_true", help="don't copy the code to the clipboard")
    s.set_defaults(func=cmd_invite)

    s = sub.add_parser("users", help="list users (host)")
    s.set_defaults(func=cmd_users)

    s = sub.add_parser("publish-update", help="(host) offer an installer to every friend's app")
    s.add_argument("setup", help="the installer, e.g. dist\\DisnutsSetup.exe")
    s.add_argument("--version", help="its version (default: this program's own version)")
    s.set_defaults(func=cmd_publish_update)

    s = sub.add_parser("reset-password", help="give a user a temporary password (host)")
    s.add_argument("name")
    s.set_defaults(func=cmd_reset_password)

    s = sub.add_parser("ca", help="show/export the server's HTTPS certificate authority (host)")
    s.add_argument("--out", help="copy ca.crt to this file")
    s.add_argument("--pem", action="store_true", help="print the certificate text")
    s.set_defaults(func=cmd_ca)

    s = sub.add_parser("app", help="open the Disnuts app in its own window")
    s.add_argument("--no-browser", action="store_true", help="just print the link")
    window_opts(s)
    s.set_defaults(func=cmd_app)

    s = sub.add_parser("kick", help="remove a user (host)")
    s.add_argument("name")
    s.set_defaults(func=cmd_kick)

    s = sub.add_parser("join", help="join a server with an invite code")
    s.add_argument("server", help="host address, e.g. 100.101.102.103 or http://100.101.102.103:7787")
    s.add_argument("code")
    s.add_argument("--name", required=True)
    s.set_defaults(func=cmd_join)

    s = sub.add_parser("chat", help="live chat in the terminal")
    s.add_argument("channel", nargs="?", default="general")
    s.add_argument("--history", type=int, default=50, help="past messages to show")
    s.set_defaults(func=cmd_chat)

    s = sub.add_parser("say", help="post one message")
    s.add_argument("channel")
    s.add_argument("text")
    s.set_defaults(func=cmd_say)

    s = sub.add_parser("channels", help="list channels")
    s.set_defaults(func=cmd_channels)

    s = sub.add_parser("channel", help="list, create, rename or delete channels")
    cs = s.add_subparsers(dest="action", metavar="action", required=True)
    c = cs.add_parser("list", help="channels and categories")
    c = cs.add_parser("create", help="make a channel")
    c.add_argument("name")
    c.add_argument("--voice", action="store_true", help="a voice channel (default: text)")
    c.add_argument("--category", help="put it in this category")
    c.add_argument("--topic")
    c = cs.add_parser("rename", help="rename, change topic, move or reorder a channel")
    c.add_argument("name")
    c.add_argument("new_name", nargs="?")
    c.add_argument("--topic")
    c.add_argument("--category", help='move into this category ("" = no category)')
    c.add_argument("--position", type=int, help="place in its list, 0 = top")
    c = cs.add_parser("delete", help="delete a channel and every message in it")
    c.add_argument("name")
    c.add_argument("--yes", action="store_true", help="don't ask")
    s.set_defaults(func=cmd_channel)

    s = sub.add_parser("category", help="create, rename or delete channel categories")
    cs = s.add_subparsers(dest="action", metavar="action", required=True)
    c = cs.add_parser("create")
    c.add_argument("name")
    c = cs.add_parser("rename")
    c.add_argument("name")
    c.add_argument("new_name", nargs="?")
    c.add_argument("--position", type=int, help="place in the list, 0 = top")
    c = cs.add_parser("delete", help="its channels stay, without a category")
    c.add_argument("name")
    s.set_defaults(func=cmd_category)

    s = sub.add_parser("server", help="(host) the server's name and icon")
    cs = s.add_subparsers(dest="action", metavar="action", required=True)
    c = cs.add_parser("rename")
    c.add_argument("name")
    c = cs.add_parser("icon", help="set the icon from a PNG, JPEG or WebP file (max 256 KB)")
    c.add_argument("file", nargs="?")
    c.add_argument("--remove", action="store_true")
    s.set_defaults(func=cmd_server)

    s = sub.add_parser("send", help="upload a clip (any size) and post it in chat")
    s.add_argument("file")
    s.add_argument("channel", nargs="?", default="general")
    s.set_defaults(func=cmd_send)

    s = sub.add_parser("clips", help="list clips")
    s.add_argument("--limit", type=int, default=50)
    s.set_defaults(func=cmd_clips)

    s = sub.add_parser("get", help="download a clip by id")
    s.add_argument("id")
    s.add_argument("-o", "--out", help="file or folder to save to (default: current folder)")
    s.set_defaults(func=cmd_get)

    s = sub.add_parser("whoami", help="show your login and settings folder")
    s.set_defaults(func=cmd_whoami)

    s = sub.add_parser("set-server", help="point your login at the server's new address after it moves")
    s.add_argument("server")
    s.set_defaults(func=cmd_set_server)

    s = sub.add_parser("hangout", help="voice + screen share in your browser (opens a one-time login link)")
    s.add_argument("--no-browser", action="store_true", help="just print the link")
    s.add_argument("--for", dest="for_user", metavar="NAME", help="(host) print a one-time link for a friend to open")
    s.add_argument("--remember", action="store_true", help="(host, with --for) a permanent login link instead of a one-time one")
    s.set_defaults(func=cmd_hangout)

    s = sub.add_parser("menu", help="the text menu (chat, clips, invites, server)")
    s.set_defaults(func=lambda a: menu())

    s = sub.add_parser("voice", help="same as hangout")
    s.add_argument("--no-browser", action="store_true")
    s.set_defaults(func=cmd_voice)

    def wg_opts(sp):
        sp.add_argument("--conf", help="host WireGuard .conf (default %%LOCALAPPDATA%%\\Programs\\Disnuts\\wireguard\\disnuts.conf)")
        sp.add_argument("--endpoint", help="public address:port friends connect to (saved in devices.json)")
        sp.add_argument("--server-url", dest="server_url", help="Disnuts address inside the network, e.g. https://10.x.y.1:7787 (saved)")
        sp.add_argument("--interface", help="WireGuard tunnel name (default: the .conf's file name)")

    wg_opts(sub.choices["invite"])

    s = sub.add_parser("use-code", help="(friend) paste an invite code from the host, save it and connect")
    s.add_argument("code", nargs="*", help="the DN2-... code or link, or SERVER-ADDRESS CODE (omit to be asked)")
    s.add_argument("--no-connect", action="store_true", help="only check and save the code")
    s.set_defaults(func=cmd_use_code)

    s = sub.add_parser("add-device", help="(host) add a person/device to the private network")
    s.add_argument("name")
    s.add_argument("--no-apply", action="store_true", help="only edit the .conf; apply later with apply-wg")
    wg_opts(s)
    s.set_defaults(func=cmd_add_device)

    s = sub.add_parser("remove-device", help="(host) remove a device from the private network")
    s.add_argument("name")
    s.add_argument("--no-apply", action="store_true")
    wg_opts(s)
    s.set_defaults(func=cmd_remove_device)

    s = sub.add_parser("add-slots", help="(host) register invite slots: members can then invite friends "
                                         "without an admin prompt on this PC")
    s.add_argument("count", type=int, nargs="?", default=5)
    s.add_argument("--no-apply", action="store_true")
    wg_opts(s)
    s.set_defaults(func=cmd_add_slots)

    s = sub.add_parser("slots", help="(host) how many invite slots are free / in use")
    wg_opts(s)
    s.set_defaults(func=cmd_slots)

    s = sub.add_parser("devices", help="(host) list private-network devices")
    wg_opts(s)
    s.set_defaults(func=cmd_devices)

    s = sub.add_parser("apply-wg", help="(host, admin) apply the .conf to the running tunnel")
    wg_opts(s)
    s.set_defaults(func=cmd_apply_wg)

    s = sub.add_parser("package", help="(host) build disnuts-NAME.exe with NAME's network profile and login")
    s.add_argument("name")
    s.add_argument("--exe", help="the disnuts.exe to copy (default: this one)")
    s.add_argument("--out", help="output file (default disnuts-NAME.exe)")
    s.add_argument("--invite-days", type=float, default=14, help="if NAME has no account: invite validity")
    wg_opts(s)
    s.set_defaults(func=cmd_package)

    s = sub.add_parser("connect", help="connect to the private network and open the app (friend's exe)")
    s.add_argument("--profile", help="profile .json (default: the one inside this exe)")
    s.add_argument("--no-browser", action="store_true")
    window_opts(s)
    s.set_defaults(func=cmd_connect)

    s = sub.add_parser("tunnel-service", help="(Windows service, installed by DisnutsSetup) connects without admin prompts")
    s.add_argument("--install", action="store_true", help="(installer, admin) register and start the service")
    s.add_argument("--uninstall", action="store_true", help="(uninstaller, admin) stop and remove it")
    s.set_defaults(func=cmd_tunnel_service)

    s = sub.add_parser("open-link", help="open a disnuts:// or join link (the installer registers this)")
    s.add_argument("url", nargs="?")
    s.set_defaults(func=cmd_open_link)

    s = sub.add_parser("tunnel-up")
    s.add_argument("--parent", type=int, required=True)
    s.add_argument("--profile")
    s.add_argument("--adapter", default="Disnuts")
    s.set_defaults(func=cmd_tunnel_up)
    return p


def needs_invite_code() -> bool:
    """Generic exe, nothing set up: not a host, not joined, no profile anywhere."""
    from .config import server_config_path
    try:
        return not (server_config_path().exists() or load_client_config().get("token"))
    except Exception:
        return True


def main(argv: list[str] | None = None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass
    argv = sys.argv[1:] if argv is None else argv
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.home:
        set_home(args.home)
    if not args.cmd:
        from .connect import load_profile
        if os.name == "nt" and load_profile():
            # A friend's disnuts-NAME.exe, or a saved invite: private network up, app window open.
            from .connect import connect
            from .firstrun import hide_console
            hide_console()
            raise SystemExit(connect(force_browser=args.browser_mode, tray=args.tray))
        if os.name == "nt" and needs_invite_code():
            # The generic disnuts.exe, first start: the invite from the clipboard (the join page
            # copied it), else a small paste box. No console, no questions.
            from . import firstrun
            hidden = firstrun.hide_console()
            try:
                ok = firstrun.run()
            except KeyboardInterrupt:
                return
            if ok:
                from .connect import connect
                raise SystemExit(connect(force_browser=args.browser_mode))
            if hidden:
                return
            try:
                menu()
            except KeyboardInterrupt:
                pass
            return
        # Double-click / desktop shortcut: open the app in its own window.
        try:
            from .config import server_config_path
            if load_client_config().get("token") or server_config_path().exists():
                cmd_app(args)
                return
        except SystemExit:
            raise
        except Exception as e:
            print(f"Couldn't open the hangout ({e}); showing the menu instead.\n")
        try:
            menu()
        except KeyboardInterrupt:
            pass
        return
    try:
        args.func(args)
    except KeyboardInterrupt:
        print()
