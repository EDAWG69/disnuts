"""The Disnuts tunnel service: no admin prompt each time a friend opens Disnuts.

DisnutsSetup.exe (already elevated while installing) registers `disnuts.exe tunnel-service` as
the Windows service "DisnutsTunnel", running as SYSTEM. It does exactly one thing: bring the
Disnuts network adapter up or down when the Disnuts app asks over a local named pipe.

What it accepts (see SECURITY.md, "Tunnel service" for the threat model):
  * Only local clients (PIPE_REJECT_REMOTE_CLIENTS) of an interactive logon; the pipe's DACL
    gives interactive users read + write data only (not "create pipe instance"), SYSTEM and
    Administrators full control.
  * One JSON line, at most 4 KB: {"op": "up" | "down" | "status"} and optionally
    "profile": a path, which must be exactly the caller's own
    %LOCALAPPDATA%\\Disnuts\\profile.json. No other keys, no commands, no other files.
  * The profile is read while impersonating the caller, so Windows checks the caller's own
    rights to that file (a link to someone else's file gets "access denied"), at most 32 KB.
  * Everything in it is validated (invitecode.validate + tunnel.check_wg): 32-byte keys, an IPv4
    address in a private /16-/30 network, private allowed networks no wider than /16 (the adapter
    can never take over internet or LAN routing), host:port endpoint, sane MTU/keepalive.
  * One tunnel at a time, owned by the Windows account that started it: another account can't
    change or stop it. It goes down when the requesting app process exits.
The app falls back to the one-prompt admin helper (connect.tunnel_up) when the service is missing.
"""
from __future__ import annotations

import ctypes
import json
import os
import threading
from ctypes import wintypes
from pathlib import Path

SERVICE_NAME = "DisnutsTunnel"
PIPE_NAME = r"\\.\pipe\disnuts-tunnel"
MAX_REQUEST = 4096
MAX_PROFILE = 32 * 1024
CLIENT_ACCESS = 0x0012008B   # FILE_GENERIC_READ | FILE_WRITE_DATA (no FILE_CREATE_PIPE_INSTANCE)
# SYSTEM + Administrators: full; Interactive users: exactly CLIENT_ACCESS; nobody else (no network logons).
# OW (the pipe's owner: the service itself) keeps full control so it can add instances.
PIPE_SDDL = "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;OW)(A;;0x0012008B;;;IU)"
OPS = ("up", "down", "status")


class Refused(Exception):
    pass


# ---- the request rules (pure, unit-tested) ----------------------------------------------------------
def same_path(a: str, b: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))
    except (TypeError, ValueError):
        return False


def parse_request(raw: bytes) -> dict:
    if not raw or len(raw) > MAX_REQUEST:
        raise Refused("bad request")
    try:
        req = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise Refused("bad request") from None
    if not isinstance(req, dict) or req.get("op") not in OPS or set(req) - {"op", "profile"}:
        raise Refused("bad request")
    if "profile" in req and not isinstance(req["profile"], str):
        raise Refused("bad request")
    return req


def profile_wg(data: bytes) -> dict:
    """A caller's profile file -> the validated tunnel settings. Raises Refused."""
    from .invitecode import InviteError, validate
    from .tunnel import check_wg
    if len(data) > MAX_PROFILE:
        raise Refused("profile too big")
    try:
        p = json.loads(data.decode("utf-8"))
        if not isinstance(p, dict):
            raise ValueError
        validate(p)
        return check_wg(p.get("wg"))
    except (UnicodeDecodeError, ValueError, InviteError, KeyError, TypeError) as e:
        raise Refused(f"profile not usable ({e})" if isinstance(e, ValueError) and str(e) else "profile not usable") from None


class Client:
    """Who is asking: their account SID, their process id, their own profile path and a reader
    that opens it with their rights (impersonated)."""

    def __init__(self, sid: str, pid: int, profile_path: str, read):
        self.sid, self.pid, self.profile_path, self.read = sid, pid, profile_path, read


