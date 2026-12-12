"""Built-in WireGuard client for Windows, using the official wireguard-nt driver (wireguard.dll).

No separate WireGuard install: wireguard.dll (signed by WireGuard LLC, from
https://download.wireguard.com/wireguard-nt/) is bundled in the exe. It installs/loads its
kernel driver on first use, which needs admin, so this module only runs in the small elevated
helper process (`disnuts tunnel-up`), never in the app window.

The adapter exists only while the helper holds its handle: when the helper exits (it watches
the app process), Windows removes the adapter and the tunnel is down.

Split tunnel: the only route added is the adapter's own subnet (e.g. 10.x.y.0/24), which
Windows creates automatically from the address prefix. Normal internet traffic is untouched.
"""
from __future__ import annotations

import base64
import ctypes
import ipaddress
import os
import socket
import subprocess
import sys
import uuid
from ctypes import wintypes
from pathlib import Path

# ---- wireguard.h structures (all ALIGNED(8)); sizes are checked in the tests ----------------
AF_INET = 2

PEER_HAS_PUBLIC_KEY = 1 << 0
PEER_HAS_PERSISTENT_KEEPALIVE = 1 << 2
PEER_HAS_ENDPOINT = 1 << 3
PEER_REPLACE_ALLOWED_IPS = 1 << 5
IF_HAS_PRIVATE_KEY = 1 << 1
IF_REPLACE_PEERS = 1 << 3
ADAPTER_STATE_UP = 1


class WG_ALLOWED_IP(ctypes.Structure):
    _fields_ = [("Address", ctypes.c_ubyte * 16),      # union IN_ADDR / IN6_ADDR
                ("AddressFamily", ctypes.c_ushort),
                ("Cidr", ctypes.c_ubyte),
                ("_pad", ctypes.c_ubyte),
                ("Flags", ctypes.c_int)]                 # 24 bytes, already a multiple of 8


class WG_PEER(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_int),
                ("Reserved", wintypes.DWORD),
                ("PublicKey", ctypes.c_ubyte * 32),
                ("PresharedKey", ctypes.c_ubyte * 32),
                ("PersistentKeepalive", ctypes.c_ushort),
                ("_pad", ctypes.c_ushort),
                ("Endpoint", ctypes.c_ubyte * 28),       # SOCKADDR_INET
                ("TxBytes", ctypes.c_uint64),
                ("RxBytes", ctypes.c_uint64),
                ("LastHandshake", ctypes.c_uint64),
                ("AllowedIPsCount", wintypes.DWORD),
                ("_pad2", wintypes.DWORD)]


class WG_INTERFACE(ctypes.Structure):
    _fields_ = [("Flags", ctypes.c_int),
                ("ListenPort", ctypes.c_ushort),
                ("PrivateKey", ctypes.c_ubyte * 32),
                ("PublicKey", ctypes.c_ubyte * 32),
                ("_pad", ctypes.c_ushort),
                ("PeersCount", wintypes.DWORD),
                ("_pad2", wintypes.DWORD)]


class MIB_UNICASTIPADDRESS_ROW(ctypes.Structure):
    _fields_ = [("Address", ctypes.c_ubyte * 28),        # SOCKADDR_INET
                ("InterfaceLuid", ctypes.c_uint64),
                ("InterfaceIndex", ctypes.c_ulong),
                ("PrefixOrigin", ctypes.c_int),
                ("SuffixOrigin", ctypes.c_int),
                ("ValidLifetime", ctypes.c_ulong),
                ("PreferredLifetime", ctypes.c_ulong),
                ("OnLinkPrefixLength", ctypes.c_ubyte),
                ("SkipAsSource", ctypes.c_ubyte),
                ("DadState", ctypes.c_int),
                ("ScopeId", ctypes.c_ulong),
                ("CreationTimeStamp", ctypes.c_int64)]


