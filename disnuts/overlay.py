"""The in-game voice overlay: a corner stack of talking avatars over your game (Windows).

A tiny click-through window on its own thread inside the Disnuts process. Nothing is injected into
the game: it's a normal topmost layered window, drawn by Windows' compositor over borderless and
windowed games (exclusive fullscreen hides it; that's a Windows limit).

  - WS_EX_LAYERED | TRANSPARENT | NOACTIVATE | TOOLWINDOW | TOPMOST, WS_POPUP: never takes focus
    or clicks, never on the taskbar or in Alt+Tab
  - per-pixel alpha: a 32-bit premultiplied DIB shown with UpdateLayeredWindow, redrawn only when
    a tile changes. Idle, the thread sits in GetMessageW (no CPU at all); a 40 ms timer runs only
    while someone talks or a tile is still fading, then it's killed
  - per-monitor DPI v2; sits on the monitor of the window in front; hidden while Disnuts itself is
    in front and when you're not in voice
  - every picture is ready-made (overlay_pack): each redraw is a few memory copies and AlphaBlends

The page feeds it (webshell.ShellApi.overlay): who's in voice, their pictures, their levels.
The rules for what a tile shows live in overlay_logic.
"""
from __future__ import annotations

import ctypes
import logging
import os
import threading
import time
from ctypes import wintypes as W

from . import overlay_logic as L
from . import overlay_pack as P

log = logging.getLogger("disnuts.overlay")

SHADOW_A = 140                       # rgba(0,0,0,.55), premultiplied
UNDERLINE = (0x1E, 0x32, 0xD8)       # #d8321e (BGR): muted for me
PLACEHOLDER = (0x0B, 0x1D, 0x2A)     # #2a1d0b until a picture arrives
MARK_RED = (0x2A, 0x3B, 0xFF)        # #ff3b2a (BGR): muted or deafened by themselves
MARK_BACK = (0x0A, 0x12, 0x1C)       # #1c120a behind it, in a 1 px black outline

# Their own mute / deafen, bottom-right inside the tile. Hand-drawn for each tile size (4K doubles the
# whole 30x36 tile, never the mark alone): "#" red, "-" backing. The outline goes round it, sharing
# the tile's own black edge, so the box is 11x11 on 30x36 and 14x14 on 40x48.
MARKS = {
    (30, 36): {
        "m": ("---###---",
              "-#-###---",
              "-##-##-#-",
              "-#-#-#-#-",
              "-#--#--#-",
              "--####---",
              "----#-#--",
              "----#--#-",
              "--#####--"),
        "d": ("--#####--",
              "-#-----#-",
              "#-#-----#",
              "#--#----#",
              "###-#-###",
              "###--#-##",
              "###---#-#",
              "###---##-",
              "---------"),
    },
    (40, 48): {
        "m": ("------------",
              "-#--####----",
              "--#-####----",
              "---#-###----",
              "-##-#-##-##-",
              "-##-##-#-##-",
              "--##--#-##--",
              "---#####----",
              "-----##-#---",
              "-----##--#--",
              "---######-#-",
              "------------"),
        "d": ("------------",
              "-#-######---",
              "--#-----##--",
              "-###-----##-",
              "-#--#-----#-",
              "-#---#----#-",
              "-###--#-###-",
              "-####--#-##-",
              "-####--##-#-",
              "-####--###--",
              "--##----###-",
              "------------"),
    },
}


# ---- tile pictures (pure, tested) -----------------------------------------------------------------
def _blend(px: bytearray, w: int, x: int, y: int, bgr, a: float):
    i = (y * w + x) * 4
    k = 1 - a
    px[i] = int(px[i] * k + bgr[0] * a + 0.5)
    px[i + 1] = int(px[i + 1] * k + bgr[1] * a + 0.5)
    px[i + 2] = int(px[i + 2] * k + bgr[2] * a + 0.5)
    px[i + 3] = int(px[i + 3] * k + 255 * a + 0.5)


