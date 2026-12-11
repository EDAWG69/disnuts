"""End-to-end smoke test on localhost.

    python tests/smoke.py dist\\disnuts.exe        # test the built exe
    python tests/smoke.py                           # test the source (run_disnuts.py)

Starts a server in a temp folder, makes invites, joins two users, chats, sends a
~50 MB file, downloads it, checks the hash, kicks a user, then stops everything.
"""
from __future__ import annotations

import hashlib
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import ssl
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CMD = [str(Path(sys.argv[1]).resolve())] if len(sys.argv) > 1 else [sys.executable, str(ROOT / "run_disnuts.py")]
ENV = {**os.environ, "PYTHONIOENCODING": "utf-8"}


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def run(home, *args, check=True):
    r = subprocess.run(CMD + ["--home", str(home), *args], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=ENV, timeout=300)
    if check and r.returncode != 0:
        raise AssertionError(f"{args} failed ({r.returncode}):\n{r.stdout}\n{r.stderr}")
    return r


def step(msg):
    print(f"[smoke] {msg}", flush=True)


def main():
    tmp = Path(tempfile.mkdtemp(prefix="disnuts-smoke-"))
    host, alice, bob, downloads = (tmp / n for n in ("host", "alice", "bob", "downloads"))
    downloads.mkdir()
    port = free_port()
    url = f"https://127.0.0.1:{port}"   # built-in HTTPS; join trusts the server CA on first use
    procs = []
    try:
        step(f"starting server on port {port} (home {host})")
        srv = subprocess.Popen(CMD + ["--home", str(host), "serve", "--port", str(port)],
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=ENV)
        procs.append(srv)
        for _ in range(100):
            try:
                urllib.request.urlopen(url + "/api/health", timeout=1, context=ssl._create_unverified_context())
                break
            except OSError:
                if srv.poll() is not None:
                    raise AssertionError("server exited: " + srv.stdout.read().decode(errors="replace"))
                time.sleep(0.2)
        else:
            raise AssertionError("server never became healthy")
        assert (host / "server.toml").exists() and (host / "data" / "disnuts.db").exists()

        step("invite + join two users")
        codes = []
        for _ in range(2):
            out = run(host, "invite").stdout
            codes.append(re.search(r"Invite code: (\S+)", out).group(1))
            assert "disnuts join" in out
        run(alice, "join", url, codes[0], "--name", "alice")
        run(bob, "join", url, codes[1], "--name", "bob")
        reuse = run(bob, "join", url, codes[0], "--name", "other", check=False)
        assert reuse.returncode != 0 and "already used" in (reuse.stdout + reuse.stderr), "invite reused!"
        users = run(host, "users").stdout
        assert "alice" in users and "bob" in users

        step("live chat: bob in `chat`, alice uses `say`")
        chat = subprocess.Popen(CMD + ["--home", str(bob), "chat"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=ENV,
                                text=True, encoding="utf-8", errors="replace")
        procs.append(chat)
        seen: list[str] = []
        threading.Thread(target=lambda: [seen.append(l) for l in chat.stdout], daemon=True).start()
        time.sleep(1.5)  # let it connect
        run(alice, "say", "general", "hello from alice")
        deadline = time.time() + 10
        while time.time() < deadline and not any("alice: hello from alice" in l for l in seen):
            time.sleep(0.1)
        assert any("alice: hello from alice" in l for l in seen), f"bob never saw it: {seen}"
        chat.stdin.write("hi back from bob\n")
        chat.stdin.flush()
        deadline = time.time() + 10
        while time.time() < deadline and not any("bob: hi back from bob" in l for l in seen):
            time.sleep(0.1)
        assert any("bob: hi back from bob" in l for l in seen), f"echo missing: {seen}"
        chat.stdin.write("/quit\n")
        chat.stdin.flush()
        chat.wait(10)
        assert "general" in run(alice, "channels").stdout

        step("send ~50 MB file and download it")
        blob = tmp / "pubg clip.mp4"
        with open(blob, "wb") as f:
            for _ in range(50):
                f.write(os.urandom(1024 * 1024))
            f.write(b"tail")
        want = hashlib.sha256(blob.read_bytes()).hexdigest()
        t0 = time.time()
        out = run(alice, "send", str(blob), "clips").stdout
        clip_id = re.search(r"Clip id (\w+)", out).group(1)
        step(f"  uploaded in {time.time() - t0:.1f}s, id {clip_id}")
        assert clip_id in run(bob, "clips").stdout
        t0 = time.time()
        out = run(bob, "get", clip_id, "-o", str(downloads)).stdout
        got = downloads / "pubg clip.mp4"
        step(f"  downloaded in {time.time() - t0:.1f}s")
        have = hashlib.sha256(got.read_bytes()).hexdigest()
        assert have == want, "hash mismatch"
        step(f"  sha256 match: {have}")

        step("set-server keeps the login working")
        run(alice, "set-server", f"localhost:{port}")
        run(alice, "say", "general", "still here after a move")

        step("kick bob")
        run(host, "kick", "bob")
        r = run(bob, "say", "general", "am I still here?", check=False)
        assert r.returncode != 0, "kicked user could still post"

        step("ALL OK")
    finally:
        for p in procs:
            if p.poll() is None:
                if os.name == "nt":  # /T also stops the PyInstaller child process
                    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
                else:
                    p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
        step(f"stopped {len(procs)} process(es); temp folder {tmp}")


if __name__ == "__main__":
    main()