def sockaddr_in(ip: str, port: int = 0) -> bytes:
    """A SOCKADDR_INET (28 bytes) holding an IPv4 address and port."""
    b = AF_INET.to_bytes(2, "little") + port.to_bytes(2, "big") + ipaddress.IPv4Address(ip).packed
    return b + bytes(28 - len(b))


def _key(b64: str) -> bytes:
    k = base64.b64decode(b64)
    if len(k) != 32:
        raise ValueError("WireGuard keys are 32 bytes (44 base64 characters)")
    return k


def resolve_endpoint(endpoint: str) -> tuple[str, int]:
    host, _, port = endpoint.rpartition(":")
    host = host.strip("[]")
    ip = socket.getaddrinfo(host, None, socket.AF_INET, socket.SOCK_DGRAM)[0][4][0]
    return ip, int(port)


def build_config(wg: dict, endpoint_ip: str, endpoint_port: int) -> bytes:
    """The WIREGUARD_INTERFACE + PEER + ALLOWED_IP buffer for WireGuardSetConfiguration."""
    allowed = [ipaddress.ip_network(n, strict=False) for n in wg.get("allowed_ips") or [wg["address"]]]
    itf = WG_INTERFACE(Flags=IF_HAS_PRIVATE_KEY | IF_REPLACE_PEERS, PeersCount=1)
    itf.PrivateKey[:] = _key(wg["private_key"])
    peer = WG_PEER(Flags=PEER_HAS_PUBLIC_KEY | PEER_HAS_ENDPOINT | PEER_HAS_PERSISTENT_KEEPALIVE
                   | PEER_REPLACE_ALLOWED_IPS,
                   PersistentKeepalive=int(wg.get("keepalive", 25)), AllowedIPsCount=len(allowed))
    peer.PublicKey[:] = _key(wg["server_public_key"])
    peer.Endpoint[:] = sockaddr_in(endpoint_ip, endpoint_port)
    buf = bytes(itf) + bytes(peer)
    for net in allowed:
        if net.version != 4:
            continue
        a = WG_ALLOWED_IP(AddressFamily=AF_INET, Cidr=net.prefixlen)
        a.Address[:4] = net.network_address.packed
        buf += bytes(a)
    return buf


# ---- input checks (the elevated helper and the SYSTEM service run this on user-supplied files) ----
_HOST_RE = __import__("re").compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,62})(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}))*$")


def _private_net(n: ipaddress.IPv4Network) -> bool:
    return (n.is_private and not (n.is_loopback or n.is_link_local or n.is_multicast or n.is_unspecified)) \
        or n.subnet_of(ipaddress.ip_network("100.64.0.0/10"))


def check_wg(w) -> dict:
    """Validate a profile's "wg" block before it touches a network adapter. Returns a clean copy.

    Only what Disnuts itself produces is accepted: an IPv4 address inside a private /16-/30 network
    (so the adapter's route can never cover the internet or the local LAN's default route),
    private allowed networks of /16 or smaller, 32-byte keys, host:port endpoint, sane keepalive/MTU.
    Raises ValueError."""
    if not isinstance(w, dict):
        raise ValueError("bad network settings")
    out = {"private_key": base64.b64encode(_key(str(w.get("private_key", "")))).decode(),
           "server_public_key": base64.b64encode(_key(str(w.get("server_public_key", "")))).decode()}
    itf = ipaddress.ip_interface(str(w.get("address", "")))
    if itf.version != 4 or not 16 <= itf.network.prefixlen <= 30 or not _private_net(itf.network) \
            or itf.ip in (itf.network.network_address, itf.network.broadcast_address):
        raise ValueError("bad network address")
    out["address"] = str(itf)
    allowed = w.get("allowed_ips")
    if not isinstance(allowed, list) or not 1 <= len(allowed) <= 4:
        raise ValueError("bad allowed networks")
    nets = []
    for a in allowed:
        n = ipaddress.ip_network(str(a), strict=False)
        if n.version != 4 or n.prefixlen < 16 or not _private_net(n):
            raise ValueError("allowed networks must be private and /16 or smaller")
        nets.append(str(n))
    out["allowed_ips"] = nets
    host, _, port = str(w.get("endpoint", "")).rpartition(":")
    if not host or not port.isdigit() or not 0 < int(port) < 65536:
        raise ValueError("bad endpoint")
    try:
        ipaddress.IPv4Address(host)
    except ValueError:
        if not _HOST_RE.match(host):
            raise ValueError("bad endpoint") from None
    out["endpoint"] = f"{host}:{int(port)}"
    ka, mtu = w.get("keepalive", 25), w.get("mtu", 1420)
    if not isinstance(ka, int) or not 0 <= ka <= 3600 or not isinstance(mtu, int) or not 1280 <= mtu <= 1500:
        raise ValueError("bad keepalive or MTU")
    out["keepalive"], out["mtu"] = ka, mtu
    return out