def chrome(pic: bytes, w: int, h: int, muted: bool = False, mark: str = "") -> bytearray:
    """The round-1 chip over a picture: scan haze, faint top-left bevel, dark bottom-right, 1 px
    black edge (and the red underline when muted for me). Same order as the mockup's drawTile.
    mark "m" / "d": their own mute / deafen, drawn last so it shows on a muted-for-me tile too."""
    px = bytearray(P.greyscale(pic) if muted else pic)
    for y in range(h - 1, -1, -3):
        for x in range(w):
            _blend(px, w, x, y, (0, 0, 0), 0.10)
    for x in range(1, w - 1):
        _blend(px, w, x, 1, (145, 211, 255), 0.18)
    for y in range(2, h - 1):
        _blend(px, w, 1, y, (145, 211, 255), 0.18)
    for x in range(1, w - 1):
        _blend(px, w, x, h - 2, (0, 0, 0), 0.45)
    for y in range(1, h - 2):
        _blend(px, w, w - 2, y, (0, 0, 0), 0.45)
    black = b"\x00\x00\x00\xff"
    px[0:w * 4] = black * w
    px[(h - 1) * w * 4:h * w * 4] = black * w
    for y in range(h):
        px[y * w * 4:y * w * 4 + 4] = black
        px[(y * w + w - 1) * 4:(y * w + w) * 4] = black
    if muted:
        red = bytes(UNDERLINE) + b"\xff"
        for y in (h - 2, h - 1):
            px[y * w * 4:(y + 1) * w * 4] = red * w
    rows = (MARKS.get((w, h)) or MARKS[(30, 36) if w < 40 else (40, 48)]).get(mark)
    if rows:
        n = len(rows) + 2
        x0, y0 = w - n, h - n
        colors = {"#": bytes(MARK_RED) + b"\xff", "-": bytes(MARK_BACK) + b"\xff"}
        for y in range(n):
            for x in range(n):
                edge = x in (0, n - 1) or y in (0, n - 1)
                i = ((y0 + y) * w + x0 + x) * 4
                px[i:i + 4] = black if edge else colors[rows[y - 1][x - 1]]
    return px


def compose_tile(pic: bytes, w: int, h: int, mag: int = 1, muted: bool = False, mark: str = "") -> tuple[bytes, int, int]:
    """One tile with its 2 px drop shadow, ready to AlphaBlend: (BGRA, width, height). The tile and
    its shadow fade together (the mockup's opacity on the whole tile)."""
    tile = chrome(pic, w, h, muted, mark)
    gw, gh = w + 2, h + 2
    g = bytearray(gw * gh * 4)
    shadow_row = bytes((0, 0, 0, SHADOW_A)) * w
    for y in range(2, gh):
        g[(y * gw + 2) * 4:(y * gw + 2 + w) * 4] = shadow_row
    for y in range(h):
        g[y * gw * 4:(y * gw + w) * 4] = tile[y * w * 4:(y + 1) * w * 4]
    if mag > 1:
        out = bytearray()
        for y in range(gh):
            row = g[y * gw * 4:(y + 1) * gw * 4]
            big = b"".join(bytes(row[i:i + 4]) * mag for i in range(0, len(row), 4))
            out += big * mag
        return bytes(out), gw * mag, gh * mag
    return bytes(g), gw, gh


def placeholder(w: int, h: int) -> bytes:
    return (bytes(PLACEHOLDER) + b"\xff") * (w * h)


