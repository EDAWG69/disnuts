"""SQLite storage: users, invites, messages, clips.

Plain sqlite3 (stdlib). The server keeps one connection; host-side admin
commands (invite, users, kick) open their own. WAL mode lets both coexist.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    token_hash TEXT NOT NULL UNIQUE,
    created_at REAL NOT NULL,
    last_seen REAL
);
CREATE TABLE IF NOT EXISTS invites (
    code_hash TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    used_at REAL,
    used_by TEXT
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    channel TEXT NOT NULL,
    user TEXT NOT NULL,
    text TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'text',
    clip_id TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_channel ON messages(channel, id);
CREATE TABLE IF NOT EXISTS hangout_codes (
    code_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    id_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
CREATE TABLE IF NOT EXISTS wall_marks (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_settings (
    user_id INTEGER PRIMARY KEY,
    data TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS server_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_clip ON messages(clip_id);
CREATE TABLE IF NOT EXISTS invite_links (
    id INTEGER PRIMARY KEY,
    inviter_id INTEGER NOT NULL,
    inviter_name TEXT NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    claim_hash TEXT UNIQUE,
    ticket_hash TEXT UNIQUE,
    link_slot TEXT,
    home_slot TEXT,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    claimed_at REAL,
    used_at REAL,
    used_by INTEGER
);
CREATE INDEX IF NOT EXISTS invite_links_inviter ON invite_links(inviter_id);
CREATE TABLE IF NOT EXISTS notices (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    created_at REAL NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS notices_user ON notices(user_id, seen);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS channels (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL DEFAULT 'text',
    category_id INTEGER,
    topic TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS clips (
    id TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    size INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    uploader TEXT NOT NULL,
    channel TEXT NOT NULL,
    created_at REAL NOT NULL
);
-- v1.0 reactions + EBT-REWARDS (XP); see xp.py. New tables only, so old servers just gain them.
CREATE TABLE IF NOT EXISTS reactions (
    message_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    emoji TEXT NOT NULL,
    created_at REAL NOT NULL,
    PRIMARY KEY (message_id, user_id, emoji)
);
CREATE TABLE IF NOT EXISTS xp_users (
    user_id INTEGER PRIMARY KEY,
    total INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS xp_events (
    id INTEGER PRIMARY KEY,
    user_id INTEGER NOT NULL,
    day TEXT NOT NULL,
    bucket TEXT NOT NULL,
    amount INTEGER NOT NULL,
    message_id INTEGER,
    from_user INTEGER,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS xp_events_day ON xp_events(user_id, day, bucket);
CREATE INDEX IF NOT EXISTS xp_events_msg ON xp_events(message_id);
CREATE TABLE IF NOT EXISTS xp_paid (
    message_id INTEGER NOT NULL,
    from_user INTEGER NOT NULL,
    PRIMARY KEY (message_id, from_user)
);
"""

DEFAULT_CHANNEL = "general"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,23}$")
CHANNEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
MAX_TEXT = 4000
SESSION_DAYS = 30
PASSWORD_MIN = 8
PASSWORD_MAX = 256
THEMES = ("hotlunch",)   # one theme for now: Hot Lunch (the gross bathroom stall)
MAX_WALL_MARKS = 3000
# columns added after v0.2 (old databases get them on open)
USER_COLUMNS = {
    "pw_hash": "TEXT",              # scrypt$n$r$p$salt$hash, NULL = no password yet
    "must_change": "INTEGER NOT NULL DEFAULT 0",  # 1 after a host password reset
    "is_admin": "INTEGER NOT NULL DEFAULT 0",
    "theme": "TEXT",
    # v0.6 (invite slots, avatars)
    "invited_by": "INTEGER",        # user id of whoever invited them (NULL: the host, or before v0.6)
    "slot": "TEXT",                 # their own invite slot (network key), see slots.py
    "avatar": "TEXT",               # JSON {"kind": "initials"|"preset"|"photo", ...}
    # v1.0.2: the name everyone sees; '' = the login name. The login itself never changes.
    "display_name": "TEXT NOT NULL DEFAULT ''",
}
# columns added in v0.5 (old databases get them on open; old rows keep NULL)
SESSION_COLUMNS = {
    "created_at": "REAL",           # when this login started (shown in Settings > Account)
}
MESSAGE_COLUMNS = {
    "edited_at": "REAL",            # set when the author edits; no old versions are kept
    "reply_to": "INTEGER",          # id of the message this one answers (may be gone)
}
SERVER_SETTINGS = {                 # host choices; stored in server_settings
    "deleted_placeholder": False,
    "members_can_invite": True,     # members may invite friends themselves (using invite slots)
    "invite_approval": False,       # ...but the host approves each one first
    "max_invites": 3,               # per member: open + used invites (the host has no limit)
    "invite_hours": 48,             # how long an invite link works
    "members_can_create_channels": True,   # a friends server: anyone may add channels/categories
    "server_name": "",              # shown at the top of the channel list; "" = "<host>'s server" (Disnuts is the app)
    "server_icon": 0,               # version of data/server-icon.* (0 = none)
}
SETTING_RANGES = {"max_invites": (0, 100), "invite_hours": (1, 24 * 30), "server_icon": (0, 2 ** 31)}
SERVER_NAME_MAX = 40
CHANNEL_KINDS = ("text", "voice")
DEFAULT_VOICE = "squad"
TOPIC_MAX = 200
CATEGORY_MAX = 32
MAX_CHANNELS = 200
MAX_VOICE = 12          # most people in one voice channel (everyone sends their voice to everyone: mesh)
CHANNEL_COLUMNS = {
    "user_limit": "INTEGER NOT NULL DEFAULT 0",   # voice: most people allowed in (0 = up to MAX_VOICE)
}
MAX_CATEGORIES = 50
# what a brand-new (or pre-channels) server starts with
SEED_CHANNELS = [("general", "text", "Hang out. Drop a clip anywhere to share it."),
                 ("clips", "text", "Uploads stay on the Disnuts server. Full quality, no compression."),
                 ("plans", "text", "Schedule + loadouts"),
                 (DEFAULT_VOICE, "voice", "")]