# ---- the DLL --------------------------------------------------------------------------------
def dll_path() -> Path:
    arch = {"AMD64": "amd64", "ARM64": "arm64", "x86": "x86"}.get(
        os.environ.get("PROCESSOR_ARCHITEW6432") or os.environ.get("PROCESSOR_ARCHITECTURE", "AMD64"), "amd64")
    candidates = []
    if getattr(sys, "_MEIPASS", None):
        candidates.append(Path(sys._MEIPASS) / "wireguard.dll")
    exe_dir = Path(sys.executable).resolve().parent
    candidates += [exe_dir / "wireguard.dll",
                   Path(__file__).resolve().parent / "wireguard.dll",
                   Path(__file__).resolve().parent.parent / "vendor" / "wireguard-nt" / "bin" / arch / "wireguard.dll"]
    for c in candidates:
        if c.exists():
            return c
    raise RuntimeError("wireguard.dll is missing (run fetch-wireguard-nt.ps1, then build.ps1)")


class Tunnel:
    """One wireguard-nt adapter. Needs admin. The adapter disappears on close() or process exit."""

    def __init__(self, name: str = "Disnuts"):
        self.name = name
        self.dll = ctypes.WinDLL(str(dll_path()))
        d = self.dll
        d.WireGuardCreateAdapter.restype = ctypes.c_void_p
        d.WireGuardCreateAdapter.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
        d.WireGuardOpenAdapter.restype = ctypes.c_void_p
        d.WireGuardOpenAdapter.argtypes = [wintypes.LPCWSTR]
        d.WireGuardCloseAdapter.argtypes = [ctypes.c_void_p]
        d.WireGuardGetAdapterLUID.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint64)]
        d.WireGuardSetConfiguration.restype = wintypes.BOOL
        d.WireGuardSetConfiguration.argtypes = [ctypes.c_void_p, ctypes.c_char_p, wintypes.DWORD]
        d.WireGuardSetAdapterState.restype = wintypes.BOOL
        d.WireGuardSetAdapterState.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.handle = None

    def up(self, wg: dict):
        # A leftover adapter with our name (e.g. after a crash) is closed first.
        old = self.dll.WireGuardOpenAdapter(self.name)
        if old:
            self.dll.WireGuardCloseAdapter(old)
        guid = uuid.uuid5(uuid.NAMESPACE_DNS, f"{self.name.lower()}.disnuts.invalid").bytes_le
        self.handle = self.dll.WireGuardCreateAdapter(self.name, "Disnuts", ctypes.c_char_p(guid))
        if not self.handle:
            raise OSError(ctypes.get_last_error() or ctypes.GetLastError(), "WireGuardCreateAdapter failed "
                          "(needs admin; antivirus may block the driver)")
        ip, port = resolve_endpoint(wg["endpoint"])
        cfg = build_config(wg, ip, port)
        if not self.dll.WireGuardSetConfiguration(self.handle, cfg, len(cfg)):
            raise OSError(ctypes.GetLastError(), "WireGuardSetConfiguration failed")
        luid = ctypes.c_uint64()
        self.dll.WireGuardGetAdapterLUID(self.handle, ctypes.byref(luid))
        set_address(luid.value, wg["address"])
        set_mtu(self.name, int(wg.get("mtu", 1420)))
        if not self.dll.WireGuardSetAdapterState(self.handle, ADAPTER_STATE_UP):
            raise OSError(ctypes.GetLastError(), "WireGuardSetAdapterState failed")

    def close(self):
        if self.handle:
            self.dll.WireGuardCloseAdapter(self.handle)
            self.handle = None