# ---- people ------------------------------------------------------------------------------------------
class Person:
    def __init__(self, k: str, me: bool = False):
        self.k = k
        self.me = me
        self.pk = ""
        self.pics: P.Pictures | None = None
        self.talker = L.Talker("still", False)
        self.cache: dict = {}
        self.lvl = 0.0

    def set_pics(self, pics: P.Pictures | None):
        if pics is self.pics:
            return
        self.pics = pics
        self.cache.clear()
        if pics is None:
            kind, blink = "still", False
        elif pics.mouth:
            kind, blink = "mouth", pics.blink
        elif not pics.tilt:
            kind, blink = "initials", False
        else:
            kind, blink = "still", pics.blink
        self.talker.kind = kind
        self.talker.blink_ok = blink

    def tile(self, m: dict):
        """This person's current tile, composed once per look and kept."""
        cell, tilt, dy = self.talker.shown()
        muted, mark = self.talker.muted, self.talker.mark
        key = (cell, tilt, dy, muted, mark, m["pic"], m["mag"])
        got = self.cache.get(key)
        if got is None:
            w, h = m["pic"]
            pic = self.pics.get((w, h), cell, tilt, dy) if self.pics else None
            if pic is None and self.pics:          # page sent another size only: nearest we have
                pic = None
            got = compose_tile(pic or placeholder(w, h), w, h, m["mag"], muted, mark)
            if len(self.cache) > 64:
                self.cache.clear()
            self.cache[key] = got
        return got


class Model:
    """Everything the overlay knows, fed by the page; no window here (tests drive it directly)."""

    def __init__(self, rng=None):
        self.on = True
        self.corner = "tl"
        self.show = "all"
        self.in_voice = False
        self.people: dict[str, Person] = {}
        self.order: list[str] = []
        self.me: str | None = None
        self.pics: dict[str, P.Pictures] = {}
        self.wanted: set[str] = set()
        self.rng = rng

    def _pics_for(self, pk: str):
        if not pk:
            return None
        got = self.pics.get(pk)
        if got is None and pk.startswith("preset:"):
            got = P.load_preset(pk[7:])
            if got is not None:
                self.pics[pk] = got
        return got

    def _person(self, k: str, me: bool) -> Person:
        p = self.people.get(k)
        if p is None:
            p = self.people[k] = Person(k, me)
            if self.rng is not None:
                p.talker.rng = self.rng
        p.me = me
        return p

    def feed(self, d: dict) -> bool:
        """Apply a state from the page: {on, corner, show, inVoice, people: [{k, pk, lvl, muted, mark}],
        me: {k, pk, lvl, mark}}. muted: muted for me; mark: "m" / "d" when they muted or deafened
        themselves. True when who's shown (or how) changed."""
        before = (self.on, self.corner, self.show, self.in_voice, tuple(self.order), self.me,
                  tuple((p.k, p.pk, p.talker.muted, p.talker.mark) for p in self.people.values()))
        self.on = bool(d.get("on", True))
        self.corner = d.get("corner") if d.get("corner") in L.CORNERS else "tl"
        self.show = d.get("show") if d.get("show") in L.SHOW_MODES else "all"
        self.in_voice = bool(d.get("inVoice"))
        seen = []
        rows = [r for r in (d.get("people") or []) if isinstance(r, dict)][:24]
        me = d.get("me") if isinstance(d.get("me"), dict) else None
        for r, is_me in [(r, False) for r in rows] + ([(me, True)] if me else []):
            k = str(r.get("k") or "")[:64]
            if not k or k in seen:
                continue
            seen.append(k)
            p = self._person(k, is_me)
            pk = str(r.get("pk") or "")[:200]
            if pk != p.pk:
                p.pk = pk
                p.set_pics(self._pics_for(pk))
            elif p.pics is None and pk:
                p.set_pics(self._pics_for(pk))
            try:
                p.lvl = max(0.0, min(1.0, float(r.get("lvl") or 0)))
            except (TypeError, ValueError):
                p.lvl = 0.0
            muted = bool(r.get("muted")) and not is_me
            if muted != p.talker.muted:
                p.talker.muted = muted
            p.talker.mark = r.get("mark") if r.get("mark") in ("m", "d") else ""
        for k in list(self.people):
            if k not in seen:
                del self.people[k]
        self.me = seen[-1] if me and seen and self.people.get(seen[-1]) and self.people[seen[-1]].me else None
        self.order = [k for k in seen if k != self.me]
        self.wanted = {p.pk for p in self.people.values() if p.pk.startswith("pic:") and p.pk not in self.pics}
        after = (self.on, self.corner, self.show, self.in_voice, tuple(self.order), self.me,
                 tuple((p.k, p.pk, p.talker.muted, p.talker.mark) for p in self.people.values()))
        return before != after

    def add_pictures(self, pk: str, pics: P.Pictures):
        self.pics[pk] = pics
        if len(self.pics) > 48:                    # people come and go: keep the ones in use
            used = {p.pk for p in self.people.values()}
            for k in [k for k in self.pics if k not in used][:len(self.pics) - 48]:
                del self.pics[k]
        for p in self.people.values():
            if p.pk == pk:
                p.set_pics(pics)

    def step(self, t: float) -> bool:
        changed = False
        for p in self.people.values():
            if p.talker.step(t, p.lvl):
                changed = True
        return changed

    def busy(self, t: float) -> bool:
        for p in self.people.values():
            tk = p.talker
            if tk.busy() or tk.fade.moving(t) or p.lvl >= L.GATE:
                return True
            if self.show == "talk" and t - tk.talk_end < L.TALKERS_ONLY_LINGER_MS:
                return True
        return False

    def shown(self, t: float) -> tuple[list[Person], Person | None]:
        others = [self.people[k] for k in self.order if self.people[k].talker.visible(t, self.show)]
        me = self.people.get(self.me) if self.me else None
        if me is not None and not me.talker.visible(t, self.show):
            me = None
        return others, me

    def active(self) -> bool:
        return self.on and self.in_voice and bool(self.people)