class Manager:
    """At most one tunnel; only its owner (account) may change or stop it."""

    def __init__(self, make_tunnel=None, watch=None):
        self.lock = threading.Lock()
        self.owner = None           # (sid, pid)
        self.tunnel = None
        self.address = None
        self.make_tunnel = make_tunnel or _real_tunnel
        self.watch = watch if watch is not None else _watch_pid

    def up(self, sid: str, pid: int, w: dict) -> dict:
        with self.lock:
            if self.owner and self.owner[0] != sid:
                raise Refused("Disnuts is in use by another account on this PC")
            if self.tunnel:
                self.tunnel.close()
                self.tunnel = None
            t = self.make_tunnel()
            try:
                t.up(w)
            except Exception as e:
                t.close()
                self.owner = self.address = None
                raise Refused(f"couldn't start the adapter ({e.__class__.__name__})") from None
            self.tunnel, self.address = t, w["address"]
            new_pid = not self.owner or self.owner[1] != pid
            self.owner = (sid, pid)
        if new_pid:
            self.watch(pid, lambda: self.down_if(sid, pid))
        return {"ok": True, "state": "up", "address": self.address}

    def down_if(self, sid: str, pid: int):
        with self.lock:
            if self.owner == (sid, pid):
                self._down()

    def down(self, sid: str) -> dict:
        with self.lock:
            if self.owner and self.owner[0] != sid:
                raise Refused("Disnuts is in use by another account on this PC")
            self._down()
        return {"ok": True, "state": "down"}

    def _down(self):
        if self.tunnel:
            self.tunnel.close()
        self.tunnel = self.owner = self.address = None

    def status(self, sid: str) -> dict:
        with self.lock:
            if not self.owner:
                return {"ok": True, "state": "down"}
            if self.owner[0] != sid:
                return {"ok": True, "state": "busy"}
            return {"ok": True, "state": "up", "address": self.address}


def handle(raw: bytes, client: Client, mgr: Manager) -> dict:
    try:
        req = parse_request(raw)
        if "profile" in req and not same_path(req["profile"], client.profile_path):
            raise Refused("only your own saved Disnuts profile can be used")
        if req["op"] == "status":
            return mgr.status(client.sid)
        if req["op"] == "down":
            return mgr.down(client.sid)
        try:
            data = client.read(client.profile_path)
        except OSError:
            raise Refused("no saved profile") from None
        return mgr.up(client.sid, client.pid, profile_wg(data))
    except Refused as e:
        return {"ok": False, "error": str(e)}


# ---- Windows plumbing -------------------------------------------------------------------------------
def _k32():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateNamedPipeW.restype = wintypes.HANDLE
    k.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    k.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    k.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
    k.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
    k.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    k.GetNamedPipeClientProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
    k.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
    k.GetCurrentThread.restype = wintypes.HANDLE
    k.LocalFree.argtypes = [ctypes.c_void_p]
    return k


def _a32():
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    a.ImpersonateNamedPipeClient.argtypes = [wintypes.HANDLE]
    a.OpenThreadToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.POINTER(wintypes.HANDLE)]
    a.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                      ctypes.POINTER(wintypes.DWORD)]
    a.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    return a


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


INVALID = wintypes.HANDLE(-1).value
PIPE_ACCESS_DUPLEX, FILE_FLAG_FIRST_PIPE_INSTANCE = 0x3, 0x00080000
PIPE_REJECT_REMOTE_CLIENTS = 0x8
ERROR_PIPE_CONNECTED = 535


def _read_line(k, h, limit: int) -> bytes:
    buf, out = ctypes.create_string_buffer(1024), b""
    n = wintypes.DWORD()
    while len(out) <= limit and b"\n" not in out:
        if not k.ReadFile(h, buf, 1024, ctypes.byref(n), None) or not n.value:
            break
        out += buf.raw[:n.value]
    return out.split(b"\n", 1)[0] if len(out) <= limit else out


def _write(k, h, data: bytes, flush: bool = True):
    n = wintypes.DWORD()
    k.WriteFile(h, data, len(data), ctypes.byref(n), None)
    if flush:
        k.FlushFileBuffers(h)


FOLDERID_LocalAppData = "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"