def set_address(luid: int, address: str):
    """Give the adapter its address, e.g. 10.99.0.5/24. Windows then routes only that /24 through it."""
    itf = ipaddress.ip_interface(address)
    iph = ctypes.WinDLL("iphlpapi")
    row = MIB_UNICASTIPADDRESS_ROW()
    iph.InitializeUnicastIpAddressEntry(ctypes.byref(row))
    row.Address[:] = sockaddr_in(str(itf.ip))
    row.InterfaceLuid = luid
    row.OnLinkPrefixLength = itf.network.prefixlen
    row.DadState = 4   # IpDadStatePreferred
    rc = iph.CreateUnicastIpAddressEntry(ctypes.byref(row))
    if rc not in (0, 5010):   # 5010 = ERROR_OBJECT_ALREADY_EXISTS
        raise OSError(rc, f"CreateUnicastIpAddressEntry({address}) failed")


def set_mtu(name: str, mtu: int):
    """Best effort: WireGuard's usual 1420 so tunneled packets fit a normal 1500-byte internet path."""
    subprocess.run(["netsh", "interface", "ipv4", "set", "subinterface", name, f"mtu={mtu}", "store=active"],
                   capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


# ---- elevation helpers ------------------------------------------------------------------------
def is_admin() -> bool:
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
                ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]


def self_command() -> tuple[str, list[str]]:
    """How to start this program again: the exe itself, or python + run_disnuts.py from source."""
    if getattr(sys, "frozen", False) or hasattr(sys.modules.get("__main__"), "__compiled__"):
        from .connect import exe_path
        return str(exe_path()), []
    return sys.executable, [str(Path(__file__).resolve().parent.parent / "run_disnuts.py")]


def run_elevated(args: list[str], show: bool = False, wait: bool = False) -> int | None:
    """Start this program with admin rights (one UAC prompt). Returns the process handle,
    or the exit code when wait=True. Raises PermissionError if the person clicks No."""
    exe, pre = self_command()
    params = subprocess.list2cmdline(pre + args)
    info = SHELLEXECUTEINFOW(cbSize=ctypes.sizeof(SHELLEXECUTEINFOW), fMask=0x40,   # NOCLOSEPROCESS
                             lpVerb="runas", lpFile=exe, lpParameters=params, nShow=1 if show else 0)
    if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info)):
        err = ctypes.GetLastError()
        if err == 1223:
            raise PermissionError("Admin permission was declined (UAC 'No').")
        raise OSError(err, "Couldn't start the admin helper")
    if not wait:
        return info.hProcess
    k32 = ctypes.windll.kernel32
    k32.WaitForSingleObject(info.hProcess, 0xFFFFFFFF)
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k32.CloseHandle(info.hProcess)
    return code.value


def wait_for_pid(pid: int, timeout: float | None = None) -> bool:
    """Block until process pid exits (True; also when it's already gone) or timeout seconds pass (False)."""
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    h = k32.OpenProcess(0x00100000, False, pid)   # SYNCHRONIZE
    if not h:
        return True
    try:
        ms = 0xFFFFFFFF if timeout is None else int(timeout * 1000)
        return k32.WaitForSingleObject(wintypes.HANDLE(h), ms) == 0
    finally:
        k32.CloseHandle(wintypes.HANDLE(h))