# ---- Win32 -----------------------------------------------------------------------------------------
if os.name == "nt":
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    msimg32 = ctypes.WinDLL("msimg32")
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
    WINEVENTPROC = ctypes.WINFUNCTYPE(None, W.HANDLE, W.DWORD, W.HWND, W.LONG, W.LONG, W.DWORD, W.DWORD)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", W.UINT), ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON),
                    ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR),
                    ("lpszClassName", W.LPCWSTR), ("hIconSm", W.HICON)]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                    ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                    ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                    ("biClrImportant", W.DWORD)]

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT), ("dwFlags", W.DWORD)]

    _sigs = [
        (user32.RegisterClassExW, [ctypes.POINTER(WNDCLASSEXW)], W.ATOM),
        (user32.CreateWindowExW, [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID], W.HWND),
        (user32.DefWindowProcW, [W.HWND, W.UINT, W.WPARAM, W.LPARAM], LRESULT),
        (user32.DestroyWindow, [W.HWND], W.BOOL),
        (user32.GetMessageW, [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT], W.BOOL),
        (user32.TranslateMessage, [ctypes.POINTER(W.MSG)], W.BOOL),
        (user32.DispatchMessageW, [ctypes.POINTER(W.MSG)], LRESULT),
        (user32.PostMessageW, [W.HWND, W.UINT, W.WPARAM, W.LPARAM], W.BOOL),
        (user32.PostQuitMessage, [ctypes.c_int], None),
        (user32.SetTimer, [W.HWND, ctypes.c_size_t, W.UINT, W.LPVOID], ctypes.c_size_t),
        (user32.KillTimer, [W.HWND, ctypes.c_size_t], W.BOOL),
        (user32.ShowWindow, [W.HWND, ctypes.c_int], W.BOOL),
        (user32.SetWindowPos, [W.HWND, W.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.UINT], W.BOOL),
        (user32.UpdateLayeredWindow, [W.HWND, W.HDC, ctypes.POINTER(W.POINT), ctypes.POINTER(W.SIZE), W.HDC,
                                      ctypes.POINTER(W.POINT), W.COLORREF, ctypes.POINTER(W.DWORD), W.DWORD], W.BOOL),
        (user32.GetForegroundWindow, [], W.HWND),
        (user32.GetWindowThreadProcessId, [W.HWND, ctypes.POINTER(W.DWORD)], W.DWORD),
        (user32.MonitorFromWindow, [W.HWND, W.DWORD], W.HMONITOR),
        (user32.GetMonitorInfoW, [W.HMONITOR, ctypes.POINTER(MONITORINFO)], W.BOOL),
        (user32.SetWinEventHook, [W.DWORD, W.DWORD, W.HMODULE, WINEVENTPROC, W.DWORD, W.DWORD, W.DWORD], W.HANDLE),
        (user32.UnhookWinEvent, [W.HANDLE], W.BOOL),
        (user32.GetDC, [W.HWND], W.HDC),
        (user32.ReleaseDC, [W.HWND, W.HDC], ctypes.c_int),
        (gdi32.CreateCompatibleDC, [W.HDC], W.HDC),
        (gdi32.DeleteDC, [W.HDC], W.BOOL),
        (gdi32.CreateDIBSection, [W.HDC, ctypes.c_void_p, W.UINT, ctypes.POINTER(ctypes.c_void_p), W.HANDLE, W.DWORD],
         W.HBITMAP),
        (gdi32.SelectObject, [W.HDC, W.HGDIOBJ], W.HGDIOBJ),
        (gdi32.DeleteObject, [W.HGDIOBJ], W.BOOL),
        (gdi32.GdiFlush, [], W.BOOL),
        (msimg32.AlphaBlend, [W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HDC, ctypes.c_int,
                              ctypes.c_int, ctypes.c_int, ctypes.c_int, W.DWORD], W.BOOL),
        (kernel32.GetModuleHandleW, [W.LPCWSTR], W.HMODULE),
        (kernel32.GetCurrentProcessId, [], W.DWORD),
    ]
    for _f, _a, _r in _sigs:
        _f.argtypes = _a
        _f.restype = _r