def _caller(k, a, h) -> Client:
    """Impersonate the pipe client just long enough to learn who it is and where its profile is."""
    pid = wintypes.ULONG()
    if not k.GetNamedPipeClientProcessId(h, ctypes.byref(pid)):
        raise Refused("unknown caller")
    if not a.ImpersonateNamedPipeClient(h):
        raise Refused("unknown caller")
    tok = wintypes.HANDLE()
    try:
        if not a.OpenThreadToken(k.GetCurrentThread(), 0x8 | 0x4, True, ctypes.byref(tok)):   # QUERY | IMPERSONATE
            raise Refused("unknown caller")
        need = wintypes.DWORD()
        a.GetTokenInformation(tok, 1, None, 0, ctypes.byref(need))       # TokenUser
        buf = ctypes.create_string_buffer(need.value or 256)
        if not a.GetTokenInformation(tok, 1, buf, len(buf), ctypes.byref(need)):
            raise Refused("unknown caller")
        sid_ptr = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
        s = wintypes.LPWSTR()
        if not a.ConvertSidToStringSidW(sid_ptr, ctypes.byref(s)):
            raise Refused("unknown caller")
        sid = s.value
        k.LocalFree(s)
        lad = _known_folder(FOLDERID_LocalAppData, tok)
    finally:
        if tok:
            k.CloseHandle(tok)
        ctypes.windll.advapi32.RevertToSelf()
    path = str(Path(lad) / "Disnuts" / "profile.json")

    def read(p: str) -> bytes:
        """Open the file as the caller (impersonated): Windows checks *their* rights to it."""
        if not a.ImpersonateNamedPipeClient(h):
            raise OSError("impersonation failed")
        try:
            with open(p, "rb") as f:
                return f.read(MAX_PROFILE + 1)
        finally:
            ctypes.windll.advapi32.RevertToSelf()

    return Client(sid, pid.value, path, read)


def _known_folder(fid: str, token) -> str:
    class GUID(ctypes.Structure):
        _fields_ = [("a", wintypes.DWORD), ("b", wintypes.WORD), ("c", wintypes.WORD), ("d", ctypes.c_ubyte * 8)]
    g = GUID()
    ctypes.windll.ole32.CLSIDFromString(fid, ctypes.byref(g))
    out = ctypes.c_wchar_p()
    sh = ctypes.windll.shell32
    sh.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), wintypes.DWORD, wintypes.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    if sh.SHGetKnownFolderPath(ctypes.byref(g), 0, token, ctypes.byref(out)) != 0:
        raise Refused("no profile folder for this account")
    try:
        return out.value
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


class PipeServer:
    """Serves requests one at a time until stop()."""

    def __init__(self, mgr: Manager, name: str = PIPE_NAME, sddl: str = PIPE_SDDL, caller=None):
        self.mgr, self.name, self.sddl = mgr, name, sddl
        self.caller = caller or _caller
        self.stopping = threading.Event()
        self.k, self.a = _k32(), _a32()
        sd = ctypes.c_void_p()
        if not self.a.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
            raise OSError(ctypes.get_last_error(), "bad pipe security descriptor")
        self.sa = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), sd, False)
        self.first = True
        self.next = self._instance()          # created now: nobody else can take the name

    def _instance(self):
        flags = PIPE_ACCESS_DUPLEX | (FILE_FLAG_FIRST_PIPE_INSTANCE if self.first else 0)
        self.first = False
        h = self.k.CreateNamedPipeW(self.name, flags, PIPE_REJECT_REMOTE_CLIENTS, 255, 4096, 4096, 0,
                                    ctypes.byref(self.sa))
        if h == INVALID:
            raise OSError(ctypes.get_last_error(), "couldn't create the pipe (is it already in use?)")
        return h

    def serve_forever(self):
        k = self.k
        while not self.stopping.is_set():
            h = self.next
            ok = k.ConnectNamedPipe(h, None) or ctypes.get_last_error() == ERROR_PIPE_CONNECTED
            self.next = self._instance()      # the next instance exists before this one closes
            if ok and not self.stopping.is_set():
                # one thread per caller: a client that connects and never writes can't block others
                threading.Thread(target=self._serve_one, args=(h,), daemon=True).start()
            else:
                k.DisconnectNamedPipe(h)
                k.CloseHandle(h)
        k.CloseHandle(self.next)

    def _serve_one(self, h):
        k = self.k
        try:
            raw = _read_line(k, h, MAX_REQUEST)
            try:
                client = self.caller(k, self.a, h)
                resp = handle(raw, client, self.mgr)
            except Refused as e:
                resp = {"ok": False, "error": str(e)}
            except Exception:
                resp = {"ok": False, "error": "internal error"}
            _write(k, h, json.dumps(resp).encode() + b"\n")
        except Exception:
            pass
        finally:
            k.DisconnectNamedPipe(h)
            k.CloseHandle(h)

    def stop(self):
        self.stopping.set()
        h = self.k.CreateFileW(self.name, CLIENT_ACCESS, 0, None, 3, 0, None)   # wake ConnectNamedPipe
        if h != INVALID:
            self.k.CloseHandle(h)


def _real_tunnel():
    from .tunnel import Tunnel
    return Tunnel("Disnuts")


def _watch_pid(pid: int, then):
    def run():
        from .tunnel import wait_for_pid
        wait_for_pid(pid)
        then()
    threading.Thread(target=run, daemon=True).start()


