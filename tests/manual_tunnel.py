"""Manual, admin-only test of the built-in WireGuard client (not run by pytest).

Creates two throwaway wireguard-nt adapters on this PC, on a test subnet (default 10.99.0.0/24):
  DisnutsTestSrv  plays the host (listens on 127.0.0.1:51899, no address)
  DisnutsTest     the client, exactly as disnuts-NAME.exe sets it up (Tunnel.up)
then sends a packet into the client tunnel and checks that a WireGuard handshake happened,
that the client got its address, that only the test /24 is routed through it, and that both
adapters are gone afterwards.

  python tests/manual_tunnel.py [--subnet 10.99.0] [--out result.json]     (from an admin terminal)
"""
import argparse
import ctypes
import json
import socket
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from disnuts import tunnel, wg  # noqa: E402


def ps(cmd: str) -> str:
    return subprocess.run(["powershell", "-NoProfile", "-Command", cmd], capture_output=True, text=True).stdout.strip()


def last_handshake(t: tunnel.Tunnel) -> int:
    d = t.dll
    d.WireGuardGetConfiguration.restype = wintypes.BOOL
    d.WireGuardGetConfiguration.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(wintypes.DWORD)]
    buf = ctypes.create_string_buffer(8192)
    n = wintypes.DWORD(len(buf))
    if not d.WireGuardGetConfiguration(t.handle, buf, ctypes.byref(n)):
        raise OSError(ctypes.GetLastError(), "WireGuardGetConfiguration")
    peer = tunnel.WG_PEER.from_buffer_copy(buf.raw[80:80 + 136])
    return peer.LastHandshake


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--subnet", default="10.99.0")
    ap.add_argument("--out")
    a = ap.parse_args()
    res = {}
    s_priv, s_pub = wg.gen_keypair()
    c_priv, c_pub = wg.gen_keypair()
    srv = tunnel.Tunnel("DisnutsTestSrv")
    cli = tunnel.Tunnel("DisnutsTest")
    try:
        # "host" side: listen port + the client as peer (built by hand: the app only does client mode)
        srv.handle = srv.dll.WireGuardCreateAdapter("DisnutsTestSrv", "Disnuts", None)
        assert srv.handle, f"create server adapter failed: {ctypes.GetLastError()}"
        itf = tunnel.WG_INTERFACE(Flags=tunnel.IF_HAS_PRIVATE_KEY | tunnel.IF_REPLACE_PEERS | (1 << 2),
                                  ListenPort=51899, PeersCount=1)
        itf.PrivateKey[:] = tunnel._key(s_priv)
        peer = tunnel.WG_PEER(Flags=tunnel.PEER_HAS_PUBLIC_KEY, AllowedIPsCount=1)
        peer.PublicKey[:] = tunnel._key(c_pub)
        aip = tunnel.WG_ALLOWED_IP(AddressFamily=2, Cidr=32)
        aip.Address[:4] = bytes(int(x) for x in f"{a.subnet}.2".split("."))
        buf = bytes(itf) + bytes(peer) + bytes(aip)
        assert srv.dll.WireGuardSetConfiguration(srv.handle, buf, len(buf)), "server config"
        assert srv.dll.WireGuardSetAdapterState(srv.handle, 1), "server up"

        # client side, the real code path
        cli.up({"private_key": c_priv, "server_public_key": s_pub, "endpoint": "127.0.0.1:51899",
                "address": f"{a.subnet}.2/24", "allowed_ips": [f"{a.subnet}.0/24"], "keepalive": 25, "mtu": 1420})
        time.sleep(3)
        res["client_ip"] = ps("(Get-NetIPAddress -InterfaceAlias DisnutsTest -AddressFamily IPv4).IPAddress + '/' + "
                              "(Get-NetIPAddress -InterfaceAlias DisnutsTest -AddressFamily IPv4).PrefixLength")
        res["client_routes"] = ps("Get-NetRoute -InterfaceAlias DisnutsTest -AddressFamily IPv4 | "
                                  "% { $_.DestinationPrefix } | Sort-Object | Out-String").split()
        res["default_route_ifaces"] = ps("Get-NetRoute -DestinationPrefix 0.0.0.0/0 | % { $_.InterfaceAlias } | Out-String").split()
        res["mtu"] = ps("(Get-NetIPInterface -InterfaceAlias DisnutsTest -AddressFamily IPv4).NlMtu")
        # push a packet into the tunnel: triggers the handshake
        for _ in range(5):
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM).sendto(b"hi", (f"{a.subnet}.1", 9))
            time.sleep(1)
            hs = last_handshake(cli)
            if hs:
                break
        res["handshake"] = bool(hs)
    finally:
        cli.close()
        if srv.handle:
            srv.dll.WireGuardCloseAdapter(srv.handle)
        time.sleep(2)
        res["adapters_left"] = ps("Get-NetAdapter -Name DisnutsTest* -ErrorAction SilentlyContinue | % { $_.Name } | Out-String").split()
    ok = (res.get("handshake") and res.get("client_ip") == f"{a.subnet}.2/24"
          and f"{a.subnet}.0/24" in res.get("client_routes", []) and "0.0.0.0/0" not in res.get("client_routes", [])
          and "DisnutsTest" not in res.get("default_route_ifaces", []) and not res.get("adapters_left"))
    res["ok"] = bool(ok)
    out = json.dumps(res, indent=2)
    print(out)
    if a.out:
        Path(a.out).write_text(out, encoding="utf-8")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