MAX_SETTINGS_BYTES = 64 * 1024


class InviteError(ValueError):
    pass


class AuthError(ValueError):
    pass


class NotFound(LookupError):
    pass


# ---- passwords (stdlib scrypt) ---------------------------------------------------
SCRYPT_N, SCRYPT_R, SCRYPT_P = 2 ** 14, 8, 1


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P, dklen=32)
    return f"scrypt${SCRYPT_N}${SCRYPT_R}${SCRYPT_P}${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def verify_password(pw: str, stored: str | None) -> bool:
    try:
        kind, n, r, p, salt, h = (stored or "").split("$")
        if kind != "scrypt":
            return False
        got = hashlib.scrypt(pw.encode("utf-8"), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                             dklen=len(base64.b64decode(h)), maxmem=64 * 1024 * 1024)
        return hmac.compare_digest(got, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def check_password_rules(pw: str):
    if not isinstance(pw, str) or len(pw) < PASSWORD_MIN:
        raise AuthError(f"passwords need at least {PASSWORD_MIN} characters")
    if len(pw) > PASSWORD_MAX:
        raise AuthError(f"passwords can be at most {PASSWORD_MAX} characters")


def temp_password() -> str:
    """Easy to read out loud: 3 groups of 4 from the no-lookalikes alphabet."""
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(12)).lower()
    return f"{raw[0:4]}-{raw[4:8]}-{raw[8:12]}"


def sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def name_key(name: str) -> str:
    """How two names compare: NFKC (full-width / ligatures fold), no invisible format characters,
    one space between words, case-folded."""
    import unicodedata
    n = unicodedata.normalize("NFKC", name or "")
    n = "".join(ch for ch in n if unicodedata.category(ch) not in ("Cf", "Cc"))
    return " ".join(n.split()).casefold()


def normalize_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", code.upper())


def normalize_channel(channel: str | None) -> str:
    c = (channel or DEFAULT_CHANNEL).strip().lstrip("#").lower()
    if not CHANNEL_RE.match(c):
        raise ValueError("channel names are 1-32 chars: a-z, 0-9, - and _")
    return c


_dummy: list[str] = []


def _dummy_hash() -> str:
    """A throwaway hash so a wrong name costs the same time as a wrong password."""
    if not _dummy:
        _dummy.append(hash_password(secrets.token_hex(8)))
    return _dummy[0]