# ---- the app's side -----------------------------------------------------------------------------------
def service_pid() -> int | None:
    """The running DisnutsTunnel service's process id, or None (not installed / not running)."""
    if os.name != "nt":
        return None
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.OpenSCManagerW.restype = wintypes.HANDLE
    a.OpenServiceW.restype = wintypes.HANDLE
    a.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    a.QueryServiceStatusEx.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.POINTER(wintypes.DWORD)]
    a.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    scm = a.OpenSCManagerW(None, None, 0x1)            # SC_MANAGER_CONNECT
    if not scm:
        return None
    try:
        svc = a.OpenServiceW(scm, SERVICE_NAME, 0x4)   # SERVICE_QUERY_STATUS
        if not svc:
            return None
        try:
            buf = (wintypes.DWORD * 9)()
            need = wintypes.DWORD()
            if not a.QueryServiceStatusEx(svc, 0, buf, ctypes.sizeof(buf), ctypes.byref(need)):
                return None
            state, pid = buf[1], buf[7]
            return pid if state == 4 and pid else None   # SERVICE_RUNNING
        finally:
            a.CloseServiceHandle(svc)
    finally:
        a.CloseServiceHandle(scm)


def usable_for(profile_path: str) -> bool:
    from .invitecode import saved_profile_path
    return os.name == "nt" and same_path(profile_path, str(saved_profile_path())) and service_pid() is not None


def request(op: str, name: str = PIPE_NAME, expect_pid: int | None = None, check_server: bool = True,
            timeout_ms: int = 30000) -> dict:
    """Ask the service; {"ok": False, "error": ...} on any problem. The server's process must be the
    real service (a program squatting on the pipe name is ignored)."""
    if os.name != "nt":
        return {"ok": False, "error": "not Windows"}
    k = _k32()
    k.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k.WaitNamedPipeW(name, 2000)
    h = k.CreateFileW(name, CLIENT_ACCESS, 0, None, 3, 0, None)   # OPEN_EXISTING
    if h == INVALID:
        return {"ok": False, "error": "the Disnuts service isn't running"}
    try:
        if check_server:
            want = expect_pid if expect_pid is not None else service_pid()
            got = wintypes.ULONG()
            if not want or not k.GetNamedPipeServerProcessId(h, ctypes.byref(got)) or got.value != want:
                return {"ok": False, "error": "the Disnuts service isn't running"}
        result = {}

        def talk():
            _write(k, h, json.dumps({"op": op}).encode() + b"\n", flush=False)
            result["raw"] = _read_line(k, h, 64 * 1024)
        t = threading.Thread(target=talk, daemon=True)
        t.start()
        t.join(timeout_ms / 1000)
        if t.is_alive():                       # a stuck service must not freeze the app
            k.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
            k.CancelIoEx(h, None)
            t.join(2)
            return {"ok": False, "error": "the Disnuts service didn't answer"}
        try:
            out = json.loads(result.get("raw") or b"")
            return out if isinstance(out, dict) else {"ok": False, "error": "bad answer"}
        except ValueError:
            return {"ok": False, "error": "no answer from the Disnuts service"}
    finally:
        k.CloseHandle(h)