WS_POPUP = 0x80000000
WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_NOACTIVATE = 0x80000, 0x20, 0x08000000
WS_EX_TOOLWINDOW, WS_EX_TOPMOST = 0x80, 0x8
WM_DESTROY, WM_TIMER, WM_DISPLAYCHANGE, WM_DPICHANGED, WM_APP = 0x0002, 0x0113, 0x007E, 0x02E0, 0x8000
WM_FEED, WM_PICS, WM_STOP, WM_FG = WM_APP + 1, WM_APP + 2, WM_APP + 3, WM_APP + 4
SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
HWND_TOPMOST = -1
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
ULW_ALPHA = 2
AC_SRC_ALPHA = 1
EVENT_SYSTEM_FOREGROUND = 3
MONITOR_DEFAULTTOPRIMARY = 1
TIMER_ID = 1
CLASS_NAME = "DisnutsOverlay"


def _blendfunc(alpha: int) -> int:
    return (0) | (0 << 8) | (max(0, min(255, alpha)) << 16) | (AC_SRC_ALPHA << 24)


class _Dib:
    """A memory DC with a top-down 32-bit DIB selected into it."""

    def __init__(self, w: int, h: int):
        self.w, self.h = w, h
        bi = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
        self.dc = gdi32.CreateCompatibleDC(None)
        self.bits = ctypes.c_void_p()
        self.bmp = gdi32.CreateDIBSection(self.dc, ctypes.byref(bi), 0, ctypes.byref(self.bits), None, 0)
        if not self.bmp:
            gdi32.DeleteDC(self.dc)
            raise OSError("CreateDIBSection failed")
        self.old = gdi32.SelectObject(self.dc, self.bmp)

    def clear(self):
        gdi32.GdiFlush()
        ctypes.memset(self.bits, 0, self.w * self.h * 4)

    def put(self, data: bytes):
        gdi32.GdiFlush()
        ctypes.memmove(self.bits, data, min(len(data), self.w * self.h * 4))

    def close(self):
        gdi32.SelectObject(self.dc, self.old)
        gdi32.DeleteObject(self.bmp)
        gdi32.DeleteDC(self.dc)