class DB:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=10)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(users)")}
        for col, decl in USER_COLUMNS.items():
            if col not in have:
                self.conn.execute(f"ALTER TABLE users ADD COLUMN {col} {decl}")
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(messages)")}
        for col, decl in MESSAGE_COLUMNS.items():
            if col not in have:
                self.conn.execute(f"ALTER TABLE messages ADD COLUMN {col} {decl}")
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(sessions)")}
        for col, decl in SESSION_COLUMNS.items():
            if col not in have:
                self.conn.execute(f"ALTER TABLE sessions ADD COLUMN {col} {decl}")
        have = {r[1] for r in self.conn.execute("PRAGMA table_info(channels)")}
        for col, decl in CHANNEL_COLUMNS.items():
            if col not in have:
                self.conn.execute(f"ALTER TABLE channels ADD COLUMN {col} {decl}")
        self._seed_channels()
        # The first user (the host who made the server) is the admin unless someone already is.
        if not self.conn.execute("SELECT 1 FROM users WHERE is_admin=1").fetchone():
            self.conn.execute("UPDATE users SET is_admin=1 WHERE id=(SELECT MIN(id) FROM users)")

    def _seed_channels(self):
        """Channels used to be implicit (any name with messages). Make them rows, once."""
        c = self.conn
        if c.execute("SELECT 1 FROM server_settings WHERE key='_channels_v1'").fetchone():
            return
        c.execute("BEGIN IMMEDIATE")
        try:
            now, pos = time.time(), {k: 0 for k in CHANNEL_KINDS}
            have = {r[0] for r in c.execute("SELECT name FROM channels")}
            seed = [(n, k, t) for n, k, t in SEED_CHANNELS]
            for (ch,) in c.execute("SELECT DISTINCT channel FROM messages ORDER BY channel").fetchall():
                if CHANNEL_RE.match(ch or "") and ch not in [x[0] for x in seed]:
                    seed.append((ch, "text", ""))
            for name, kind, topic in seed:
                if name not in have:
                    c.execute("INSERT INTO channels(name, kind, topic, position, created_at) VALUES (?,?,?,?,?)",
                              (name, kind, topic, pos[kind], now))
                    pos[kind] += 1
            c.execute("INSERT INTO server_settings(key, value) VALUES ('_channels_v1', '1')")
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise

    def close(self):
        self.conn.close()

    # ---- invites / auth -------------------------------------------------
    def create_invite(self, minutes: float = 30, groups: int = 3) -> tuple[str, float]:
        raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(4 * groups))
        code = "-".join(raw[i:i + 4] for i in range(0, len(raw), 4))
        now = time.time()
        expires = now + minutes * 60
        self.conn.execute(
            "INSERT INTO invites(code_hash, created_at, expires_at) VALUES (?,?,?)",
            (sha(normalize_code(code)), now, expires),
        )
        return code, expires

    def redeem_invite(self, code: str, name: str, password: str | None = None) -> str:
        """Swap a single-use invite code for a new user token. Raises InviteError.

        With a password (web sign-up) the account can log in with name + password from any device."""
        name = (name or "").strip()
        if not NAME_RE.match(name):
            raise InviteError("names are 1-24 chars: letters, digits, _ . -")
        if password is not None:
            try:
                check_password_rules(password)
            except AuthError as e:
                raise InviteError(str(e))
        pw_hash = hash_password(password) if password is not None else None
        now = time.time()
        token = secrets.token_urlsafe(32)
        c = self.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            if c.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone() or self.name_clash(name):
                raise InviteError(f"the name '{name}' is taken, pick another")
            cur = c.execute(
                "UPDATE invites SET used_at=?, used_by=? WHERE code_hash=? AND used_at IS NULL AND expires_at>?",
                (now, name, sha(normalize_code(code)), now),
            )
            if cur.rowcount != 1:
                raise InviteError("invite code is wrong, already used, or expired: ask the host for a new one")
            first = not c.execute("SELECT 1 FROM users").fetchone()
            c.execute(
                "INSERT INTO users(name, token_hash, created_at, last_seen, pw_hash, is_admin) VALUES (?,?,?,?,?,?)",
                (name, sha(token), now, None, pw_hash, 1 if first else 0),
            )
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return token

    def user_by_token(self, token: str | None):
        if not token:
            return None
        return self.conn.execute(
            "SELECT id, name, created_at, last_seen FROM users WHERE token_hash=?", (sha(token),)
        ).fetchone()

    def touch(self, user_id: int):
        """No-op on purpose: Disnuts doesn't track when people are around (privacy rule)."""

    def user_ids(self) -> set[int]:
        return {r[0] for r in self.conn.execute("SELECT id FROM users")}

    def list_users(self):
        return [dict(r) for r in self.conn.execute(
            "SELECT id, name, created_at, last_seen, pw_hash IS NOT NULL AS has_password, is_admin, invited_by, slot, "
            "display_name FROM users ORDER BY id")]

    def kick(self, name: str) -> bool:
        row = self.user_by_name(name)
        if not row:
            return False
        self.conn.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
        self.conn.execute("DELETE FROM hangout_codes WHERE user_id=?", (row["id"],))
        self.conn.execute("DELETE FROM user_settings WHERE user_id=?", (row["id"],))
        self.conn.execute("DELETE FROM notices WHERE user_id=?", (row["id"],))
        self.conn.execute("DELETE FROM reactions WHERE user_id=?", (row["id"],))
        self.conn.execute("DELETE FROM xp_users WHERE user_id=?", (row["id"],))
        return self.conn.execute("DELETE FROM users WHERE id=?", (row["id"],)).rowcount > 0

    # ---- accounts: passwords + browser sessions -----------------------------------
    USER_COLS = ("id, name, created_at, last_seen, pw_hash IS NOT NULL AS has_password, must_change, is_admin, theme, "
                 "avatar, invited_by, slot, display_name")

    def user(self, user_id: int):
        return self.conn.execute(f"SELECT {self.USER_COLS} FROM users WHERE id=?", (user_id,)).fetchone()

    def check_login(self, name: str, password: str):
        """The user row if name + password match, else None. Same work either way."""
        row = self.conn.execute("SELECT id, pw_hash FROM users WHERE name=?", ((name or "").strip(),)).fetchone()
        ok = verify_password(password or "", row["pw_hash"] if row and row["pw_hash"] else _dummy_hash())
        return self.user(row["id"]) if (ok and row and row["pw_hash"]) else None

    def set_password(self, user_id: int, password: str, must_change: bool = False):
        check_password_rules(password)
        self.conn.execute("UPDATE users SET pw_hash=?, must_change=? WHERE id=?",
                          (hash_password(password), 1 if must_change else 0, user_id))

    def reset_password(self, name: str) -> str | None:
        """Host tool: give the user a temporary password (they must change it) and log them out everywhere."""
        row = self.user_by_name(name)
        if not row:
            return None
        pw = temp_password()
        self.set_password(row["id"], pw, must_change=True)
        self.conn.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
        return pw

    def create_session(self, user_id: int, days: float = SESSION_DAYS) -> str:
        sid = secrets.token_urlsafe(32)
        now = time.time()
        self.conn.execute("DELETE FROM sessions WHERE expires_at<?", (now,))
        self.conn.execute("INSERT INTO sessions(id_hash, user_id, expires_at, created_at) VALUES (?,?,?,?)",
                          (sha(sid), user_id, now + days * 86400, now))
        return sid

    def user_by_session(self, sid: str | None):
        if not sid:
            return None
        row = self.conn.execute("SELECT user_id, expires_at FROM sessions WHERE id_hash=?", (sha(sid),)).fetchone()
        if not row or row["expires_at"] < time.time():
            return None
        if row["expires_at"] - time.time() < SESSION_DAYS * 86400 / 2:   # keep active people logged in
            self.conn.execute("UPDATE sessions SET expires_at=? WHERE id_hash=?",
                              (time.time() + SESSION_DAYS * 86400, sha(sid)))
        return self.user(row["user_id"])

    def end_session(self, sid: str | None):
        if sid:
            self.conn.execute("DELETE FROM sessions WHERE id_hash=?", (sha(sid),))

    def end_other_sessions(self, user_id: int, keep_sid: str | None):
        self.conn.execute("DELETE FROM sessions WHERE user_id=? AND id_hash<>?", (user_id, sha(keep_sid or "")))

    def sessions(self, user_id: int, current_sid: str | None = None) -> list[dict]:
        """This user's browser logins: a short public id (a prefix of the stored hash), start, expiry."""
        cur = sha(current_sid) if current_sid else ""
        rows = self.conn.execute(
            "SELECT id_hash, created_at, expires_at FROM sessions WHERE user_id=? AND expires_at>? "
            "ORDER BY COALESCE(created_at, 0) DESC", (user_id, time.time())).fetchall()
        return [{"id": r["id_hash"][:16], "created_at": r["created_at"], "expires_at": r["expires_at"],
                 "current": r["id_hash"] == cur} for r in rows]

    def end_session_by_ref(self, user_id: int, ref: str) -> bool:
        if not re.fullmatch(r"[0-9a-f]{16}", ref or ""):
            return False
        return self.conn.execute("DELETE FROM sessions WHERE user_id=? AND substr(id_hash,1,16)=?",
                                 (user_id, ref)).rowcount > 0

    def end_all_sessions(self, user_id: int):
        """Log out everywhere: every browser login, and the old command-line/link token stops working."""
        self.conn.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        self.conn.execute("DELETE FROM hangout_codes WHERE user_id=?", (user_id,))
        self.conn.execute("UPDATE users SET token_hash=? WHERE id=?", (sha(secrets.token_urlsafe(32)), user_id))

    # ---- per-user app settings (voice, keybinds, advanced): an opaque JSON object the web app owns ----
    def settings(self, user_id: int) -> tuple[dict | None, float | None]:
        r = self.conn.execute("SELECT data, updated_at FROM user_settings WHERE user_id=?", (user_id,)).fetchone()
        if not r:
            return None, None
        try:
            data = json.loads(r["data"])
        except ValueError:
            return None, None
        return (data if isinstance(data, dict) else None), r["updated_at"]

    def save_settings(self, user_id: int, data: dict) -> float:
        if not isinstance(data, dict):
            raise ValueError("settings must be a JSON object")
        raw = json.dumps(data, separators=(",", ":"))
        if len(raw.encode("utf-8")) > MAX_SETTINGS_BYTES:
            raise ValueError("settings are too big")
        now = time.time()
        self.conn.execute("INSERT INTO user_settings(user_id, data, updated_at) VALUES (?,?,?) "
                          "ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
                          (user_id, raw, now))
        return now

    def set_theme(self, user_id: int, theme: str):
        if theme not in THEMES:
            raise ValueError("unknown theme")
        self.conn.execute("UPDATE users SET theme=? WHERE id=?", (theme, user_id))

    def members(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT id, name, is_admin, avatar, display_name FROM users ORDER BY id")]

    # ---- display names (the login name stays fixed; see profiles.py) -----------------------------
    def name_clash(self, name: str, user_id: int | None = None) -> str | None:
        """The login of another member whose login or display name reads the same as `name`
        (case, width and invisible characters ignored), else None. Keeps anyone from posing as someone."""
        key = name_key(name)
        if not key:
            return None
        for r in self.conn.execute("SELECT id, name, display_name FROM users"):
            if r["id"] != user_id and key in (name_key(r["name"]), name_key(r["display_name"] or "")):
                return r["name"]
        return None

    def set_display_name(self, user_id: int, display: str):
        self.conn.execute("UPDATE users SET display_name=? WHERE id=?", (display, user_id))

    # ---- stall walls (Hot Lunch theme carvings, shared by everyone) --------------------
    def wall_marks(self) -> list[dict]:
        return [{"id": r["id"], "user_id": r["user_id"], **json.loads(r["data"])}
                for r in self.conn.execute("SELECT id, user_id, data FROM wall_marks ORDER BY id")]

    def add_wall_mark(self, user_id: int, mark: dict) -> dict:
        data = json.dumps(mark, separators=(",", ":"))
        cur = self.conn.execute("INSERT INTO wall_marks(user_id, data) VALUES (?,?)", (user_id, data))
        self.conn.execute("DELETE FROM wall_marks WHERE id <= ?", (cur.lastrowid - MAX_WALL_MARKS,))
        return {"id": cur.lastrowid, "user_id": user_id, **mark}

    def delete_wall_mark(self, mark_id: int, user_id: int, admin: bool = False) -> bool:
        if admin:
            return self.conn.execute("DELETE FROM wall_marks WHERE id=?", (mark_id,)).rowcount > 0
        return self.conn.execute("DELETE FROM wall_marks WHERE id=? AND user_id=?", (mark_id, user_id)).rowcount > 0

    def clear_wall(self):
        self.conn.execute("DELETE FROM wall_marks")

    # ---- hangout one-time login codes ----------------------------------
    def create_hangout_code(self, user_id: int, seconds: float) -> str:
        code = secrets.token_urlsafe(24)
        now = time.time()
        self.conn.execute("DELETE FROM hangout_codes WHERE expires_at<?", (now,))
        self.conn.execute("INSERT INTO hangout_codes(code_hash, user_id, expires_at) VALUES (?,?,?)",
                          (sha(code), user_id, now + seconds))
        return code

    def redeem_hangout_code(self, code: str):
        """One use only: returns the user row (id, name) or None."""
        if not code:
            return None
        row = self.conn.execute(
            "DELETE FROM hangout_codes WHERE code_hash=? AND expires_at>? RETURNING user_id", (sha(code), time.time())
        ).fetchone()
        if not row:
            return None
        return self.conn.execute("SELECT id, name FROM users WHERE id=?", (row[0],)).fetchone()

    def user_by_name(self, name: str):
        return self.conn.execute("SELECT id, name, slot, invited_by, is_admin FROM users WHERE name=?", (name,)).fetchone()

    # ---- in-app notices (e.g. "your invite was used") -----------------------------------------
    def add_notice(self, user_id: int, text: str) -> dict:
        now = time.time()
        cur = self.conn.execute("INSERT INTO notices(user_id, text, created_at) VALUES (?,?,?)", (user_id, text[:300], now))
        self.conn.execute("DELETE FROM notices WHERE user_id=? AND id <= ?", (user_id, cur.lastrowid - 50))
        return {"id": cur.lastrowid, "text": text[:300], "created_at": now}

    def notices(self, user_id: int) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT id, text, created_at FROM notices WHERE user_id=? AND seen=0 ORDER BY id", (user_id,))]

    def notices_seen(self, user_id: int, upto: int):
        self.conn.execute("UPDATE notices SET seen=1 WHERE user_id=? AND id<=?", (user_id, upto))

    # ---- avatars ---------------------------------------------------------------------------------
    def set_avatar(self, user_id: int, avatar: dict | None):
        self.conn.execute("UPDATE users SET avatar=? WHERE id=?",
                          (json.dumps(avatar, separators=(",", ":")) if avatar else None, user_id))

    # ---- messages --------------------------------------------------------
    @staticmethod
    def _clean_text(text: str) -> str:
        text = (text or "").strip()
        if not text:
            raise ValueError("empty message")
        if len(text) > MAX_TEXT:
            raise ValueError(f"message too long (max {MAX_TEXT} chars)")
        return text

    def add_message(self, channel: str, user: str, text: str, kind: str = "text", clip_id: str | None = None,
                    reply_to: int | None = None) -> dict:
        text = self._clean_text(text)
        now = time.time()
        if reply_to is not None:
            try:
                reply_to = int(reply_to)
            except (TypeError, ValueError):
                reply_to = None
        if reply_to is not None and not self.conn.execute(
                "SELECT 1 FROM messages WHERE id=? AND channel=?", (reply_to, channel)).fetchone():
            reply_to = None
        cur = self.conn.execute(
            "INSERT INTO messages(channel, user, text, kind, clip_id, created_at, reply_to) VALUES (?,?,?,?,?,?,?)",
            (channel, user, text, kind, clip_id, now, reply_to),
        )
        return {"id": cur.lastrowid, "channel": channel, "user": user, "text": text,
                "kind": kind, "clip_id": clip_id, "created_at": now, "edited_at": None, "reply_to": reply_to}

    def message(self, msg_id: int) -> dict | None:
        r = self.conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone()
        return dict(r) if r else None

    def edit_message(self, msg_id: int, text: str) -> dict:
        """Replace the text in place (the old text is not kept anywhere)."""
        text = self._clean_text(text)
        self.conn.execute("UPDATE messages SET text=?, edited_at=? WHERE id=? AND kind='text'", (text, time.time(), msg_id))
        return self.message(msg_id)

    def delete_messages(self, where: str, args: tuple) -> list[dict]:
        """Really delete (rows gone) the matching messages and any clips they carried.
        Returns [{id, channel, clip_id}] so the caller can remove clip files and tell everyone."""
        rows = [dict(r) for r in self.conn.execute(f"SELECT id, channel, clip_id FROM messages WHERE {where}", args)]
        if rows:
            self.conn.execute(f"DELETE FROM messages WHERE {where}", args)
            self.conn.executemany("DELETE FROM reactions WHERE message_id=?", [(r["id"],) for r in rows])
            for cid in [r["clip_id"] for r in rows if r["clip_id"]]:
                self.conn.execute("DELETE FROM clips WHERE id=?", (cid,))
        return rows

    def delete_clip(self, clip_id: str) -> list[dict]:
        """Delete a clip and every message that posted it."""
        gone = self.delete_messages("clip_id=?", (clip_id,))
        self.conn.execute("DELETE FROM clips WHERE id=?", (clip_id,))
        return gone

    def server_settings(self) -> dict:
        out = dict(SERVER_SETTINGS)
        for r in self.conn.execute("SELECT key, value FROM server_settings"):
            if r["key"] in out:
                try:
                    out[r["key"]] = json.loads(r["value"])
                except ValueError:
                    pass
        if out["server_name"] in ("", "Disnuts"):   # never named (Disnuts is the app): call it after the host
            host = self.conn.execute("SELECT name FROM users WHERE is_admin=1 ORDER BY id LIMIT 1").fetchone()
            out["server_name"] = f"{host[0]}'s server"[:SERVER_NAME_MAX] if host else "Private server"
        return out

    def set_server_setting(self, key: str, value):
        if key not in SERVER_SETTINGS or type(value) is not type(SERVER_SETTINGS[key]):
            raise ValueError("unknown setting")
        if key == "server_name":
            value = " ".join(value.split())
            if not 1 <= len(value) <= SERVER_NAME_MAX:
                raise ValueError(f"server names are 1-{SERVER_NAME_MAX} characters")
        lo, hi = SETTING_RANGES.get(key, (None, None))
        if lo is not None and not lo <= value <= hi:
            raise ValueError(f"{key} must be {lo} to {hi}")
        self.conn.execute("INSERT INTO server_settings(key, value) VALUES (?,?) "
                          "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    def messages(self, channel: str, limit: int = 50, after: int | None = None,
                 before: int | None = None) -> list[dict]:
        """Newest `limit` messages; after=ID: the ones after it (catch-up); before=ID: the page older
        than it (the app loads those on scroll instead of keeping a whole channel in memory)."""
        limit = max(1, min(int(limit), 500))
        if before is not None:
            rows = self.conn.execute(
                "SELECT * FROM messages WHERE channel=? AND id<? ORDER BY id DESC LIMIT ?", (channel, before, limit)
            ).fetchall()
            return [dict(r) for r in reversed(rows)]
        if after is not None:
            rows = self.conn.execute(
                "SELECT * FROM messages WHERE channel=? AND id>? ORDER BY id LIMIT ?", (channel, after, limit)
            ).fetchall()
            return [dict(r) for r in rows]
        rows = self.conn.execute(
            "SELECT * FROM messages WHERE channel=? ORDER BY id DESC LIMIT ?", (channel, limit)
        ).fetchall()
        return [dict(r) for r in reversed(rows)]

    # ---- channels + categories ----------------------------------------------------
    def channels(self) -> list[dict]:
        """Every channel as a row, in display order. 'channel' repeats the name (older clients)."""
        counts = {r["channel"]: (r["n"], r["last_at"]) for r in self.conn.execute(
            "SELECT channel, COUNT(*) AS n, MAX(created_at) AS last_at FROM messages GROUP BY channel")}
        out = []
        for r in self.conn.execute(
                "SELECT ch.* FROM channels ch LEFT JOIN categories cat ON cat.id = ch.category_id "
                "ORDER BY ch.category_id IS NOT NULL, cat.position, cat.id, ch.kind = 'voice', ch.position, ch.id"):
            d = dict(r)
            n, last = counts.get(d["name"], (0, None))
            d.update(channel=d["name"], messages=n, last_at=last)
            out.append(d)
        return out

    def channel(self, ref) -> dict | None:
        """By id (int) or name."""
        if isinstance(ref, int):
            r = self.conn.execute("SELECT * FROM channels WHERE id=?", (int(ref),)).fetchone()
        else:
            try:
                r = self.conn.execute("SELECT * FROM channels WHERE name=?", (normalize_channel(ref),)).fetchone()
            except ValueError:
                r = None
        return dict(r) if r else None

    def text_channel(self, name: str) -> dict | None:
        ch = self.channel(name)
        return ch if ch and ch["kind"] == "text" else None

    def categories(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM categories ORDER BY position, id")]

    def category(self, cat_id) -> dict | None:
        try:
            r = self.conn.execute("SELECT * FROM categories WHERE id=?", (int(cat_id),)).fetchone()
        except (TypeError, ValueError):
            return None
        return dict(r) if r else None

    def _check_category(self, cat_id):
        if cat_id in (None, "", 0):
            return None
        cat = self.category(cat_id)
        if not cat:
            raise NotFound("that category is gone")
        return cat["id"]

    @staticmethod
    def _clean_topic(topic) -> str:
        topic = " ".join(str(topic or "").split())
        if len(topic) > TOPIC_MAX:
            raise ValueError(f"topics can be at most {TOPIC_MAX} characters")
        return topic

    def _siblings(self, category_id, kind, skip=None) -> list[int]:
        return [r[0] for r in self.conn.execute(
            "SELECT id FROM channels WHERE category_id IS ? AND kind=? AND id IS NOT ? ORDER BY position, id",
            (category_id, kind, skip))]

    def _renumber(self, ids: list[int]):
        for i, cid in enumerate(ids):
            self.conn.execute("UPDATE channels SET position=? WHERE id=?", (i, cid))

    def create_channel(self, name: str, kind: str = "text", category_id=None, topic: str = "",
                       created_by: int | None = None) -> dict:
        name = normalize_channel(name)
        if kind not in CHANNEL_KINDS:
            raise ValueError("a channel is text or voice")
        topic = self._clean_topic(topic)
        cat = self._check_category(category_id)
        if self.conn.execute("SELECT COUNT(*) FROM channels").fetchone()[0] >= MAX_CHANNELS:
            raise ValueError(f"this server has the most channels it can ({MAX_CHANNELS})")
        if self.channel(name):
            raise ValueError(f"there's already a channel called {name}")
        pos = len(self._siblings(cat, kind))
        cur = self.conn.execute(
            "INSERT INTO channels(name, kind, category_id, topic, position, created_by, created_at) VALUES (?,?,?,?,?,?,?)",
            (name, kind, cat, topic, pos, created_by, time.time()))
        return self.channel(cur.lastrowid)

    def update_channel(self, chan_id: int, name=None, topic=None, category_id=..., position=None,
                       user_limit=None) -> tuple[dict, str | None]:
        """Rename / new topic / move to a category / reorder / voice user limit.
        Returns (channel, old name if renamed)."""
        ch = self.channel(int(chan_id))
        if not ch:
            raise NotFound("that channel is gone")
        old = None
        c = self.conn
        c.execute("BEGIN IMMEDIATE")
        try:
            if name is not None:
                new = normalize_channel(name)
                if new != ch["name"]:
                    if self.channel(new):
                        raise ValueError(f"there's already a channel called {new}")
                    c.execute("UPDATE channels SET name=? WHERE id=?", (new, ch["id"]))
                    c.execute("UPDATE messages SET channel=? WHERE channel=?", (new, ch["name"]))
                    c.execute("UPDATE clips SET channel=? WHERE channel=?", (new, ch["name"]))
                    old = ch["name"]
            if user_limit is not None:
                c.execute("UPDATE channels SET user_limit=? WHERE id=?", (self._clean_limit(user_limit, ch), ch["id"]))
            if topic is not None:
                c.execute("UPDATE channels SET topic=? WHERE id=?", (self._clean_topic(topic), ch["id"]))
            cat = ch["category_id"]
            if category_id is not ...:
                cat = self._check_category(category_id)
            if cat != ch["category_id"] or position is not None:
                sib = self._siblings(cat, ch["kind"], skip=ch["id"])
                if position is None:
                    position = len(sib)
                try:
                    position = max(0, min(int(position), len(sib)))
                except (TypeError, ValueError):
                    raise ValueError("bad position")
                sib.insert(position, ch["id"])
                c.execute("UPDATE channels SET category_id=? WHERE id=?", (cat, ch["id"]))
                self._renumber(sib)
                if cat != ch["category_id"]:
                    self._renumber(self._siblings(ch["category_id"], ch["kind"]))
            c.execute("COMMIT")
        except BaseException:
            c.execute("ROLLBACK")
            raise
        return self.channel(ch["id"]), old

    @staticmethod
    def _clean_limit(value, ch: dict) -> int:
        """0 (no limit of its own: up to MAX_VOICE) or 1..MAX_VOICE, voice channels only."""
        if ch["kind"] != "voice":
            raise ValueError("only voice channels have a user limit")
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("bad user limit")
        n = value
        if not 0 <= n <= MAX_VOICE:
            raise ValueError(f"a voice channel holds 1 to {MAX_VOICE} people")
        return n

    @staticmethod
    def voice_limit(ch: dict | None) -> int:
        """How many people this voice channel lets in."""
        n = (ch or {}).get("user_limit") or 0
        return n if 0 < n < MAX_VOICE else MAX_VOICE

    def delete_channel(self, chan_id: int) -> tuple[dict, list[dict]]:
        """Delete a channel and every message (and clip) in it. Returns (channel, deleted message rows)."""
        ch = self.channel(int(chan_id))
        if not ch:
            raise NotFound("that channel is gone")
        if ch["name"] == DEFAULT_CHANNEL:
            raise ValueError(f"#{DEFAULT_CHANNEL} can't be deleted (it's where everyone lands)")
        rows = self.delete_messages("channel=?", (ch["name"],))
        for (cid,) in self.conn.execute("SELECT id FROM clips WHERE channel=?", (ch["name"],)).fetchall():
            rows.append({"id": None, "channel": ch["name"], "clip_id": cid})
        self.conn.execute("DELETE FROM clips WHERE channel=?", (ch["name"],))
        self.conn.execute("DELETE FROM channels WHERE id=?", (ch["id"],))
        self._renumber(self._siblings(ch["category_id"], ch["kind"]))
        return ch, rows

    @staticmethod
    def _clean_category(name) -> str:
        name = " ".join(str(name or "").split())
        if not name:
            raise ValueError("give the category a name")
        if len(name) > CATEGORY_MAX:
            raise ValueError(f"category names can be at most {CATEGORY_MAX} characters")
        return name

    def create_category(self, name: str, created_by: int | None = None) -> dict:
        name = self._clean_category(name)
        n = self.conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]
        if n >= MAX_CATEGORIES:
            raise ValueError(f"this server has the most categories it can ({MAX_CATEGORIES})")
        cur = self.conn.execute("INSERT INTO categories(name, position, created_by, created_at) VALUES (?,?,?,?)",
                                (name, n, created_by, time.time()))
        return self.category(cur.lastrowid)

    def update_category(self, cat_id, name=None, position=None) -> dict:
        cat = self.category(cat_id)
        if not cat:
            raise NotFound("that category is gone")
        if name is not None:
            self.conn.execute("UPDATE categories SET name=? WHERE id=?", (self._clean_category(name), cat["id"]))
        if position is not None:
            ids = [c["id"] for c in self.categories() if c["id"] != cat["id"]]
            try:
                ids.insert(max(0, min(int(position), len(ids))), cat["id"])
            except (TypeError, ValueError):
                raise ValueError("bad position")
            for i, cid in enumerate(ids):
                self.conn.execute("UPDATE categories SET position=? WHERE id=?", (i, cid))
        return self.category(cat["id"])

    def delete_category(self, cat_id) -> dict:
        """The category goes; its channels stay, uncategorised (after the ones already there)."""
        cat = self.category(cat_id)
        if not cat:
            raise NotFound("that category is gone")
        for kind in CHANNEL_KINDS:
            moved = self._siblings(cat["id"], kind)
            self.conn.execute("UPDATE channels SET category_id=NULL WHERE category_id=? AND kind=?", (cat["id"], kind))
            self._renumber([i for i in self._siblings(None, kind) if i not in moved] + moved)
        self.conn.execute("DELETE FROM categories WHERE id=?", (cat["id"],))
        self.update_category_positions()
        return cat

    def update_category_positions(self):
        for i, c in enumerate(self.categories()):
            self.conn.execute("UPDATE categories SET position=? WHERE id=?", (i, c["id"]))

    def voice_channels(self) -> list[str]:
        return [c["name"] for c in self.channels() if c["kind"] == "voice"]

    # ---- clips -----------------------------------------------------------
    def clips_total_bytes(self) -> int:
        return int(self.conn.execute("SELECT COALESCE(SUM(size), 0) FROM clips").fetchone()[0])

    def add_clip(self, clip_id, filename, size, sha256, uploader, channel) -> dict:
        now = time.time()
        self.conn.execute(
            "INSERT INTO clips(id, filename, size, sha256, uploader, channel, created_at) VALUES (?,?,?,?,?,?,?)",
            (clip_id, filename, size, sha256, uploader, channel, now),
        )
        return self.clip(clip_id)

    def clip(self, clip_id: str):
        r = self.conn.execute("SELECT * FROM clips WHERE id=?", (clip_id,)).fetchone()
        return dict(r) if r else None

    def clips(self, limit: int = 50) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT * FROM clips ORDER BY created_at DESC LIMIT ?", (max(1, min(int(limit), 1000)),)
        )]