# ---- Windows service entry point ---------------------------------------------------------------------
def run_service():
    """`disnuts tunnel-service`: only meaningful when Windows' service manager starts it."""
    a = ctypes.WinDLL("advapi32", use_last_error=True)

    class SERVICE_STATUS(ctypes.Structure):
        _fields_ = [(n, wintypes.DWORD) for n in ("type", "state", "accepted", "exit", "svc_exit", "checkpoint", "wait")]

    HANDLER = ctypes.WINFUNCTYPE(wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p)
    MAIN = ctypes.WINFUNCTYPE(None, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR))

    class ENTRY(ctypes.Structure):
        _fields_ = [("name", wintypes.LPWSTR), ("proc", MAIN)]

    a.RegisterServiceCtrlHandlerExW.restype = ctypes.c_void_p
    a.RegisterServiceCtrlHandlerExW.argtypes = [wintypes.LPCWSTR, HANDLER, ctypes.c_void_p]
    a.SetServiceStatus.argtypes = [ctypes.c_void_p, ctypes.POINTER(SERVICE_STATUS)]
    state = {}

    def set_status(st, accepted=0, exit_code=0):
        s = SERVICE_STATUS(0x10, st, accepted, exit_code, 0, 0, 3000)
        a.SetServiceStatus(state["h"], ctypes.byref(s))

    @HANDLER
    def handler(control, event_type, event_data, context):
        if control in (1, 5):            # STOP, SHUTDOWN
            set_status(3)                # STOP_PENDING
            srv = state.get("server")
            if srv:
                srv.stop()
        return 0

    @MAIN
    def main(argc, argv):
        state["h"] = a.RegisterServiceCtrlHandlerExW(SERVICE_NAME, handler, None)
        mgr = Manager()
        try:
            state["server"] = PipeServer(mgr)
        except OSError:
            set_status(1, exit_code=1)
            return
        set_status(4, accepted=0x1 | 0x4)    # RUNNING; accepts STOP and SHUTDOWN
        try:
            state["server"].serve_forever()
        finally:
            mgr.down_if(*(mgr.owner or ("", 0)))
            set_status(1)                    # STOPPED

    table = (ENTRY * 2)(ENTRY(SERVICE_NAME, main), ENTRY(None, MAIN()))
    if not a.StartServiceCtrlDispatcherW(table):
        err = ctypes.get_last_error()
        if err == 1063:                      # not started by the service manager
            raise SystemExit("`disnuts tunnel-service` is started by Windows as the DisnutsTunnel service "
                             "(DisnutsSetup.exe installs it). There's nothing to do here.")
        raise SystemExit(f"service start failed ({err})")


# ---- install / remove (run by DisnutsSetup.exe, already elevated) ------------------------------------
def _protected_location(exe: Path) -> bool:
    """The service runs this exe as SYSTEM: it must sit where only administrators can write (Program Files)."""
    roots = [os.environ.get(k) for k in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")]
    return any(r and same_path(os.path.commonpath([str(exe), r]), r) for r in roots if r)


def install_service(exe: Path) -> str:
    exe = Path(exe).resolve()
    if not _protected_location(exe):
        raise SystemExit(f"Refusing to register the service for {exe}: install Disnuts under Program Files first.")
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.OpenSCManagerW.restype = a.CreateServiceW.restype = a.OpenServiceW.restype = wintypes.HANDLE
    a.CreateServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p,
                                 wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR]
    a.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    a.ChangeServiceConfigW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
                                       wintypes.LPCWSTR, ctypes.c_void_p, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.LPCWSTR, wintypes.LPCWSTR]
    a.ChangeServiceConfig2W.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    a.StartServiceW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    a.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    cmd = f'"{exe}" tunnel-service'
    scm = a.OpenSCManagerW(None, None, 0x2)                     # SC_MANAGER_CREATE_SERVICE
    if not scm:
        raise SystemExit("Registering the service needs admin.")
    try:
        svc = a.CreateServiceW(scm, SERVICE_NAME, "Disnuts connection", 0xF01FF, 0x10, 2, 1, cmd,
                               None, None, None, None, None)   # own process, auto start, LocalSystem
        if not svc and ctypes.get_last_error() == 1073:          # already there: point it at this exe
            svc = a.OpenServiceW(scm, SERVICE_NAME, 0xF01FF)
            if svc:
                a.ChangeServiceConfigW(svc, 0x10, 2, 1, cmd, None, None, None, None, None, None)
        if not svc:
            raise SystemExit(f"Couldn't register the service ({ctypes.get_last_error()}).")
        desc = ctypes.c_wchar_p("Connects Disnuts to your friends' server when the Disnuts app asks, "
                                "so Windows doesn't need to ask for admin every time.")
        a.ChangeServiceConfig2W(svc, 1, ctypes.byref(desc))     # SERVICE_CONFIG_DESCRIPTION
        a.StartServiceW(svc, 0, None)
        a.CloseServiceHandle(svc)
    finally:
        a.CloseServiceHandle(scm)
    return cmd


def uninstall_service():
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.OpenSCManagerW.restype = a.OpenServiceW.restype = wintypes.HANDLE
    a.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    a.ControlService.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p]
    a.DeleteService.argtypes = [wintypes.HANDLE]
    a.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    scm = a.OpenSCManagerW(None, None, 0x1)
    if not scm:
        return
    try:
        svc = a.OpenServiceW(scm, SERVICE_NAME, 0x10000 | 0x20)  # DELETE | SERVICE_STOP
        if svc:
            buf = (wintypes.DWORD * 7)()
            a.ControlService(svc, 1, buf)                        # STOP
            a.DeleteService(svc)
            a.CloseServiceHandle(svc)
    finally:
        a.CloseServiceHandle(scm)
