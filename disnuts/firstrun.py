"""The generic Disnuts app's very first start, with no questions asked when possible.

  1. If the clipboard already holds an invite (the join page copies it there), use it silently.
  2. Otherwise open a small window (same app-window browser as Disnuts itself, served from
     127.0.0.1 only, behind a random key) with one box: paste the link your friend sent.
  3. No browser at all: fall back to the console prompt (invitecode.first_run).

The friend never sees technical words here: messages talk about "invites" and "links" only.
"""
from __future__ import annotations

import json
import secrets
import subprocess
import threading
import time
from pathlib import Path

from .invitecode import InviteError, decode, read_clipboard, save_profile
from .joinparse import JoinError, profile_from_text

GENERIC = ("That doesn't look like a whole Disnuts invite. Copy the full link your friend sent you and paste "
           "it here.")


def friendly(e: InviteError) -> str:
    msg = str(e)
    if isinstance(e, JoinError) or msg.startswith("This invite has expired"):
        return msg
    return GENERIC


def clipboard_profile(clipboard=None, now: float | None = None) -> dict | None:
    """A valid invite from the clipboard, or None (nothing there, something else, broken or expired)."""
    try:
        text = (clipboard or read_clipboard)() or ""
    except Exception:
        return None
    if "DN" not in text.upper() or len(text) > 20000:
        return None
    try:
        return decode(text, now)
    except InviteError:
        return None


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src data:; base-uri 'none'; form-action 'none'">
<meta name="referrer" content="no-referrer"><title>Disnuts</title>
<style>
html,body{margin:0;height:100%;background:#0b0804;color:#ffd391;font:15px/1.45 "Share Tech Mono",Consolas,"Cascadia Mono",monospace}
body{display:grid;place-items:center}
.box{width:min(460px,90vw);background:#100b04;border:2px solid #ffb642;box-shadow:6px 6px 0 #000}
.brand{background:#ffb642 url(data:image/svg+xml;base64,PHN2ZyB4bWxucz0iaHR0cDovL3d3dy53My5vcmcvMjAwMC9zdmciIHZpZXdCb3g9IjAgMCAzMiAzMiIgd2lkdGg9IjI1NiIgaGVpZ2h0PSIyNTYiIHNoYXBlLXJlbmRlcmluZz0iY3Jpc3BFZGdlcyI+PHJlY3QgeD0iNCIgeT0iMCIgd2lkdGg9IjI0IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIyIiB5PSIxIiB3aWR0aD0iMjgiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjEiIHk9IjIiIHdpZHRoPSIzMCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMSIgeT0iMyIgd2lkdGg9IjMwIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSI0IiB3aWR0aD0iMzIiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjUiIHdpZHRoPSIxMiIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMTIiIHk9IjUiIHdpZHRoPSI4IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyMCIgeT0iNSIgd2lkdGg9IjEyIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSI2IiB3aWR0aD0iMTAiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjEwIiB5PSI2IiB3aWR0aD0iMTIiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjIyIiB5PSI2IiB3aWR0aD0iMTAiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjciIHdpZHRoPSI5IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSI5IiB5PSI3IiB3aWR0aD0iMTQiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjIzIiB5PSI3IiB3aWR0aD0iOSIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMCIgeT0iOCIgd2lkdGg9IjgiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjgiIHk9IjgiIHdpZHRoPSI1IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIxMyIgeT0iOCIgd2lkdGg9IjYiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjE5IiB5PSI4IiB3aWR0aD0iNSIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjQiIHk9IjgiIHdpZHRoPSI4IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSI5IiB3aWR0aD0iNyIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iNyIgeT0iOSIgd2lkdGg9IjQiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjExIiB5PSI5IiB3aWR0aD0iMTAiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjIxIiB5PSI5IiB3aWR0aD0iNCIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjUiIHk9IjkiIHdpZHRoPSI3IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSIxMCIgd2lkdGg9IjYiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjYiIHk9IjEwIiB3aWR0aD0iNCIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMTAiIHk9IjEwIiB3aWR0aD0iMTIiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjIyIiB5PSIxMCIgd2lkdGg9IjQiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjI2IiB5PSIxMCIgd2lkdGg9IjYiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjExIiB3aWR0aD0iNiIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iNiIgeT0iMTEiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSI5IiB5PSIxMSIgd2lkdGg9IjE0IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIyMyIgeT0iMTEiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyNiIgeT0iMTEiIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSIxMiIgd2lkdGg9IjUiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjUiIHk9IjEyIiB3aWR0aD0iNCIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iOSIgeT0iMTIiIHdpZHRoPSIxNCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMjMiIHk9IjEyIiB3aWR0aD0iNCIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjciIHk9IjEyIiB3aWR0aD0iNSIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMCIgeT0iMTMiIHdpZHRoPSI1IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSI1IiB5PSIxMyIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjgiIHk9IjEzIiB3aWR0aD0iMTYiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjI0IiB5PSIxMyIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjI3IiB5PSIxMyIgd2lkdGg9IjUiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjE0IiB3aWR0aD0iNSIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iNSIgeT0iMTQiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSI4IiB5PSIxNCIgd2lkdGg9IjE2IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIyNCIgeT0iMTQiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyNyIgeT0iMTQiIHdpZHRoPSI1IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSIxNSIgd2lkdGg9IjUiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjUiIHk9IjE1IiB3aWR0aD0iMyIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iOCIgeT0iMTUiIHdpZHRoPSIxNiIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMjQiIHk9IjE1IiB3aWR0aD0iMyIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjciIHk9IjE1IiB3aWR0aD0iNSIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMCIgeT0iMTYiIHdpZHRoPSI0IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSI0IiB5PSIxNiIgd2lkdGg9IjciIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjExIiB5PSIxNiIgd2lkdGg9IjEwIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIyMSIgeT0iMTYiIHdpZHRoPSI3IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyOCIgeT0iMTYiIHdpZHRoPSI0IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSIxNyIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjMiIHk9IjE3IiB3aWR0aD0iOCIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMTEiIHk9IjE3IiB3aWR0aD0iMTAiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjIxIiB5PSIxNyIgd2lkdGg9IjgiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjI5IiB5PSIxNyIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjE4IiB3aWR0aD0iMyIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMyIgeT0iMTgiIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSI5IiB5PSIxOCIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzVFNTYwQSIvPjxyZWN0IHg9IjEwIiB5PSIxOCIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjExIiB5PSIxOCIgd2lkdGg9IjEwIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIyMSIgeT0iMTgiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyMiIgeT0iMTgiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiM1RTU2MEEiLz48cmVjdCB4PSIyMyIgeT0iMTgiIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyOSIgeT0iMTgiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSIxOSIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjMiIHk9IjE5IiB3aWR0aD0iNiIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iOSIgeT0iMTkiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiM1RTU2MEEiLz48cmVjdCB4PSIxMCIgeT0iMTkiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIxMSIgeT0iMTkiIHdpZHRoPSIxMCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMjEiIHk9IjE5IiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjIiIHk9IjE5IiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjNUU1NjBBIi8+PHJlY3QgeD0iMjMiIHk9IjE5IiB3aWR0aD0iNiIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjkiIHk9IjE5IiB3aWR0aD0iMyIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMCIgeT0iMjAiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIzIiB5PSIyMCIgd2lkdGg9IjYiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjkiIHk9IjIwIiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjNUU1NjBBIi8+PHJlY3QgeD0iMTAiIHk9IjIwIiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMTEiIHk9IjIwIiB3aWR0aD0iMTAiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjIxIiB5PSIyMCIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjIyIiB5PSIyMCIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzVFNTYwQSIvPjxyZWN0IHg9IjIzIiB5PSIyMCIgd2lkdGg9IjYiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjI5IiB5PSIyMCIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjIxIiB3aWR0aD0iMyIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMyIgeT0iMjEiIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSI5IiB5PSIyMSIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzVFNTYwQSIvPjxyZWN0IHg9IjEwIiB5PSIyMSIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjExIiB5PSIyMSIgd2lkdGg9IjEwIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIyMSIgeT0iMjEiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyMiIgeT0iMjEiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiM1RTU2MEEiLz48cmVjdCB4PSIyMyIgeT0iMjEiIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyOSIgeT0iMjEiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSIyMiIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjMiIHk9IjIyIiB3aWR0aD0iNiIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iOSIgeT0iMjIiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiM1RTU2MEEiLz48cmVjdCB4PSIxMCIgeT0iMjIiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIxMSIgeT0iMjIiIHdpZHRoPSIxMCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMjEiIHk9IjIyIiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjIiIHk9IjIyIiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjNUU1NjBBIi8+PHJlY3QgeD0iMjMiIHk9IjIyIiB3aWR0aD0iNiIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjkiIHk9IjIyIiB3aWR0aD0iMyIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMCIgeT0iMjMiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIzIiB5PSIyMyIgd2lkdGg9IjYiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjkiIHk9IjIzIiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjNUU1NjBBIi8+PHJlY3QgeD0iMTAiIHk9IjIzIiB3aWR0aD0iMSIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMTEiIHk9IjIzIiB3aWR0aD0iMTAiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjIxIiB5PSIyMyIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjIyIiB5PSIyMyIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzVFNTYwQSIvPjxyZWN0IHg9IjIzIiB5PSIyMyIgd2lkdGg9IjYiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjI5IiB5PSIyMyIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjI0IiB3aWR0aD0iMyIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMyIgeT0iMjQiIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSI5IiB5PSIyNCIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzVFNTYwQSIvPjxyZWN0IHg9IjEwIiB5PSIyNCIgd2lkdGg9IjEiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjExIiB5PSIyNCIgd2lkdGg9IjEwIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIyMSIgeT0iMjQiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyMiIgeT0iMjQiIHdpZHRoPSIxIiBoZWlnaHQ9IjEiIGZpbGw9IiM1RTU2MEEiLz48cmVjdCB4PSIyMyIgeT0iMjQiIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIyOSIgeT0iMjQiIHdpZHRoPSIzIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSIwIiB5PSIyNSIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjMiIHk9IjI1IiB3aWR0aD0iOCIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMTEiIHk9IjI1IiB3aWR0aD0iMTAiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjIxIiB5PSIyNSIgd2lkdGg9IjgiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjI5IiB5PSIyNSIgd2lkdGg9IjMiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjAiIHk9IjI2IiB3aWR0aD0iNCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iNCIgeT0iMjYiIHdpZHRoPSI3IiBoZWlnaHQ9IjEiIGZpbGw9IiMxQjFBMTIiLz48cmVjdCB4PSIxMSIgeT0iMjYiIHdpZHRoPSIxMCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMjEiIHk9IjI2IiB3aWR0aD0iNyIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjgiIHk9IjI2IiB3aWR0aD0iNCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMCIgeT0iMjciIHdpZHRoPSI2IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSI2IiB5PSIyNyIgd2lkdGg9IjIiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjgiIHk9IjI3IiB3aWR0aD0iOCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iMTYiIHk9IjI3IiB3aWR0aD0iNCIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjAiIHk9IjI3IiB3aWR0aD0iMTIiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjEiIHk9IjI4IiB3aWR0aD0iNiIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iNyIgeT0iMjgiIHdpZHRoPSIxMyIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjAiIHk9IjI4IiB3aWR0aD0iMTEiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjEiIHk9IjI5IiB3aWR0aD0iOCIgaGVpZ2h0PSIxIiBmaWxsPSIjQTc5QTBEIi8+PHJlY3QgeD0iOSIgeT0iMjkiIHdpZHRoPSIxMSIgaGVpZ2h0PSIxIiBmaWxsPSIjMUIxQTEyIi8+PHJlY3QgeD0iMjAiIHk9IjI5IiB3aWR0aD0iMTEiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjIiIHk9IjMwIiB3aWR0aD0iMTQiIGhlaWdodD0iMSIgZmlsbD0iI0E3OUEwRCIvPjxyZWN0IHg9IjE2IiB5PSIzMCIgd2lkdGg9IjQiIGhlaWdodD0iMSIgZmlsbD0iIzFCMUExMiIvPjxyZWN0IHg9IjIwIiB5PSIzMCIgd2lkdGg9IjEwIiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48cmVjdCB4PSI0IiB5PSIzMSIgd2lkdGg9IjI0IiBoZWlnaHQ9IjEiIGZpbGw9IiNBNzlBMEQiLz48L3N2Zz4NCg==) 12px center/26px 26px no-repeat;color:#1a1206;font:20px/1 "Share Tech Mono",Consolas,monospace;letter-spacing:.16em;padding:12px 14px 12px 48px}.brand b{color:#1a1206}
.in{padding:16px}
label{display:block;margin-bottom:8px;color:#d9b27a}
textarea{width:100%;box-sizing:border-box;height:84px;background:#0b0804;color:#ffd391;border:1px solid #5a4120;border-radius:0;padding:10px;font:13px Consolas,monospace;resize:none}
textarea:focus{outline:2px solid #ffe08a;outline-offset:1px;border-color:#ffb642}
button{margin-top:12px;width:100%;padding:12px;border:1px solid #ffb642;border-radius:0;background:#ffb642;color:#1a1206;font:16px/1 "Share Tech Mono",Consolas,monospace;letter-spacing:.14em;cursor:pointer;box-shadow:2px 2px 0 #000}
button:hover{background:#ffc566}button:focus-visible{outline:2px solid #ffe08a;outline-offset:2px}
button:disabled{opacity:.6;cursor:default}
.err{color:#ff7a5c;min-height:1.4em;margin-top:10px}
p{margin:0 0 10px}
</style></head><body><div class="box">
<div class="brand">DIS<b>/</b>NUTS</div><div class="in">
<label for="t">Paste the invite your friend sent you (the link, or the server address and short invite)</label>
<textarea id="t" autofocus spellcheck="false" placeholder="https://edawg69.github.io/disnuts/join#..."></textarea>
<button id="go">Continue</button>
<div class="err" id="e"></div></div></div>
<script>
var t=document.getElementById("t"),go=document.getElementById("go"),e=document.getElementById("e");
function send(){var v=t.value.trim();if(!v)return;go.disabled=true;e.textContent="";
fetch("use",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({text:v})})
.then(function(r){return r.json().then(function(j){if(!r.ok)throw new Error(j.error||"That didn't work.");return j;});})
.then(function(j){var esc=function(v){return String(v||"").replace(/[&<>"']/g,function(c){return "&#"+c.charCodeAt(0)+";";});};
document.querySelector(".box").innerHTML='<div class="brand">DIS<b>/</b>NUTS</div><div class="in"><p>Welcome'+(j.name?', '+esc(j.name):'')+
'! Starting Disnuts\\u2026</p>'+(j.note?'<p>'+esc(j.note)+'</p>':'')+'</div>';setTimeout(function(){window.close();},j.note?4000:600);})
.catch(function(x){e.textContent=x.message;go.disabled=false;});}
go.onclick=send;t.addEventListener("paste",function(){setTimeout(send,50);});
t.addEventListener("keydown",function(k){if(k.key==="Enter"){k.preventDefault();send();}});
</script></body></html>"""


class PasteServer:
    """127.0.0.1-only page + one POST endpoint, under an unguessable path."""

    def __init__(self, path: Path | None = None, now=None):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        self.key = secrets.token_urlsafe(18)
        self.done = threading.Event()
        self.profile = None
        me = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code, body: bytes, ctype):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if self.path == f"/{me.key}/":
                    self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
                else:
                    self._send(404, b"Not found", "text/plain")

            def do_POST(self):
                port = self.server.server_address[1]
                origin = self.headers.get("Origin")
                if self.path != f"/{me.key}/use" or origin not in (None, f"http://127.0.0.1:{port}"):
                    self._send(404, b"Not found", "text/plain")
                    return
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if not 0 < n <= 20000:
                        raise ValueError
                    text = str(json.loads(self.rfile.read(n)).get("text", ""))
                    profile = profile_from_text(text, now() if now else None)
                except InviteError as e:
                    self._send(400, json.dumps({"error": friendly(e)}).encode(), "application/json")
                    return
                except (ValueError, AttributeError):
                    self._send(400, json.dumps({"error": GENERIC}).encode(), "application/json")
                    return
                save_profile(profile, path)
                me.profile = profile
                me.done.set()
                self._send(200, json.dumps({"ok": True, "name": profile["name"], "note": profile.get("note")}).encode(),
                           "application/json")

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}/{self.key}/"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def paste_window(browser: str, pdir: Path, poll: float = 0.3) -> dict | None:
    """Show the paste box in its own app window; returns the saved profile, or None if it was closed."""
    from .connect import browser_running, kill_profile_browser
    srv = PasteServer()
    try:
        pdir.mkdir(parents=True, exist_ok=True)
        proc = subprocess.Popen([browser, f"--app={srv.url}", f"--user-data-dir={pdir}", "--no-first-run",
                                 "--no-default-browser-check", "--window-size=560,420"])
        started = time.time()
        while not srv.done.is_set():
            if proc.poll() is not None and time.time() - started > 2 and not browser_running(pdir):
                return None
            time.sleep(poll)
        deadline = time.time() + 6          # the page closes itself; make sure before the next window
        while time.time() < deadline and (proc.poll() is None or browser_running(pdir)):
            time.sleep(poll)
        if proc.poll() is None or browser_running(pdir):
            kill_profile_browser(pdir)
        return srv.profile
    finally:
        srv.close()


def run(clipboard=None) -> dict | None:
    """First start of the generic app: an invite profile (saved), or None."""
    from .connect import find_browser, local_dir
    p = clipboard_profile(clipboard)
    if p:
        save_profile(p)
        return p
    browser = find_browser()
    if browser:
        return paste_window(browser, local_dir() / "browser")
    from .invitecode import first_run
    show_console()
    return first_run(ask=lambda prompt: input(prompt))


# ---- the console window (hidden on a double-click start) ------------------------------------------
def _process_tree() -> dict[int, tuple[int, str]]:
    """{pid: (parent pid, exe name)} for every process (Windows)."""
    import ctypes
    from ctypes import wintypes

    class PE(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = k32.CreateToolhelp32Snapshot(2, 0)
    out = {}
    if not snap or snap == wintypes.HANDLE(-1).value:
        return out
    try:
        e = PE(dwSize=ctypes.sizeof(PE))
        ok = k32.Process32FirstW(wintypes.HANDLE(snap), ctypes.byref(e))
        while ok:
            out[e.th32ProcessID] = (e.th32ParentProcessID, e.szExeFile.lower())
            ok = k32.Process32NextW(wintypes.HANDLE(snap), ctypes.byref(e))
    finally:
        k32.CloseHandle(wintypes.HANDLE(snap))
    return out


def owns_console() -> bool:
    """True when the console window exists only for this program (a double-click or a shortcut),
    False when it belongs to a terminal someone typed `disnuts` into (never hide theirs)."""
    import ctypes
    import os
    k32 = ctypes.windll.kernel32
    if not k32.GetConsoleWindow():
        return False
    arr = (ctypes.c_uint32 * 16)()
    n = k32.GetConsoleProcessList(arr, 16)
    if not 0 < n <= 16:
        return False
    attached = set(arr[:n])
    tree = _process_tree()
    me = os.getpid()
    mine = {me}
    name = tree.get(me, (0, ""))[1]
    p = tree.get(me, (0, ""))[0]
    while p in tree and tree[p][1] == name and p not in mine:   # Nuitka onefile: the unpacking parent
        mine.add(p)
        p = tree[p][0]
    return attached <= mine


_hidden = []


def hide_console() -> bool:
    import ctypes
    try:
        if not owns_console():
            return False
        hwnd = ctypes.windll.kernel32.GetConsoleWindow()
        ctypes.windll.user32.ShowWindow(hwnd, 0)     # SW_HIDE
        _hidden.append(hwnd)
        return True
    except Exception:
        return False


def show_console():
    import ctypes
    for hwnd in _hidden:
        try:
            ctypes.windll.user32.ShowWindow(hwnd, 5)  # SW_SHOW
        except Exception:
            pass
    _hidden.clear()


def console_hidden() -> bool:
    return bool(_hidden)


def message_box(text: str, title: str = "Disnuts"):
    import ctypes
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, 0x40 | 0x10000)   # info icon, foreground
    except Exception:
        print(text)