class Overlay:
    """The window and its thread. Thread-safe entry points: feed(), pictures(), stop()."""

    def __init__(self, clock=time.perf_counter):
        self.model = Model()
        self._clock = clock
        self._lock = threading.Lock()
        self._pending: dict | None = None
        self._pending_pics: list = []
        self._hwnd = None
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._timer = False
        self._shown = False
        self._win: _Dib | None = None
        self._scratch: dict = {}
        self._mon = None
        self._metrics = None
        self._fg_ours = False
        self._pid = 0
        self._sig = None
        self.redraws = 0
        self.last_rect = None

    # ---- any thread -----------------------------------------------------------------------------
    def start(self) -> bool:
        if os.name != "nt":
            return False
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="disnuts-overlay", daemon=True)
            self._thread.start()
        self._ready.wait(5)
        return bool(self._hwnd)

    def feed(self, state: dict):
        with self._lock:
            self._pending = state
        self._post(WM_FEED)

    def pictures(self, pk: str, pics: P.Pictures):
        with self._lock:
            self._pending_pics.append((pk, pics))
        self._post(WM_PICS)

    def wanted(self) -> list[str]:
        with self._lock:
            return sorted(self.model.wanted)

    def stop(self):
        self._post(WM_STOP)
        if self._thread is not None:
            self._thread.join(3)
            self._thread = None

    def _post(self, msg):
        if self._hwnd:
            user32.PostMessageW(self._hwnd, msg, 0, 0)

    # ---- overlay thread -----------------------------------------------------------------------
    def _now(self) -> float:
        return self._clock() * 1000.0

    def _run(self):
        try:
            try:   # per-monitor DPI v2 for this thread's window, whatever the rest of the process uses
                user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
                user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
            except (AttributeError, OSError):
                pass
            self._pid = kernel32.GetCurrentProcessId()
            hinst = kernel32.GetModuleHandleW(None)
            self._wndproc = WNDPROC(self._proc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc
            wc.hInstance = hinst
            wc.lpszClassName = CLASS_NAME
            user32.RegisterClassExW(ctypes.byref(wc))      # 0 when already registered: fine
            ex = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
            hwnd = user32.CreateWindowExW(ex, CLASS_NAME, "Disnuts overlay", WS_POPUP, 0, 0, 1, 1,
                                          None, None, hinst, None)
            if not hwnd:
                log.warning("overlay window not created (%s)", ctypes.get_last_error())
                return
            self._hwnd = hwnd
            self._fgproc = WINEVENTPROC(self._on_foreground)
            self._hook = user32.SetWinEventHook(EVENT_SYSTEM_FOREGROUND, EVENT_SYSTEM_FOREGROUND, None,
                                                self._fgproc, 0, 0, 0)
            self._check_foreground()
        finally:
            self._ready.set()
        msg = W.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        if self._hook:
            user32.UnhookWinEvent(self._hook)
        self._free()
        self._hwnd = None

    def _free(self):
        for d in self._scratch.values():
            d.close()
        self._scratch.clear()
        if self._win:
            self._win.close()
            self._win = None

    def _proc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_TIMER:
                self._tick()
                return 0
            if msg == WM_FEED:
                self._take_feed()
                return 0
            if msg == WM_PICS:
                self._take_pics()
                return 0
            if msg == WM_FG:
                self._check_foreground()
                return 0
            if msg in (WM_DISPLAYCHANGE, WM_DPICHANGED):
                self._mon = None
                self._render(force=True)
                return 0
            if msg == WM_STOP:
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("overlay")
        return user32.DefWindowProcW(hwnd, msg, wp, lp)

    def _on_foreground(self, hook, event, hwnd, obj, child, thread, ms):
        try:
            self._check_foreground()
        except Exception:
            log.exception("overlay foreground")

    def _check_foreground(self):
        fg = user32.GetForegroundWindow()
        pid = W.DWORD(0)
        if fg:
            user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
        self._fg_ours = bool(fg) and pid.value == self._pid
        mon = user32.MonitorFromWindow(fg, MONITOR_DEFAULTTOPRIMARY) if fg else None
        if mon != self._mon_handle_or_none():
            self._mon = None
        self._fg_mon = mon
        if self._shown and self._hwnd:      # another topmost window may have come in front of us
            user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        self._render(force=True)

    def _mon_handle_or_none(self):
        return self._mon[0] if self._mon else None

    def _monitor(self):
        if self._mon is None:
            h = getattr(self, "_fg_mon", None) or user32.MonitorFromWindow(None, MONITOR_DEFAULTTOPRIMARY)
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            user32.GetMonitorInfoW(h, ctypes.byref(mi))
            r = mi.rcMonitor
            dpi = 96
            try:
                x, y = W.UINT(), W.UINT()
                if ctypes.windll.shcore.GetDpiForMonitor(h, 0, ctypes.byref(x), ctypes.byref(y)) == 0:
                    dpi = x.value
            except (AttributeError, OSError):
                pass
            rect = (r.left, r.top, r.right, r.bottom)
            self._mon = (h, rect, dpi)
            self._metrics = L.tile_metrics(r.right - r.left, r.bottom - r.top, dpi)
        return self._mon[1], self._metrics

    def _take_feed(self):
        with self._lock:
            d, self._pending = self._pending, None
        if d is None:
            return
        with self._lock:
            roster = self.model.feed(d)
        t = self._now()
        changed = self.model.step(t) or roster
        self._render(force=changed)
        self._arm(t)

    def _take_pics(self):
        with self._lock:
            got, self._pending_pics = self._pending_pics, []
            for pk, pics in got:
                self.model.add_pictures(pk, pics)
            self.model.wanted = {p.pk for p in self.model.people.values()
                                 if p.pk.startswith("pic:") and p.pk not in self.model.pics}
        if got:
            self._render(force=True)

    def _tick(self):
        t = self._now()
        changed = self.model.step(t)
        fading = any(p.talker.fade.moving(t) for p in self.model.people.values())
        self._render(force=changed or fading)
        self._arm(t)

    def _arm(self, t):
        want = self._shown and self.model.busy(t)
        if want and not self._timer:
            user32.SetTimer(self._hwnd, TIMER_ID, L.TICK_MS, None)
            self._timer = True
        elif not want and self._timer:
            user32.KillTimer(self._hwnd, TIMER_ID)
            self._timer = False

    def _hide(self):
        if self._shown:
            user32.ShowWindow(self._hwnd, SW_HIDE)
            self._shown = False
        if self._timer:
            user32.KillTimer(self._hwnd, TIMER_ID)
            self._timer = False

    def _render(self, force=False):
        if not self._hwnd:
            return
        m = self.model
        t = self._now()
        if not m.active() or self._fg_ours:
            self._hide()
            return
        mon, met = self._monitor()
        others, me = m.shown(t)
        (x, y, w, h), spots = L.layout(len(others), me is not None, m.corner, met, mon)
        if not spots:
            self._hide()
            return
        sig = (tuple(p.k for p in others), me is not None, x, y, w, h)
        if not force and self._shown and sig == self._sig:
            return
        self._sig = sig
        if self._win is None or (self._win.w, self._win.h) != (w, h):
            if self._win:
                self._win.close()
            self._win = _Dib(w, h)
        self._win.clear()
        for p, (tx, ty) in zip(others + ([me] if me else []), spots):
            data, gw, gh = p.tile(met)
            sc = self._scratch.get((gw, gh))
            if sc is None:
                sc = self._scratch[(gw, gh)] = _Dib(gw, gh)
            sc.put(data)
            a = int(round(p.talker.fade.value(t) * 255))
            msimg32.AlphaBlend(self._win.dc, tx, ty, gw, gh, sc.dc, 0, 0, gw, gh, _blendfunc(a))
        gdi32.GdiFlush()
        pt, sz, src = W.POINT(x, y), W.SIZE(w, h), W.POINT(0, 0)
        bf = W.DWORD(_blendfunc(255))
        user32.UpdateLayeredWindow(self._hwnd, None, ctypes.byref(pt), ctypes.byref(sz), self._win.dc,
                                   ctypes.byref(src), 0, ctypes.byref(bf), ULW_ALPHA)
        self.redraws += 1
        self.last_rect = (x, y, w, h)
        if not self._shown:
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            self._shown = True
        self._arm(t)
