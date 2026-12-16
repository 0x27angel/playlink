#!/usr/bin/env python3
"""Playlink — self-hosted web app for sharing one PS5.

One active claim, one guest, 1080p60 Remote Play. The app is the control plane:
it wakes the console, ensures the PS5Upload helper, opens a Play Room, admits the
guest, and closes the room plus puts the console to standby when the guest leaves.

The guest page is the PS5Upload static join page at /join/. The public hub only
accepts its official page origin, so this app also serves a same-origin /ws
WebSocket tunnel that injects the official Origin upstream. The tunnel is raw
frame relay; no engine API is exposed.

Python stdlib only. OIDC is Pocket ID authorization code + PKCE; sessions and
claims are SQLite. Designed to run on Linux host networking next to the engine.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

# ── config ──────────────────────────────────────────────────────────────────
PORT = int(os.environ.get("PORT", "8099"))
_HERE = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("DB_PATH", "/data/app.db"))
STATIC_DIR = Path(os.environ.get("STATIC_DIR", "/app/static"))
if not STATIC_DIR.is_dir():
    STATIC_DIR = _HERE / "static"
# Optional local override. When the file is absent the join page is fetched
# from the engine (GET /join) and cached in memory.
JOIN_PAGE = Path(os.environ.get("JOIN_PAGE", "/app/join.html"))
PUBLIC_BASE = os.environ.get("PUBLIC_BASE", "http://127.0.0.1:8099").rstrip("/")
# Every hostname this app answers on. A POST is accepted when its Origin is one
# of these; the canonical host alone was not enough once aliases stayed live.
PUBLIC_ORIGINS = {
    o.strip().rstrip("/")
    for o in os.environ.get("PUBLIC_ORIGINS", "").split(",")
    if o.strip()
} or {PUBLIC_BASE}
# Browsers open the app's own /ws relay on this origin. Build the CSP
# connect-src list from the origins the app answers on, never a fixed host.
WS_ORIGINS = " ".join(
    f"{'wss' if urlsplit(o).scheme == 'https' else 'ws'}://{urlsplit(o).netloc}"
    for o in sorted(PUBLIC_ORIGINS)
    if urlsplit(o).netloc
)
# The invite's Tailscale route must stay on this app's origin. The app relays
# the engine's signal socket so the browser never opens a plain ws:// from the
# HTTPS join page, and so the engine sees a loopback Host/Origin.
TAILSCALE_JOIN = os.environ.get(
    "PLAYLINK_TAILSCALE_JOIN", PUBLIC_BASE + "/ts/join"
).rstrip("/")
# Optional TURN relay. The phone browser does not expose Tailscale to WebRTC,
# so the join page needs a relay it can reach over Tailscale TCP.
TURN_URL = os.environ.get("PLAYLINK_TURN_URL", "").strip()
TURN_USER = os.environ.get("PLAYLINK_TURN_USER", "").strip()
TURN_PASS = os.environ.get("PLAYLINK_TURN_PASS", "")
# One shape for every consumer: the join page's ICE wrapper, /api/state, and
# the injected notice on the engine-served pages.
TURN_CONFIG = (
    {"urls": TURN_URL, "username": TURN_USER, "credential": TURN_PASS}
    if TURN_URL else None
)
# OIDC identity -> PS5 local profile. Keys are matched against the user's
# display name, email local part and OIDC subject tokens. Unknown users fall
# back to PLAYLINK_GUEST_PROFILE (Guest for now).
# Empty by default: a deployment sets PLAYLINK_PROFILE_MAP (JSON object,
# lowercase OIDC name token -> PS5 profile name). Unmapped users fall back to
# PLAYLINK_GUEST_PROFILE.
DEFAULT_PROFILE_MAP: dict[str, str] = {}
try:
    _raw_profile_map = json.loads(os.environ.get("PLAYLINK_PROFILE_MAP", "{}"))
except (TypeError, ValueError):
    _raw_profile_map = {}
PROFILE_MAP = {
    str(k).strip().lower(): str(v).strip()
    for k, v in (_raw_profile_map if isinstance(_raw_profile_map, dict) else {}).items()
} or DEFAULT_PROFILE_MAP
GUEST_PROFILE_NAME = os.environ.get("PLAYLINK_GUEST_PROFILE", "Guest").strip() or "Guest"
HUB_PUBLIC = os.environ.get("HUB_PUBLIC_HOST", "").strip()
if "://" in HUB_PUBLIC:
    HUB_PUBLIC = urlsplit(HUB_PUBLIC).netloc
if not HUB_PUBLIC:
    HUB_PUBLIC = urlsplit(PUBLIC_BASE).netloc

ENGINE_URL = os.environ.get("ENGINE_URL", "http://127.0.0.1:19113").rstrip("/")
PS5_HOST = os.environ.get("PS5_HOST", "").strip()
if not PS5_HOST:
    raise SystemExit("PS5_HOST is required (the console's LAN address)")

OIDC_ISSUER = os.environ.get("OIDC_ISSUER", "").rstrip("/")
OIDC_CLIENT_ID = os.environ.get("OIDC_CLIENT_ID", "")
OIDC_CLIENT_SECRET = os.environ.get("OIDC_CLIENT_SECRET", "")
OIDC_REDIRECT_URI = os.environ.get("OIDC_REDIRECT_URI", PUBLIC_BASE + "/auth/callback")
REQUIRED_GROUP = os.environ.get("REQUIRED_GROUP", "playlink")
REQUIRED_GROUPS = [g.strip() for g in REQUIRED_GROUP.split(",") if g.strip()]
COOKIE_SECRET = os.environ.get("COOKIE_SECRET", "")
COOKIE_SECURE = os.environ.get("COOKIE_SECURE", "1") != "0"
COOKIE_NAME = "pl_session"
SESSION_DAYS = 30

# Solo claims expire after CLAIM_SECONDS (3 h). Party ("Play together") claims
# have no time cap: they live until released. claims.expires_at == 0 means
# "no expiry" and is only ever written for a party claim.
CLAIM_SECONDS = int(os.environ.get("CLAIM_SECONDS", str(3 * 3600)))
NO_SHOW_SECONDS = int(os.environ.get("NO_SHOW_SECONDS", "600"))
GRACE_SECONDS = int(os.environ.get("GRACE_SECONDS", "300"))
# How long the helper's pad-binding companion may take to come up after the room
# opens. Guests are not admitted and the invite is not published until it runs.
SEAT_READY_SECONDS = int(os.environ.get("SEAT_READY_SECONDS", "90"))
# A live claim whose stream has been gone this long is over, whatever the DB says.
STREAM_DOWN_SECONDS = int(os.environ.get("STREAM_DOWN_SECONDS", "90"))
# Party claims keep the room usable between friends: no grace close and no
# no-show close, and the stream is restarted when a knock arrives after the
# engine let the session go idle. The budget stops a dead console from being
# hammered in a loop.
PARTY_RESTART_MAX = int(os.environ.get("PARTY_RESTART_MAX", "3"))
PARTY_RESTART_GAP = int(os.environ.get("PARTY_RESTART_GAP", "60"))
# Players the room may take, host included. The engine clamps this to 3 guests
# (4 players); a value of 2 — the old default — allowed exactly one friend.
MAX_PLAYERS = int(os.environ.get("MAX_PLAYERS", "3"))
# Party rooms may offer the stream's controller to the first friend ("a friend
# on the stream's controller": /api/join/settings stream_seat) instead of a
# Quick Play pad of their own. Off by default -- the host holds Player 1 on the
# console. Games that count console users need it: ProsperoEden sees the stream
# user's pad as PS5 controller 2 and drops a Quick Play pad past the game's
# cap. It also needs the picture off on this device (see _party_picture_off).
PARTY_STREAM_SEAT = os.environ.get("PLAYLINK_PARTY_STREAM_SEAT", "0") == "1"
# How long a friend's seat request is remembered between tapping P1/P2/P3 on the
# friends' join page and typing the same name into the form.
SEAT_REQUEST_SECONDS = int(os.environ.get("SEAT_REQUEST_SECONDS", "900"))
# Set PLAYLINK_STANDBY=0 to end sessions without a power command. Diagnostic
# switch: the console has twice gone fully off minutes after a clean standby.
STANDBY_ENABLED = os.environ.get("PLAYLINK_STANDBY", "1") != "0"
# Let the console finish its own teardown before asking it to sleep.
STANDBY_SETTLE_SECONDS = int(os.environ.get("STANDBY_SETTLE_SECONDS", "15"))
# wake-login waits for the console to boot before it signs in, and a console
# coming out of deep rest can take longer than a minute to answer. On a
# timeout the console is usually waking already: wait for DDP to answer, then
# ask for the sign-in again instead of failing a claim the console obeyed.
WAKE_TIMEOUT = int(os.environ.get("PLAYLINK_WAKE_TIMEOUT", "60"))
WAKE_SLOW_WAIT = int(os.environ.get("PLAYLINK_WAKE_SLOW_WAIT", "120"))

OWNER_SUBS = {x.strip() for x in os.environ.get("OWNER_SUBS", "").split(",") if x.strip()}
OWNER_EMAILS = {x.strip().lower() for x in os.environ.get("OWNER_EMAILS", "").split(",") if x.strip()}

NOTIFYD_URL = os.environ.get("NOTIFYD_URL", "").rstrip("/")
NOTIFYD_TOKEN = os.environ.get("NOTIFYD_TOKEN", "")

DEV_USER = os.environ.get("DEV_USER", "").strip()
ACCESS_LOG = os.environ.get("ACCESS_LOG") == "1"

# "On the home network": a visitor that can reach the console without a relay —
# arrives from the LAN or tailnet, or shares this deployment's public egress
# address (same home connection through the tunnel). The Tailscale-off gate
# only speaks to remote players, so those visitors never see it.
# PLAYLINK_HOME_IP pins the home egress address(es) (comma list) and disables
# the automatic Cloudflare-trace lookup.
HOME_IP_OVERRIDE = {
    ip.strip() for ip in os.environ.get("PLAYLINK_HOME_IP", "").split(",") if ip.strip()
}
HOME_EGRESS_TTL = 600
_home_egress = {"ip": "", "at": 0.0}
_home_egress_lock = threading.Lock()
_LOCAL_NETWORKS = [
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("100.64.0.0/10"),   # Tailscale tailnet
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),        # ULA (Tailscale IPv6)
    ipaddress.ip_network("fe80::/10"),
]

# In-memory, per-process state. The DB is authoritative for claims.
_engine_cache: dict = {}
_engine_cache_at = 0.0
_engine_lock = threading.Lock()
_admitted: dict[str, set] = {}
_stream_down: dict[str, int] = {}
_seat_hold: set[str] = set()
# solo claims: the pad link that makes a phone the stream's controller (P1)
_solo_links: dict[str, str] = {}
_party_restarts: dict[str, int] = {}
_party_restart_at: dict[str, float] = {}
# friend name (lowercased) -> {"seat": n, "at": ts, "done": bool}
_seat_requests: dict[str, dict] = {}
_close_started: set[str] = set()
_close_lock = threading.Lock()
_start_events: dict[str, threading.Event] = {}
_start_lock = threading.Lock()
_log_lock = threading.Lock()


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}"
    with _log_lock:
        print(line, flush=True)


def now() -> int:
    return int(time.time())


def _ip_is_local(ip: str) -> bool:
    """LAN or tailnet (Tailscale 100.64/10, ULA) address."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in net for net in _LOCAL_NETWORKS if addr.version == net.version)


def _refresh_home_egress() -> str:
    """Look up this deployment's public egress address (Cloudflare trace)."""
    ip = ""
    try:
        with urllib.request.urlopen(
            "https://www.cloudflare.com/cdn-cgi/trace", timeout=5
        ) as resp:
            for line in resp.read(4096).decode("ascii", "replace").splitlines():
                if line.startswith("ip="):
                    ip = line[3:].strip()
                    break
    except Exception as exc:  # noqa: BLE001
        log(f"home egress ip lookup failed: {type(exc).__name__}")
    with _home_egress_lock:
        changed = bool(ip) and ip != _home_egress["ip"]
        if ip:
            _home_egress["ip"] = ip
            _home_egress["at"] = time.time()
        if changed:
            log(f"home egress ip: {ip}")
        return _home_egress["ip"]


def _home_egress_loop() -> None:
    while True:
        _refresh_home_egress()
        time.sleep(HOME_EGRESS_TTL)


def _home_egress_ip() -> str:
    with _home_egress_lock:
        return _home_egress["ip"]


# ── storage ─────────────────────────────────────────────────────────────────
def db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  sub          TEXT PRIMARY KEY,
  email        TEXT,
  display_name TEXT,
  profile      TEXT,
  created_at   INTEGER NOT NULL,
  last_seen    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
  id         TEXT PRIMARY KEY,
  sub        TEXT NOT NULL,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
  id                 TEXT PRIMARY KEY,
  sub                TEXT NOT NULL,
  holder             TEXT,
  state              TEXT NOT NULL,
  active             INTEGER NOT NULL DEFAULT 1,
  created_at         INTEGER NOT NULL,
  started_at         INTEGER,
  expires_at         INTEGER NOT NULL,
  invite_url         TEXT,
  room_id            TEXT,
  invite_at          INTEGER,
  first_connected_at INTEGER,
  last_connected_at  INTEGER,
  disconnect_at      INTEGER,
  close_requested    INTEGER NOT NULL DEFAULT 0,
  close_reason       TEXT,
  closing_at         INTEGER,
  error              TEXT,
  ended_at           INTEGER,
  cleanup_ok         INTEGER,
  guest_count        INTEGER NOT NULL DEFAULT 0,
  party              INTEGER NOT NULL DEFAULT 1,
  mode               TEXT NOT NULL DEFAULT 'party'
);
CREATE UNIQUE INDEX IF NOT EXISTS claims_one_active
  ON claims(active) WHERE active = 1;
CREATE TABLE IF NOT EXISTS events (
  id       INTEGER PRIMARY KEY AUTOINCREMENT,
  claim_id TEXT,
  ts       INTEGER NOT NULL,
  kind     TEXT NOT NULL,
  detail   TEXT
);
CREATE TABLE IF NOT EXISTS app_state (
  key        TEXT PRIMARY KEY,
  value      TEXT,
  updated_at INTEGER NOT NULL
);
"""


def init_db() -> None:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as conn:
        conn.executescript(SCHEMA)
        cols = {row[1] for row in conn.execute("PRAGMA table_info(claims)")}
        if "party" not in cols:
            conn.execute("ALTER TABLE claims ADD COLUMN party INTEGER NOT NULL DEFAULT 1")
            log("db migrated: claims.party added")
        if "pad_url" not in cols:
            conn.execute("ALTER TABLE claims ADD COLUMN pad_url TEXT")
            log("db migrated: claims.pad_url added")
        if "mode" not in cols:
            conn.execute("ALTER TABLE claims ADD COLUMN mode TEXT NOT NULL DEFAULT 'party'")
            log("db migrated: claims.mode added")
        ucols = {row[1] for row in conn.execute("PRAGMA table_info(users)")}
        if "profile" not in ucols:
            conn.execute("ALTER TABLE users ADD COLUMN profile TEXT")
            log("db migrated: users.profile added")
    log(f"db ready at {DB_PATH}")


def upsert_user(sub: str, email: str, name: str) -> None:
    ts = now()
    with db() as conn:
        conn.execute(
            """INSERT INTO users (sub, email, display_name, created_at, last_seen)
               VALUES (?,?,?,?,?)
               ON CONFLICT(sub) DO UPDATE SET
                 last_seen=excluded.last_seen,
                 email=COALESCE(excluded.email, users.email),
                 display_name=COALESCE(excluded.display_name, users.display_name)""",
            (sub, email or "", name or "", ts, ts),
        )


def user_row(sub: str) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE sub=?", (sub,)).fetchone()
    return dict(row) if row else None


def create_session(sub: str) -> str:
    sid = secrets.token_urlsafe(32)
    ts = now()
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (ts,))
        conn.execute(
            "INSERT INTO sessions (id, sub, created_at, expires_at) VALUES (?,?,?,?)",
            (sid, sub, ts, ts + SESSION_DAYS * 86400),
        )
    return sid


def session_sub(sid: str) -> str | None:
    if not sid:
        return None
    with db() as conn:
        row = conn.execute(
            "SELECT sub, expires_at FROM sessions WHERE id=?", (sid,)
        ).fetchone()
    if not row or row["expires_at"] < now():
        return None
    return row["sub"]


def get_state(key: str, default: str = "") -> str:
    with db() as conn:
        row = conn.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
    return row["value"] if row and row["value"] is not None else default


def set_state(key: str, value: str) -> None:
    with db() as conn:
        conn.execute(
            """INSERT INTO app_state (key, value, updated_at) VALUES (?,?,?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,
                 updated_at=excluded.updated_at""",
            (key, value, now()),
        )


def owner_busy() -> bool:
    return get_state("owner_busy", "0") == "1"


def add_event(claim_id: str, kind: str, detail: str = "") -> None:
    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO events (claim_id, ts, kind, detail) VALUES (?,?,?,?)",
                (claim_id, now(), kind, detail[:2000]),
            )
    except Exception as exc:  # noqa: BLE001
        log(f"event write failed: {type(exc).__name__}")


def active_claim() -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM claims WHERE active=1").fetchone()
    return dict(row) if row else None


def get_claim(cid: str) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM claims WHERE id=?", (cid,)).fetchone()
    return dict(row) if row else None


def create_claim(sub: str, holder: str, party: bool = True, mode: str | None = None) -> dict | None:
    cid = secrets.token_urlsafe(18)
    ts = now()
    mode = (mode or ("party" if party else "solo")).strip().lower()
    if mode not in ("solo", "party"):
        mode = "party"
    party = mode == "party"
    # Only solo is capped; a party room stays open until it is released.
    expires_at = ts + CLAIM_SECONDS if mode == "solo" else 0
    try:
        with db() as conn:
            conn.execute(
                """INSERT INTO claims
                   (id, sub, holder, state, active, created_at, expires_at, party, mode)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (cid, sub, holder, "starting", 1, ts, expires_at,
                 1 if party else 0, mode),
            )
    except sqlite3.IntegrityError:
        return None
    add_event(cid, "created", f"{holder} mode={mode}")
    return get_claim(cid)


def update_claim(cid: str, **fields) -> None:
    allowed = {
        "state", "active", "started_at", "expires_at", "invite_url", "room_id",
        "invite_at", "first_connected_at", "last_connected_at", "disconnect_at",
        "close_requested", "close_reason", "closing_at", "error", "ended_at", "cleanup_ok",
        "guest_count", "pad_url",
    }
    clean = {k: v for k, v in fields.items() if k in allowed}
    if not clean:
        return
    sets = ", ".join(f"{k}=?" for k in clean)
    with db() as conn:
        conn.execute(f"UPDATE claims SET {sets} WHERE id=?", (*clean.values(), cid))


def end_claim(cid: str, reason: str, error: str | None, cleanup_ok: bool) -> None:
    row = get_claim(cid) or {}
    prior = str(row.get("error") or "").strip()
    if error and prior and prior not in error:
        error = f"{prior} | {error}"[:1500]
    elif not error and prior:
        error = prior
    update_claim(
        cid,
        active=0,
        state="ended",
        ended_at=now(),
        close_reason=reason,
        error=error,
        cleanup_ok=1 if cleanup_ok else 0,
        invite_url=None,
    )
    if error:
        set_state("last_error", error)
    add_event(cid, "ended", f"{reason} cleanup_ok={cleanup_ok} {error or ''}".strip())



def _ensure_pad_link(row: dict) -> str:
    """Return a live solo claim's controller link, minting it if it is missing.

    The link used to live only in memory and, separately, was filtered out of
    update_claim's whitelist -- both left a live session with no button and no
    explanation. Reading it back is now self-healing.
    """
    cid = str(row.get("id") or "")
    url = str(row.get("pad_url") or "")
    if url or not cid:
        return url
    if str(row.get("mode") or "party") != "solo" or str(row.get("state") or "") != "live":
        return url
    try:
        code, link = engine_post(
            "/api/ps5/rp/pad-link/internet", {"open": True, "console": PS5_HOST}, timeout=15
        )
        if isinstance(link, dict):
            url = _pad_url_for_browser(link)
        if url:
            _solo_links[cid] = url
            update_claim(cid, pad_url=url)
            add_event(cid, "pad_link_backfill", url)
            log(f"claim {cid} pad link backfilled")
    except Exception as exc:
        log(f"pad link backfill failed: {exc}")
    return url

def claim_json(row: dict, sub: str) -> dict:
    mine = row["sub"] == sub
    mode = str(row.get("mode") or ("party" if int(row.get("party", 1) or 0) else "solo"))
    # Party claims have no cap: report no expiry and no countdown at all.
    expires_at = int(row.get("expires_at") or 0) if mode == "solo" else 0
    remaining = max(0, expires_at - now()) if expires_at else None
    grace = None
    if row.get("disconnect_at"):
        grace = max(0, GRACE_SECONDS - (now() - int(row["disconnect_at"])))
    return {
        "id": row["id"],
        "state": row["state"],
        "mine": mine,
        "holder": row["holder"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "expires_at": expires_at,
        "remaining_s": remaining,
        "invite": row["invite_url"] if mine and row["state"] == "live" else None,
        "invite_at": row["invite_at"],
        "guest_connected": bool(row["guest_count"]),
        "guest_count": row["guest_count"],
        "party": bool(int(row.get("party", 1) or 0)),
        "mode": mode,
        # who this claim plays as on the console: the OIDC identity's profile
        "profile": _profile_for_claim(row),
        # solo: the phone-as-controller link (Player 1), empty for party
        "pad_url": (_ensure_pad_link(row)
                    or _solo_links.get(str(row.get("id") or ""), "")),
        "disconnect_grace_s": grace,
        "close_reason": row["close_reason"],
        "error": row["error"],
    }


def is_owner(sub: str, email: str = "") -> bool:
    if DEV_USER:
        return True
    return sub in OWNER_SUBS or (email or "").lower() in OWNER_EMAILS


def owner_name() -> str:
    """The owner's display name as Pocket ID recorded it.

    Player names in the UI come from the identity provider, never from a string
    typed into the code: the console owner can rename themselves in Pocket ID
    and the page follows.
    """
    try:
        with db() as conn:
            rows = conn.execute("SELECT sub, email, display_name FROM users").fetchall()
    except Exception:  # noqa: BLE001
        return "The owner"
    for row in rows:
        if is_owner(row["sub"], row["email"] or ""):
            name = (row["display_name"] or "").strip()
            return name or "The owner"
    return "The owner"


def party_status() -> dict:
    """View of the room for a signed-in friend: which pads are free and
    whether there is a room at all. No auth — a friend needs to know before they
    type anything. A pad is 'taken' when a remote guest holds it; P1 additionally
    belongs to the console's own controller whenever somebody stands at the TV."""
    claim = active_claim() or {}
    snap = engine_snapshot()
    join = snap.get("join") if isinstance(snap.get("join"), dict) else {}
    is_open = bool(claim and claim.get("state") == "live"
                   and str(claim.get("mode") or "party") != "solo")
    held: dict[int, str] = {}
    for guest in (join.get("guests") or []):
        if not isinstance(guest, dict):
            continue
        try:
            player = int(guest.get("player") or 0)
        except (TypeError, ValueError):
            continue
        if player:
            held[player] = str(guest.get("name") or "").strip()
    # MAX_PLAYERS counts guests, not players: the engine's guest_profiles take
    # {player: 2-4}, so three guests occupy P2-P4 and P1 is the console itself.
    # Rendering 1..MAX_PLAYERS offered one seat too few.
    seats = [{"n": 1, "state": "taken", "who": "TV"}]
    for n in range(2, MAX_PLAYERS + 2):
        who = held.get(n, "")
        seats.append({"n": n, "state": "taken" if who else "free", "who": who})
    return {
        "ok": True,
        "open": is_open,
        "holder": (claim.get("holder") or "") if claim else "",
        "claim_id": (claim.get("id") or "") if claim else "",
        "expires_at": int(claim.get("expires_at") or 0) if claim else 0,
        "players_in": int(join.get("players_in") or 0),
        "seats": seats,
        "max_players": MAX_PLAYERS,
        "invite": (claim.get("invite_url") or "") if is_open else "",
        "guest_url": PUBLIC_BASE + "/guest",
        "party": bool(int((claim or {}).get("party", 1) or 0)),
        "console": console_summary().get("state", ""),
    }


# ── brand chrome ────────────────────────────────────────────────────────────
# Two dead ends are server-rendered by hand: the signed-out notice and the
# access-problem page. Both wear the Playlink brand so neither looks like a
# different product. Tokens mirror static/app.css; the wordmark is the real
# outlined SVG, never retyped.
_BRAND_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#171715">
<title>Playlink — __TITLE__</title>
<style>
@font-face{font-family:'Rubik';font-style:normal;font-weight:300 900;font-display:swap;src:url('/static/fonts/rubik-latin.woff2') format('woff2')}
:root{--graphite:#171715;--orange:#F28A32;--orange-deep:#D95B25;--ivory:#F3F0EA;--grey:#A6A098}
*{box-sizing:border-box}
body{margin:0;min-height:100vh;display:grid;place-items:center;padding:32px 20px;
 background:radial-gradient(120% 52% at 50% -14%,rgba(242,138,50,.11),transparent 68%) var(--graphite);
 color:var(--ivory);font-family:'Rubik',system-ui,-apple-system,'Segoe UI',sans-serif;
 line-height:1.55;-webkit-font-smoothing:antialiased}
main{width:100%;max-width:26rem}
.lockup{display:block;width:101px;height:28px;margin-bottom:30px}
h1{font-size:24px;font-weight:600;letter-spacing:-.015em;margin:0 0 10px}
p{margin:0 0 20px;color:var(--grey);font-size:14px}
a.primary{display:inline-flex;align-items:center;justify-content:center;min-height:46px;
 padding:12px 20px;border-radius:12px;background:var(--orange);color:var(--graphite);
 font-weight:600;font-size:15px;text-decoration:none}
a.primary:hover{background:var(--orange-deep);color:var(--ivory)}
a.quiet{display:inline-block;margin-top:18px;color:var(--grey);font-size:13px;
 text-decoration:none;border-bottom:1px solid rgba(243,240,234,.16);padding-bottom:2px}
a.quiet:hover{color:var(--ivory)}
:focus-visible{outline:2px solid var(--orange);outline-offset:3px;border-radius:4px}
</style></head>
<body><main>
<img class="lockup" src="/static/brand/lockup.svg" alt="Playlink" width="101" height="28">
<h1>__TITLE__</h1>
<p>__MESSAGE__</p>
__ACTIONS__
</main></body></html>"""


def brand_page(title: str, message: str, actions: str = "") -> bytes:
    return (
        _BRAND_PAGE.replace("__TITLE__", title)
        .replace("__MESSAGE__", message)
        .replace("__ACTIONS__", actions)
    ).encode()


# ── OIDC ────────────────────────────────────────────────────────────────────
_discovery: dict = {}
_discovery_lock = threading.Lock()


def discover() -> dict:
    global _discovery
    with _discovery_lock:
        if _discovery:
            return _discovery
    url = f"{OIDC_ISSUER}/.well-known/openid-configuration"
    with urllib.request.urlopen(url, timeout=12) as r:
        data = json.load(r)
    with _discovery_lock:
        _discovery = data
    log("oidc discovery loaded")
    return data


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def http_post_form(url: str, data: dict, timeout: int = 20) -> dict:
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded",
                 "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def http_get_json(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def jwt_claims(token: str) -> dict:
    """Claims from an id_token received directly from the token endpoint.

    The token never traversed the browser or an untrusted party; TLS and the
    client-secret/PKCE-bound code exchange are the trust boundary.
    """
    try:
        payload = token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception:
        return {}


# ── engine client ───────────────────────────────────────────────────────────
class ClaimFailure(Exception):
    pass


def engine_call(method: str, path: str, body=None, timeout: int = 20):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        ENGINE_URL + path, data=data, method=method,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode(errors="replace")
            try:
                return r.status, json.loads(raw)
            except ValueError:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode(errors="replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw
    except Exception as exc:  # noqa: BLE001
        return 0, {"error": f"{type(exc).__name__}: {exc}"}


_JOIN_PAGE_LOCK = threading.Lock()
_JOIN_PAGE_BODY: list[bytes] = []


def _inject_head(body: bytes, extra: bytes) -> bytes:
    """Insert script bytes right after <head> (or at the top if there is none)."""
    if b"<head>" in body:
        return body.replace(b"<head>", b"<head>" + extra, 1)
    return extra + body


def _tailnet_notice_scripts(on_home: bool = False) -> bytes:
    """Config global + shared probe script for the engine-served pages.

    /join/ and /pad are the engine's HTML served from this origin; the shared
    probe (static/tailnet.js) installs the Tailscale-off gate when it finds
    window.__playlinkTurn. The values are the ones the join page already gets,
    so this adds no exposure and no endpoint for pages opened without a session.
    window.__playlinkOnHome skips the gate for LAN/tailnet visitors.
    """
    config = json.dumps(TURN_CONFIG).replace("<", "\\u003c")
    home = "window.__playlinkOnHome=true;" if on_home else ""
    return (
        "<script>" + home + "window.__playlinkTurn=" + config + ";</script>"
        '<script src="/static/tailnet.js" defer></script>'
    ).encode()


def engine_join_page() -> bytes:
    """The PS5Upload guest page, fetched from the engine and cached.

    The engine serves the standalone single-file join page at GET /join (no
    trailing slash; /join/ is the engine's own SPA shell). This app owns the
    name/TURN injection in serve_join; the page itself is the engine's.
    """
    with _JOIN_PAGE_LOCK:
        if _JOIN_PAGE_BODY:
            return _JOIN_PAGE_BODY[0]
        with urllib.request.urlopen(ENGINE_URL + "/join", timeout=20) as resp:
            body = resp.read()
        if not body or b"<html" not in body[:400].lower():
            raise ValueError("engine /join did not return an HTML page")
        _JOIN_PAGE_BODY.append(body)
        return body


def engine_get(path: str, timeout: int = 8):
    return engine_call("GET", path, timeout=timeout)


def engine_post(path: str, body=None, timeout: int = 90):
    return engine_call("POST", path, body, timeout=timeout)


def rp_is_active(rp) -> bool:
    return isinstance(rp, dict) and bool(rp.get("session"))


def engine_snapshot(force: bool = False) -> dict:
    """Read DDP, Remote Play, and join state with a small cache."""
    global _engine_cache, _engine_cache_at
    with _engine_lock:
        if not force and _engine_cache and time.time() - _engine_cache_at < 2.0:
            return dict(_engine_cache)
    ddp_code, ddp = engine_get(f"/api/ps5/power/ddp-status?console={quote(PS5_HOST)}", timeout=6)
    rp_code, rp = engine_get(f"/api/ps5/rp/session?console={quote(PS5_HOST)}", timeout=6)
    join_code, join = engine_get(f"/api/join?console={quote(PS5_HOST)}", timeout=6)
    snap = {
        "ddp_code": ddp_code,
        "ddp": ddp if isinstance(ddp, dict) else {},
        "rp_code": rp_code,
        "rp": rp if isinstance(rp, dict) else {},
        "join_code": join_code,
        "join": join if isinstance(join, dict) else {},
    }
    with _engine_lock:
        _engine_cache = snap
        _engine_cache_at = time.time()
    return dict(snap)


def invalidate_engine_cache() -> None:
    global _engine_cache_at
    with _engine_lock:
        _engine_cache_at = 0.0


def console_summary() -> dict:
    snap = engine_snapshot()
    ddp = snap["ddp"]
    rp = snap["rp"]
    join = snap["join"]
    claim = active_claim()
    if owner_busy():
        return {"state": "owner_busy", "detail": f"{owner_name()} is using the PS5", "running_app": ddp.get("running_app_name") or ""}
    if claim and claim["state"] in ("starting", "live", "closing"):
        return {"state": "in_use", "detail": "Someone is playing", "running_app": ddp.get("running_app_name") or ""}
    if snap["ddp_code"] == 0 and snap["rp_code"] == 0 and snap["join_code"] == 0:
        return {"state": "fault", "detail": "PS5Upload engine unreachable", "running_app": ""}
    if join.get("playing") or join.get("guests") or rp_is_active(rp):
        return {"state": "busy", "detail": "A Remote Play session is active", "running_app": ddp.get("running_app_name") or ""}
    running = str(ddp.get("running_app_name") or "").strip()
    if running:
        return {"state": "busy", "detail": f"PS5 is running {running}", "running_app": running}
    if ddp.get("code") == 620 or "standby" in str(ddp.get("status_text", "")).lower():
        return {"state": "asleep", "detail": "PS5 is asleep — claim to wake it", "running_app": ""}
    if snap["ddp_code"] == 0:
        return {"state": "asleep", "detail": "PS5 is not answering DDP — claim will try to wake it", "running_app": ""}
    return {"state": "free", "detail": "PS5 is free", "running_app": ""}


def _claim_alive(cid: str) -> bool:
    row = get_claim(cid)
    return bool(row and row["active"] and row["state"] in ("starting", "live"))


def _wait_ddp_awake(timeout: int = 30) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        code, ddp = engine_get(f"/api/ps5/power/ddp-status?console={quote(PS5_HOST)}", timeout=5)
        if code == 200 and isinstance(ddp, dict):
            text = str(ddp.get("status_text", "")).lower()
            if ddp.get("code") != 620 and "standby" not in text:
                return True
        time.sleep(2)
    return False


def _ensure_helper(cid: str) -> None:
    code, status = engine_get(f"/api/ps5/status?addr={quote(PS5_HOST)}", timeout=12)
    if code == 200:
        return
    add_event(cid, "helper_repair", f"status={code}")
    rcode, restored = engine_post(
        "/api/pkg/payload-restore", {"ps5_addr": PS5_HOST}, timeout=120
    )
    add_event(cid, "helper_restore", f"{rcode} {str(restored)[:300]}")
    if rcode not in (200, 202):
        raise ClaimFailure("The PS5 helper is not loaded and automatic restore failed.")
    deadline = time.time() + 30
    while time.time() < deadline:
        code, _ = engine_get(f"/api/ps5/status?addr={quote(PS5_HOST)}", timeout=8)
        if code == 200:
            return
        time.sleep(1)
    raise ClaimFailure("The PS5 helper did not come back after restore.")


def _profile_for_claim(claim: dict) -> str:
    """The PS5 local profile this OIDC identity should use. Match display
    name/email tokens; unknown users get the Guest fallback."""
    row = user_row(str(claim.get("sub") or "")) or {}
    pinned = str(row.get("profile") or "").strip()
    if pinned:
        # Someone already resolved this identity to a profile: keep it, even if
        # they rename their OIDC account later.
        return pinned
    values = [
        claim.get("holder"),
        row.get("display_name"),
        row.get("email"),
        claim.get("sub"),
    ]
    blob = " ".join(str(v or "").lower() for v in values)
    tokens = {t for t in re.split(r"[^a-z0-9]+", blob) if t}
    email = str(row.get("email") or "").lower()
    if "@" in email:
        tokens.add(email.split("@", 1)[0])
        tokens.add(email)
    for key, target in PROFILE_MAP.items():
        if key in tokens or key in blob:
            return target
    return GUEST_PROFILE_NAME


def _guest_profile_seat(cid: str) -> list[dict]:
    """Choose the PS5 profile for Player 2 before the console can ask the
    guest. A guest must never get the TV profile picker: picking the host's
    own profile ends the host stream (and can put the console into a bad
    shutdown). The owner is seated as their foreground profile with the
    explicit owner confirmation; a friend needs a second, already signed-in
    profile on the console."""
    claim = get_claim(cid) or {}
    owner = bool(claim.get("sub") and is_owner(claim["sub"]))
    code, data = engine_get(
        f"/api/join/profiles?addr={quote(PS5_HOST)}", timeout=15
    )
    add_event(cid, "profiles", f"{code} {str(data)[:300]}")
    if code != 200 or not isinstance(data, dict):
        raise ClaimFailure(f"Could not read the PS5 profiles: {str(data)[:300]}")
    users = data.get("users") or []
    if isinstance(users, dict):
        users = users.get("users") or users.get("items") or list(users.values())
    users = [u for u in users if isinstance(u, dict)]
    foreground = next((u for u in users if u.get("foreground")), None)
    wanted = _profile_for_claim(claim)
    add_event(cid, "profile_choice", f"{claim.get('holder')} -> {wanted} owner={owner}")
    # The identity's profile or nothing. Falling back to whoever is in front is
    # how an owner ends up playing as somebody else (and pinning it): a claim
    # must fail loudly instead.
    exact = [u for u in users if str(u.get("name") or "").casefold() == wanted.casefold()]
    loose = [
        u for u in users
        if str(u.get("name") or "").casefold().startswith(wanted.casefold())
        or wanted.casefold().startswith(str(u.get("name") or "").casefold())
    ]
    target = (exact or loose or [None])[0]
    available = ", ".join(str(u.get("name") or "?") for u in users) or "none"
    why = (f"PS5 profile {wanted!r} is not signed in on the console. "
           f"Signed in: {available}. Sign that profile in on the PS5 before "
           f"claiming, then claim again.")
    if not target:
        raise ClaimFailure(why)
    try:
        uid = int(target.get("id") if target.get("id") is not None else target.get("user"))
    except (TypeError, ValueError):
        raise ClaimFailure("The PS5 returned a profile without a usable user id.")
    name = str(target.get("name") or ("Host" if owner else wanted))[:64]
    try:
        if name.casefold() == wanted.casefold() or name.casefold().startswith(wanted.casefold()):
            with db() as conn:
                conn.execute("UPDATE users SET profile=? WHERE sub=?", (name, claim.get("sub")))
            add_event(cid, "profile_pinned", f"{claim.get('holder')} plays as {name}")
        else:
            add_event(cid, "profile_note", f"not pinning {name!r} for {wanted!r}")
    except Exception as exc:  # a profile note must never fail a claim
        add_event(cid, "profile_note", f"could not pin profile: {exc}")
    # The settings API only accepts guest players 2-4 ("player: 2-4"), so the seat
    # is always declared as a co-op pad here. Solo claims move the guest onto
    # player 1 at runtime (see _seat_solo) once they are actually in the room.
    return [{"player": 2, "user": uid, "name": name, "owner": owner}]


COMPANION_READY = "running"
COMPANION_BLOCKED = {"no_bind", "unavailable", "off"}


def _companion_state(cid: str = "") -> str:
    """The helper's pad-binding companion on the console: running, starting,
    no_bind, unavailable, off, or "" before the console has been asked."""
    code, data = engine_get(f"/api/join/profiles?addr={quote(PS5_HOST)}", timeout=15)
    if code != 200 or not isinstance(data, dict):
        if cid:
            add_event(cid, "companion", f"read failed {code} {str(data)[:200]}")
        return ""
    return str(data.get("companion") or "")


def _wait_companion_ready(cid: str) -> bool:
    """Wait until the console can seat Player 2 before inviting anybody.

    The companion needs tens of seconds to come up. A guest admitted before it
    runs is asked "Who's using this controller?" on the TV, and that picker
    offers the host's own profile first: picking it ends the host's Remote Play
    stream. So no invite is published until the seat can be applied, and a
    console that cannot seat guests fails the claim instead of showing the
    picker. Returns False only when the claim went away while waiting.
    """
    deadline = time.time() + SEAT_READY_SECONDS
    seen = None
    while time.time() < deadline:
        state = _companion_state(cid)
        if state != seen:
            add_event(cid, "companion", state or "unknown")
            log(f"claim {cid} seat companion: {state or 'unknown'}")
            seen = state
        if state == COMPANION_READY:
            return True
        if state in COMPANION_BLOCKED:
            raise ClaimFailure(
                f"The PS5 helper cannot seat a guest in a profile ({state}). "
                "Update the PS5Upload helper on the console and claim again."
            )
        if not _claim_alive(cid):
            return False
        time.sleep(2)
    raise ClaimFailure(
        "The PS5 seat helper did not come up in time "
        f"({SEAT_READY_SECONDS}s, last state: {seen or 'unknown'}). "
        "Claim again; if it repeats, reload the PS5Upload helper on the console."
    )


def _party_picture_off(cid: str) -> None:
    """Party + stream seat: mark the picture on this device off for the session.

    The engine offers the stream's controller to a friend only when nobody on
    the host's side uses it: the picture is off here, no linked phone plays
    and no guest has the seat yet (stream_seat_free). A party stream has no
    page attached at all, but the engine's picture flag still starts "on", so
    ask for it explicitly.
    """
    if not PARTY_STREAM_SEAT:
        return
    if str((get_claim(cid) or {}).get("mode") or "party") == "solo":
        return
    code, data = engine_post("/api/ps5/rp/picture", {"host": PS5_HOST, "on": False}, timeout=20)
    add_event(cid, "picture_off", f"{code} {str(data)[:160]}")


def _start_stream(cid: str) -> None:
    row = get_claim(cid) or {}
    body = {
        "host": PS5_HOST,
        "width": 1920,
        "height": 1080,
        "fps": 60,
        "bitrate_kbps": 15000,
        "keep_alive_s": 600,
    }
    if str(row.get("mode") or "party") == "solo":
        # The solo player watches on a phone or a browser pad, and the engine
        # otherwise streams HEVC -- which those players refuse with "this device
        # can't play this stream's picture". H.264 plays everywhere.
        body["codec"] = "h264"
        add_event(cid, "stream_codec", "solo -> h264")
        # Nobody is at the TV in solo: the stream must run as the player's OWN
        # profile. Left to itself the engine picks its chosen pairing, and the
        # guest then plays a pad their account does not own — the game
        # launches under the other user and the controls stop meaning anything.
        user = _profile_for_claim(row)
        body["user"] = user
        add_event(cid, "stream_user", f"solo -> {user}")
    # Clear a stale "in_use" marker left by an interrupted session. If a real
    # session were active, the claim would not have been created.
    engine_post("/api/ps5/rp/stop", {"host": PS5_HOST, "confirm_friends": True}, timeout=30)
    time.sleep(1)
    last_error = "Remote Play did not start."
    for attempt in range(1, 4):
        if not _claim_alive(cid):
            return
        code, data = engine_post("/api/ps5/rp/start", body, timeout=120)
        add_event(cid, "rp_start", f"attempt={attempt} code={code} {str(data)[:300]}")
        if code == 200 and isinstance(data, dict) and (data.get("started") or data.get("session")):
            deadline = time.time() + 25
            while time.time() < deadline:
                scode, sess = engine_get(
                    f"/api/ps5/rp/session?console={quote(PS5_HOST)}", timeout=8
                )
                if scode == 200 and isinstance(sess, dict) and sess.get("session") and sess.get("playing"):
                    _party_picture_off(cid)
                    return
                if not _claim_alive(cid):
                    return
                time.sleep(1)
            last_error = "Remote Play started but no video session became active."
        elif isinstance(data, dict) and data.get("code") == "in_use":
            last_error = "Remote Play is still finishing on the console."
        else:
            last_error = f"Remote Play did not start: {str(data)[:300]}"
        if attempt < 3:
            # Use the engine's retry hint when it gives one; otherwise let the
            # previous session release.
            _, sess = engine_get(f"/api/ps5/rp/session?console={quote(PS5_HOST)}", timeout=8)
            last_end = (sess.get("last_end") or {}) if isinstance(sess, dict) else {}
            wait_s = int(last_end.get("retry_s") or 12) + 3
            add_event(cid, "rp_retry", f"attempt={attempt} wait={wait_s}s {last_error}")
            time.sleep(wait_s)
    raise ClaimFailure(last_error)


def _open_room(cid: str, guest_profiles: list[dict] | None = None) -> tuple[str, str]:
    claim = get_claim(cid) or {}
    # A phone guest must never open the PS5 system UI: the profile picker
    # stops the host stream when a guest controller picks the host's user.
    # The owner still has the full system UI on the console itself.
    owner = bool(claim.get("sub") and is_owner(claim["sub"]))
    settings_body = {
        "addr": PS5_HOST,
        "page_base": PUBLIC_BASE + "/",
        "max_players": MAX_PLAYERS,
        "block_system_buttons": True,
        "invites": "anywhere",
        # In solo the stream owns a pad so it can be handed to the guest as
        # Player 1 (the main controller). With stream_seat off the engine has no
        # player 1 to give and answers join/seat {to:1} with 409 no_stream_seat.
        # Party keeps it off: the host holds the main pad and guests co-op 2-4.
        # PLAYLINK_PARTY_STREAM_SEAT=1 lets a party room offer the stream's
        # controller to the first friend instead (games that count console
        # users need that: see _party_picture_off).
        "stream_seat": str(claim.get("mode") or "party") == "solo" or PARTY_STREAM_SEAT,
    }
    # Always send the key: omitting it means "keep what was there", so a solo
    # room inherited the previous party claim's binding (a guest seated as
    # somebody else). An empty list clears it.
    settings_body["guest_profiles"] = guest_profiles or []
    code, settings = engine_post(
        "/api/join/settings",
        settings_body,
        timeout=30,
    )
    add_event(cid, "join_settings", f"{code} {str(settings)[:300]}")
    if code != 200:
        raise ClaimFailure(f"Room settings failed: {str(settings)[:300]}")
    code, opened = engine_post("/api/join/open", {"addr": PS5_HOST}, timeout=30)
    add_event(cid, "join_open", f"{code} {str(opened)[:300]}")
    if code != 200:
        raise ClaimFailure(f"Room did not open: {str(opened)[:300]}")
    # No invite until the console can actually seat Player 2: a guest who joins
    # before that gets the TV profile picker, and picking the host's own profile
    # ends the host stream (see _wait_companion_ready). A solo room declares no
    # guest profile, so there is no seat to bind and the companion is not needed
    # -- waiting for it there only made solo claims fail on a helper it never uses.
    if guest_profiles and not _wait_companion_ready(cid):
        return "", ""
    code, invite = engine_post(
        "/api/join/invite",
        {"addr": PS5_HOST, "internet": True, "new": True, "share": True},
        timeout=30,
    )
    add_event(cid, "join_invite", f"{code} {str(invite)[:300]}")
    if code != 200 or not isinstance(invite, dict):
        raise ClaimFailure(f"Room invite failed: {str(invite)[:300]}")
    raw = ((invite.get("share") or {}).get("url")
           or (invite.get("internet") or {}).get("url")
           or "")
    room = ((invite.get("internet") or {}).get("room")
            or invite.get("room") or "")
    if not raw:
        raise ClaimFailure("Room invite returned no share URL.")
    return rewrite_invite(raw, str(claim.get("holder") or "")), str(room)


def rewrite_invite(url: str, guest_name: str = "") -> str:
    """Point the guest's hub field at this app's /ws tunnel, and carry the
    signed-in holder's name so the join page does not reuse a stale guest name
    (the join page stores its last name in localStorage)."""
    parts = urlsplit(url)
    pairs = parse_qsl(parts.fragment, keep_blank_values=True)
    out = []
    for key, value in pairs:
        if key == "hub":
            value = HUB_PUBLIC
        elif key == "ts":
            # The engine advertises a plain http://100.x Tailscale URL. Keep the
            # path, but send the browser to this app's loopback signal relay:
            # an HTTPS page cannot open ws://, and the engine rejects a foreign
            # Host/Origin. The join page appends /api/join/signal.
            value = TAILSCALE_JOIN
        elif key == "n":
            # The engine puts the guest name in the fragment too; it is replaced
            # below with the signed-in friend's own name.
            continue
        elif key == "lan":
            # Do not advertise the LAN URL to remote clients. Tailscale subnet
            # routes make the engine's LAN address reachable from LTE, so the join page
            # picks the LAN path first, then WebRTC media fails because the
            # browser does not carry the subnet route. Keep LAN users on the
            # app's /ws relay instead.
            continue
        out.append((key, value))
    if not any(k == "hub" for k, _ in out):
        out.append(("hub", HUB_PUBLIC))
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k != "n"]
    if guest_name:
        query.append(("n", guest_name[:32]))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), urlencode(out)))


def start_claim(cid: str) -> None:
    started = threading.Event()
    with _start_lock:
        _start_events[cid] = started
    try:
        add_event(cid, "start", "wake")
        wake_body: dict = {"host": PS5_HOST}
        wake_row = get_claim(cid) or {}
        # Wake straight into the claimant's own profile. Left out, the engine
        # signs in its chosen pairing, which shows up as that account connecting
        # and dropping on the console -- and in party it left the TV signed into
        # the wrong user, so the room could not bind the host's own seat.
        wake_body["user"] = _profile_for_claim(wake_row)
        # 60s, not 120: an unreachable console answers at once, and a console in
        # deep rest that can be woken answers inside a few seconds. Waiting two
        # minutes only made the page sit on "waking up console" for nothing.
        code, wake = engine_post("/api/ps5/power/wake-login", wake_body, timeout=WAKE_TIMEOUT)
        if code == 0 and "timed out" in str(wake).lower():
            # Slow boot: the wake is out and the engine is still waiting for
            # the console. Don't fail the claim — wait for DDP to answer, then
            # ask for the sign-in again (on an awake console it returns as
            # soon as the sign-in is done). A claim failed at this point left
            # the console booting with nobody driving it, and it went back to
            # rest on its own.
            add_event(cid, "wake_slow", f"wake-login timed out after {int(WAKE_TIMEOUT)}s")
            if _wait_ddp_awake(WAKE_SLOW_WAIT):
                if not _claim_alive(cid):
                    return
                code, wake = engine_post("/api/ps5/power/wake-login", wake_body, timeout=WAKE_SLOW_WAIT)
        add_event(cid, "wake", f"{code} {str(wake)[:300]}")
        if code not in (200, 202):
            text = str(wake)
            if "unreachable" in text.lower() or "os error 113" in text:
                raise ClaimFailure(
                    "The PS5 is off or off the network — it cannot be woken from here. "
                    "Switch it on at home, or turn on Settings > System > Power Saving > "
                    "Features Available in Rest Mode > Stay Connected to the Internet, "
                    "then claim again."
                )
            raise ClaimFailure(f"The PS5 did not wake: {text[:300]}")
        if isinstance(wake, dict) and wake.get("ok") is False:
            raise ClaimFailure(f"The PS5 did not accept the wake: {str(wake)[:300]}")
        if isinstance(wake, dict) and wake.get("signed_in") is False:
            raise ClaimFailure("The PS5 woke but is not signed in.")
        if not _wait_ddp_awake(30):
            raise ClaimFailure("The PS5 woke but did not become ready.")
        # Give the console a moment to finish coming out of rest mode before
        # asking for the helper or a Remote Play session.
        time.sleep(8)
        if not _claim_alive(cid):
            return
        _ensure_helper(cid)
        if not _claim_alive(cid):
            return
        # Decide who Player 2 plays as before any stream starts. If this is a
        # friend and no safe second profile exists, fail here rather than let
        # the console ask them to pick a profile (picking the host's own
        # profile ends the host stream).
        mode = str((get_claim(cid) or {}).get("mode") or "party")
        if mode == "solo":
            # Solo: no profile binding, so the friend lands on the stream's own
            # controller (Player 1) rather than a co-op pad that a single-player
            # game ignores. The stream already runs as the player's own profile,
            # so that controller has a profile and the TV does not ask.
            guest_profiles = []
            add_event(cid, "seat_plan", "solo: no binding, guest takes the stream's controller")
        else:
            # Party: bind nothing. The claimant is the host standing at the TV
            # (Player 1 on the console's own controller); guests co-op on pads
            # 2-4 and the TV asks each of them who they are, where Quick Play is
            # the safe answer. Binding the claimant's own profile here was the
            # single point of failure: the console had been left signed in as
            # another user, so the whole claim died with
            # "PS5 profile 'Alice' is not signed in on the console".
            guest_profiles = []
            add_event(cid, "seat_plan", "party: no binding, guests co-op on pads 2-4")
        if not _claim_alive(cid):
            return
        _start_stream(cid)
        if not _claim_alive(cid):
            return
        if mode == "solo":
            # A room guest is always Player 2, which a single-player game
            # ignores. The pad link makes a phone the stream's own controller
            # instead: the person plays as Player 1, the profile that launched
            # the game.
            code, link = engine_post(
                "/api/ps5/rp/pad-link/internet",
                {"open": True, "console": PS5_HOST},
                timeout=40,
            )
            url = _pad_url_for_browser(link if isinstance(link, dict) else {})
            if not url and isinstance(link, dict):
                url = str((link.get("internet") or {}).get("url") or "")
            add_event(cid, "pad_link", f"{code} {url or str(link)[:160]}")
            if url:
                _solo_links[cid] = url
                try:
                    update_claim(cid, pad_url=url)
                except Exception as exc:
                    log(f"pad url not stored: {exc}")
        if mode == "solo":
            # A room from an earlier claim may still be open on the engine; a
            # friend could join it as Player 2 and end this stream by picking
            # the wrong profile. Solo closes every room before it publishes.
            engine_post("/api/join/close", {"addr": PS5_HOST, "confirm_friends": True}, timeout=20)
            # No room for solo. A room guest is always Player 2, and picking the
            # host's own profile on that controller ends the stream -- the exact
            # failure the pad link exists to avoid. The pad link carries the
            # picture-less controller; the console's own screen shows the game.
            invite, room = "", ""
        else:
            invite, room = _open_room(cid, guest_profiles)
        if not _claim_alive(cid):
            # A release raced the start; make sure the just-opened stream is closed.
            engine_post("/api/ps5/rp/stop", {"host": PS5_HOST, "confirm_friends": True}, timeout=30)
            return
        update_claim(
            cid,
            state="live",
            started_at=now(),
            invite_url=invite,
            room_id=room,
            invite_at=now(),
        )
        add_event(cid, "live", f"room={room or 'solo'} invite_at={now()}")
        log(f"claim {cid} live room={room or 'solo (pad link)'}")
    except ClaimFailure as exc:
        log(f"claim {cid} start failed: {exc}")
        update_claim(cid, error=str(exc)[:1000])
        notify_ops("start_failed", "Playlink could not start a session", str(exc))
        begin_close(cid, "fault", str(exc), standby=True)
    except Exception as exc:  # noqa: BLE001
        log(f"claim {cid} unexpected start error: {type(exc).__name__}")
        msg = "Playlink hit an unexpected error while starting the console."
        update_claim(cid, error=msg)
        notify_ops("start_failed", "Playlink start error", f"{type(exc).__name__}: {exc}")
        begin_close(cid, "fault", msg, standby=True)
    finally:
        started.set()
        with _start_lock:
            _start_events.pop(cid, None)


def begin_close(cid: str, reason: str, error: str | None = None, standby: bool = True) -> None:
    row = get_claim(cid)
    if not row or not row["active"] or row["state"] == "ended":
        return
    if row["state"] == "closing":
        return
    update_claim(
        cid,
        state="closing",
        close_requested=1,
        close_reason=reason,
        closing_at=now(),
        error=error if error is not None else row["error"],
    )
    add_event(cid, "closing", f"{reason} standby={standby}")
    with _close_lock:
        if cid in _close_started:
            return
        _close_started.add(cid)
    threading.Thread(target=close_claim, args=(cid, reason, standby), daemon=True).start()


def resume_close(cid: str, reason: str, standby: bool = True) -> None:
    """Finish a close whose worker is gone (process restart mid-close, dead thread).

    `begin_close` refuses a claim already in `closing`, so a restart that kills
    the worker leaves the console awake and the row wedged until the timeout
    path ends it without a power command. This re-runs the real close instead.
    """
    row = get_claim(cid)
    if not row or row["state"] == "ended":
        return
    with _close_lock:
        if cid in _close_started:
            return
        _close_started.add(cid)
    add_event(cid, "close_resume", f"{reason} standby={standby}")
    threading.Thread(target=close_claim, args=(cid, reason, standby), daemon=True).start()


def _session_after_stop() -> bool:
    code, sess = engine_get(f"/api/ps5/rp/session?console={quote(PS5_HOST)}", timeout=8)
    return not (code == 200 and rp_is_active(sess))


def _rp_last_end_reason() -> str:
    code, sess = engine_get(
        f"/api/ps5/rp/session?console={quote(PS5_HOST)}", timeout=8
    )
    if code != 200 or not isinstance(sess, dict):
        return ""
    if rp_is_active(sess):
        return ""
    return str((sess.get("last_end") or {}).get("reason") or "")


def _ps5_power_state() -> tuple[int, str]:
    code, ddp = engine_get(
        f"/api/ps5/power/ddp-status?console={quote(PS5_HOST)}", timeout=8
    )
    text = str(ddp.get("status_text", "")).lower() if isinstance(ddp, dict) else ""
    return code, text


def close_claim(cid: str, reason: str, standby: bool) -> None:
    errors: list[str] = []
    row = get_claim(cid)
    if not row:
        return
    # A release can land while wake-login or rp/start is still in flight. Never
    # send a power command into that window: wait for the start attempt to
    # finish (it will notice the claim is closing and stop on its own).
    with _start_lock:
        started = _start_events.get(cid)
    if started is not None and not started.wait(timeout=180):
        errors.append("start attempt still running; power control skipped")
        standby = False
    row = get_claim(cid) or row
    if standby and not row.get("started_at"):
        add_event(cid, "standby_skipped", "stream never became live")
        standby = False
    if standby and not STANDBY_ENABLED:
        add_event(cid, "standby_skipped", "PLAYLINK_STANDBY=0")
        standby = False
    if standby:
        # If the PS5 ended the session itself, it is already shutting down;
        # sending standby into that transition is what turns a clean session
        # end into a repair-mode boot. Also skip if DDP already says off/rest.
        end_reason = _rp_last_end_reason()
        dcode, dtext = _ps5_power_state()
        shutting = any(
            marker in end_reason.lower()
            for marker in ("shutting down", "shutdown", "server shutting down")
        )
        asleep = dcode == 620 or "standby" in dtext or "rest mode" in dtext
        if shutting or asleep:
            detail = end_reason or dtext or f"ddp {dcode}"
            add_event(cid, "standby_skipped", detail[:300])
            standby = False
    try:
        # If the console never opened a room, these calls are usually no-ops.
        for attempt in range(2):
            code, data = engine_post(
                "/api/join/close", {"addr": PS5_HOST, "confirm_friends": True}, timeout=30
            )
            if code in (200, 204, 404):
                break
            if code == 409 and attempt == 0:
                time.sleep(1)
                continue
            errors.append(f"join/close {code}: {str(data)[:200]}")
            break
        code, data = engine_post(
            "/api/ps5/rp/stop", {"host": PS5_HOST, "confirm_friends": True}, timeout=30
        )
        if code not in (200, 204, 404):
            errors.append(f"rp/stop {code}: {str(data)[:200]}")
        deadline = time.time() + 20
        while time.time() < deadline and not _session_after_stop():
            time.sleep(1)
        if not _session_after_stop():
            errors.append("remote-play session remained after stop")

        if standby and STANDBY_SETTLE_SECONDS > 0:
            # The console has twice gone fully off minutes after a clean
            # standby. Give it time to finish its own teardown after the stream
            # stops, then only sleep it if it is still awake and answering.
            add_event(cid, "standby_settle", f"{STANDBY_SETTLE_SECONDS}s after the stream stopped")
            time.sleep(STANDBY_SETTLE_SECONDS)
            dcode, dtext = _ps5_power_state()
            if dcode == 0 or dcode == 620 or "standby" in dtext or "rest mode" in dtext:
                add_event(cid, "standby_skipped", f"after settle: ddp {dcode} {dtext}"[:300])
                standby = False

        if standby:
            code, data = engine_post(
                "/api/ps5/power/control",
                {"addr": PS5_HOST, "action": "standby", "confirm_friends": True},
                timeout=30,
            )
            if code not in (200, 202, 204):
                errors.append(f"standby {code}: {str(data)[:200]}")
            else:
                deadline = time.time() + 25
                asleep = False
                while time.time() < deadline:
                    c, ddp = engine_get(
                        f"/api/ps5/power/ddp-status?console={quote(PS5_HOST)}", timeout=6
                    )
                    if c == 200 and isinstance(ddp, dict) and (
                        ddp.get("code") == 620
                        or "standby" in str(ddp.get("status_text", "")).lower()
                    ):
                        asleep = True
                        break
                    time.sleep(2)
                if not asleep:
                    errors.append("standby not confirmed (expected ddp code 620)")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{type(exc).__name__}: {exc}")
    finally:
        cleanup_ok = not errors
        error_text = "; ".join(errors)[:1500] if errors else None
        if error_text:
            log(f"claim {cid} cleanup incomplete: {error_text}")
            notify_ops("cleanup_failed", "Playlink cleanup incomplete", error_text)
        invalidate_engine_cache()
        end_claim(cid, reason, error_text, cleanup_ok)
        with _close_lock:
            _close_started.discard(cid)
        _admitted.pop(cid, None)
        _stream_down.pop(cid, None)
        _seat_hold.discard(cid)


def notify_ops(key: str, title: str, body: str) -> None:
    log(f"ops alert {key}: {title} — {body[:500]}")
    if not NOTIFYD_URL or not NOTIFYD_TOKEN:
        return
    payload = {
        "source": "playlink",
        "key": key,
        "severity": "critical",
        "title": title[:200],
        "body": body[:2000],
    }
    req = urllib.request.Request(
        NOTIFYD_URL + "/emit", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "X-Emit-Token": NOTIFYD_TOKEN},
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            if not (200 <= r.status < 300):
                log(f"notifyd returned {r.status}")
    except Exception as exc:  # noqa: BLE001
        log(f"notifyd unavailable: {type(exc).__name__}")


def _party_restart(cid: str) -> bool:
    """Bring a party room back when a friend knocks after the engine let the idle
    session go. The engine has no keepalive and clamps `keep_alive_s` to 600 s, so
    the room cannot be held open — it has to be reopened on demand. Capped and
    spaced out, and only while the console answers, so a dead console is never
    hammered in a loop.
    """
    attempts = _party_restarts.get(cid, 0)
    if attempts >= PARTY_RESTART_MAX:
        return False
    if time.time() - _party_restart_at.get(cid, 0.0) < PARTY_RESTART_GAP:
        return False
    code, text = _ps5_power_state()
    if code == 0 or "standby" in text:
        add_event(cid, "party_restart_skip", f"console={text or code}")
        return False
    _party_restarts[cid] = attempts + 1
    _party_restart_at[cid] = time.time()
    add_event(cid, "party_restart", f"attempt={attempts + 1}/{PARTY_RESTART_MAX}")
    log(f"claim {cid} party restart {attempts + 1}/{PARTY_RESTART_MAX}")
    try:
        _start_stream(cid)
        jcode, opened = engine_post("/api/join/open", {"addr": PS5_HOST}, timeout=30)
        add_event(cid, "party_join_open", f"{jcode} {str(opened)[:200]}")
        return True
    except ClaimFailure as exc:
        add_event(cid, "party_restart_failed", str(exc)[:300])
        return False


def _seat_guest(cid: str, guest: dict, seat: int) -> None:
    """Ask the console for a specific pad. `to: 1` is the stream's own controller,
    2-4 are extra pads; the console clamps what it will give away."""
    base = {"addr": PS5_HOST, "to": seat}
    if guest.get("id") is not None:
        body = dict(base, id=guest["id"])
    elif guest.get("player") is not None:
        body = dict(base, player=guest["player"])
    else:
        return
    code, data = engine_post("/api/join/seat", body, timeout=20)
    add_event(cid, "seat", f"{guest.get('name')} -> P{seat} code={code} {str(data)[:160]}")
    if code == 200:
        entry = _seat_requests.get(str(guest.get("name") or "").strip().lower())
        if entry:
            entry["done"] = True


def _binds_guests(cid: str) -> bool:
    """True when this claim seats guests as a chosen PS5 profile (party).

    Solo declares no guest profiles: the friend takes the stream's controller,
    so nothing is bound and the seat companion has nothing to do."""
    return str((get_claim(cid) or {}).get("mode") or "party") != "solo"




def _pad_url_for_browser(pad: dict) -> str:
    """Build the controller link on our own origin.

    The engine offers two shapes:

      * `internet.url` -> /pad/#room=..&k=..&fp=..&hub=hub.phantomptr.com
        The page decides "this code has expired" in-page unless that hub is
        reachable, and the hub is not ours.
      * `url` -> http://<lan>:19113/pad#t=<token>
        Works, but plain http is not a secure context.

    Keeping the token and serving the page from our https origin gives a
    controller that loads, connects, and is not tied to a vendor relay.
    """
    try:
        frag = urlsplit(str((pad or {}).get("url") or "")).fragment
        token = ""
        for pair in frag.split("&"):
            if pair.startswith("t="):
                token = pair[2:]
        if token:
            # `w=1` is the watch role. Without it the page is a controller with
            # an empty black area; with it, it draws the picture on a canvas and
            # still drives the pad ("Watching, and you have the controller").
            return f"{PUBLIC_BASE}/pad#t={token}&w=1"
    except Exception:
        pass
    return ""

_pad_granted: dict[int, float] = {}


def _pad_approver() -> None:
    """Approve phones that ask for the pad link's controller, always.

    This used to live inside a live claim's monitor, so a phone that asked
    after a claim ended waited for an approval that could never come. It also
    hands the controller to a pad that connected as a watcher.
    """
    while True:
        try:
            code, pad = engine_get(
                f"/api/ps5/rp/pad-link?console={quote(PS5_HOST)}", timeout=10
            )
            if code == 200 and isinstance(pad, dict) and pad.get("open"):
                for ask in pad.get("pending") or []:
                    pid = ask.get("id") if isinstance(ask, dict) else None
                    if pid is None:
                        continue
                    rc, _ = engine_post(
                        "/api/ps5/rp/pad-link/decide", {"id": pid, "allow": True}, timeout=15
                    )
                    log(f"pad {pid} allowed ({rc})")
                # Hand the controller to a watcher once. Re-granting every tick
                # spammed the engine for the whole connection: the pad entry
                # keeps reporting watch=true, so the condition must be "watch
                # and not control", with a cooldown in case it never sticks.
                live_ids = set()
                for watcher in pad.get("pads") or []:
                    if not isinstance(watcher, dict):
                        continue
                    wid = watcher.get("id")
                    if wid is None:
                        continue
                    live_ids.add(wid)
                    if not watcher.get("watch") or watcher.get("control"):
                        continue
                    last = _pad_granted.get(wid, 0.0)
                    if time.time() - last < 30:
                        continue
                    rc, _ = engine_post(
                        "/api/ps5/rp/pad-link/control", {"id": wid, "on": True}, timeout=15
                    )
                    if rc == 200:
                        _pad_granted[wid] = time.time()
                        log(f"pad {wid} given the controller ({rc})")
                for wid in list(_pad_granted):
                    if wid not in live_ids:
                        _pad_granted.pop(wid, None)
        except Exception as exc:  # never let the approver die
            log(f"pad approver: {exc}")
        time.sleep(4)

def _monitor_live(row: dict) -> None:
    cid = row["id"]
    if owner_busy():
        begin_close(cid, "owner_busy", standby=False)
        return
    if row["close_requested"]:
        begin_close(cid, row["close_reason"] or "released", standby=not owner_busy())
        return
    # Only a solo claim is time-capped; a party room has no clock.
    mode = str(row.get("mode") or ("party" if int(row.get("party", 1) or 0) else "solo"))
    expires_at = int(row.get("expires_at") or 0)
    if mode == "solo" and expires_at and now() >= expires_at:
        begin_close(cid, "timeout_3h", standby=True)
        return

    code, join = engine_get(f"/api/join?console={quote(PS5_HOST)}", timeout=8)
    if code != 200 or not isinstance(join, dict):
        return

    seen = _admitted.setdefault(cid, set())
    waiting = [
        p for p in (join.get("pending") or [])
        if isinstance(p, dict) and p.get("id") is not None and p["id"] not in seen
    ]
    if not _binds_guests(cid):
        # Solo: answer any phone asking for the controller of the pad link.
        code, pad = engine_get(f"/api/ps5/rp/pad-link?console={quote(PS5_HOST)}", timeout=10)
        if code == 200 and isinstance(pad, dict):
            for ask in pad.get("pending") or []:
                pid = ask.get("id") if isinstance(ask, dict) else None
                if pid is None:
                    continue
                rc, rd = engine_post("/api/ps5/rp/pad-link/decide", {"id": pid, "allow": True}, timeout=15)
                add_event(cid, "pad_allow", f"id={pid} code={rc} {str(rd)[:120]}")
    if waiting:
        # Admit at once. Neither mode binds a guest profile now, so there is no
        # pad-binding companion to wait for -- holding a knock for one stranded
        # the guest for the whole claim. Party instead accepts the TV profile
        # picker, where Quick Play is the answer the join page gives.
        _seat_hold.discard(cid)
        for pending in waiting:
            pid = pending.get("id")
            rc, rd = engine_post("/api/join/decide", {"id": pid, "allow": True}, timeout=20)
            add_event(cid, "admit", f"id={pid} code={rc} {str(rd)[:200]}")
            if rc == 200:
                seen.add(pid)
                log(f"claim {cid} admitted guest id={pid}")

    guests = [g for g in (join.get("guests") or []) if isinstance(g, dict)]
    connected = [g for g in guests if g.get("connected")]
    count = len(connected)
    if count != int(row.get("guest_count") or 0):
        update_claim(cid, guest_count=count)
    ts = now()
    for guest in connected:
        key = str(guest.get("name") or "").strip().lower()
        entry = _seat_requests.get(key)
        if not entry or entry.get("done"):
            continue
        if ts - int(entry.get("at") or 0) > SEAT_REQUEST_SECONDS:
            continue
        # A guest on the stream's controller (player 1) is where the party
        # stream seat puts them: moving them to the seat they tapped would
        # take them off the stream's pad and hand them a Quick Play pad again.
        if PARTY_STREAM_SEAT and int(guest.get("player") or 0) == 1:
            entry["done"] = True
            continue
        if int(guest.get("player") or 0) != int(entry["seat"]):
            _seat_guest(cid, guest, int(entry["seat"]))
        else:
            entry["done"] = True
    if connected:
        _stream_down.pop(cid, None)
        fields = {"last_connected_at": ts, "disconnect_at": None}
        if not row.get("first_connected_at"):
            fields["first_connected_at"] = ts
        update_claim(cid, **fields)
        return
    # Nobody is playing. If the console dropped the stream (the guest picked the
    # host profile, the PS5 shut down, the session was killed), the claim must
    # end instead of sitting "live" for the rest of the 3 hours. A party claim
    # gets one capped restart per knock, because the engine ends an idle session
    # after ten minutes and friends arrive in their own time.
    rp_code, rp = engine_get(f"/api/ps5/rp/session?console={quote(PS5_HOST)}", timeout=6)
    playing = bool(isinstance(rp, dict) and (rp.get("playing") or rp_is_active(rp)))
    party = bool(int(row.get("party", 1) or 0))
    if playing:
        _stream_down.pop(cid, None)
    else:
        if party and waiting and _party_restart(cid):
            _stream_down.pop(cid, None)
            return
        since = _stream_down.setdefault(cid, ts)
        if ts - since >= STREAM_DOWN_SECONDS:
            add_event(cid, "stream_down", f"{ts - since}s without a session")
            # Distinguish "the stream dropped" from "the console went away".
            # The engine logs "Server shutting down" when the PS5 itself powers
            # off or enters rest; the console is then unreachable and nothing can
            # be woken from here. Saying so beats a generic session end, and the
            # standby request is pointless against a console that is already off.
            p_code, pwr = engine_get(f"/api/ps5/status?addr={quote(PS5_HOST)}", timeout=8)
            if (p_code == 200 and isinstance(pwr, dict)
                    and str(pwr.get("power") or "") == "unreachable"):
                add_event(cid, "console_off", "unreachable after the stream ended")
                begin_close(
                    cid, "console_off",
                    error="The console shut the stream down and is not reachable — it "
                          "powered off or entered rest mode with its network features off.",
                    standby=False,
                )
                return
            begin_close(cid, "session_ended", standby=True)
            return
    first = row.get("first_connected_at")
    if first:
        if not row.get("disconnect_at"):
            update_claim(cid, disconnect_at=ts)
            add_event(cid, "disconnect", "party room stays open" if party else "grace started")
        elif not party and ts - int(row["disconnect_at"]) >= GRACE_SECONDS:
            begin_close(cid, "disconnect", standby=True)
    elif not party:
        invite_at = row.get("invite_at") or row.get("created_at")
        if invite_at and ts - int(invite_at) >= NO_SHOW_SECONDS:
            begin_close(cid, "no_show", standby=True)


def monitor_loop() -> None:
    while True:
        try:
            row = active_claim()
            if row:
                state = row["state"]
                if state == "live":
                    _monitor_live(row)
                elif state == "starting" and now() - int(row["created_at"]) > 180:
                    msg = "Startup timed out."
                    update_claim(row["id"], error=msg)
                    notify_ops("start_timeout", "Playlink startup timed out", msg)
                    begin_close(row["id"], "fault", msg, standby=True)
                elif state == "closing":
                    age = now() - int(row.get("closing_at") or row["created_at"])
                    with _close_lock:
                        running = row["id"] in _close_started
                    if not running and age >= 5:
                        # The worker is gone (restart mid-close, crashed thread).
                        # Re-run the close so standby still happens; the timeout
                        # below is the last resort, not the normal path.
                        resume_close(
                            row["id"], row.get("close_reason") or "released", True
                        )
                    elif running and age > 240:
                        # A worker that is still alive this long is hung; do not
                        # leave the row active forever.
                        msg = "Cleanup worker timed out."
                        notify_ops("cleanup_timeout", "Playlink cleanup timed out", msg)
                        end_claim(row["id"], "fault", msg, False)
        except Exception as exc:  # noqa: BLE001
            log(f"monitor error: {type(exc).__name__}: {exc}")
        time.sleep(2)


# ── raw WebSocket tunnel ────────────────────────────────────────────────────
def _recv_until(sock: socket.socket, marker: bytes, limit: int = 32768) -> tuple[bytes, bytes]:
    buf = b""
    while marker not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
        if len(buf) > limit:
            break
    head, sep, rest = buf.partition(marker)
    return head + sep, rest


def _pump_client_to_upstream(handler, upstream: socket.socket, closed: threading.Event) -> None:
    try:
        while not closed.is_set():
            data = handler.rfile.read1(65536)
            if not data:
                break
            upstream.sendall(data)
    except Exception:  # noqa: BLE001
        pass
    finally:
        try:
            upstream.shutdown(socket.SHUT_WR)
        except OSError:
            pass


# ── HTTP ────────────────────────────────────────────────────────────────────
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".json": "application/json",
    ".webmanifest": "application/manifest+json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".woff2": "font/woff2",
}


class Handler(BaseHTTPRequestHandler):
    server_version = "Playlink/1.0"
    protocol_version = "HTTP/1.1"
    _body_cache: bytes | None = None

    # ── plumbing ──
    def cookies(self) -> SimpleCookie:
        c = SimpleCookie()
        try:
            c.load(self.headers.get("Cookie", ""))
        except Exception:  # noqa: BLE001
            pass
        return c

    def cookie_value(self, name: str) -> str:
        m = self.cookies().get(name)
        return m.value if m else ""

    def signed_cookie(self, name: str) -> str:
        return self.unsign(self.cookie_value(name))

    def current_sub(self) -> str | None:
        if DEV_USER:
            sub = f"dev:{DEV_USER}"
            upsert_user(sub, "", DEV_USER.title())
            return sub
        return session_sub(self.signed_cookie(COOKIE_NAME))

    def current_user(self) -> dict | None:
        sub = self.current_sub()
        if not sub:
            return None
        row = user_row(sub) or {"sub": sub, "email": "", "display_name": ""}
        row["owner"] = is_owner(sub, row.get("email", ""))
        return row

    def send_json(self, obj, status: int = 200, headers=None) -> None:
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def redirect(self, url: str, headers=None) -> None:
        self.send_response(302)
        self.send_header("Location", url)
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _read_body(self) -> bytes:
        """Read the request body exactly once, always.

        The connection is kept alive (HTTP/1.1). A handler that answers without
        reading the body leaves those bytes in the socket, so the next request
        on that connection is parsed as `<body>GET /api/state HTTP/1.1` and
        Python answers 501 "Unsupported method". That is what put a red
        "Request failed (501)" on screen right after a claim that had succeeded.
        """
        if self._body_cache is not None:
            return self._body_cache
        try:
            length = int(self.headers.get("Content-Length", "0") or 0)
        except (TypeError, ValueError):
            length = 0
        if length <= 0:
            self._body_cache = b""
            return self._body_cache
        if length > 64_000:
            # Too large to buffer. Close the socket afterwards so the unread
            # bytes cannot be mistaken for the next request line.
            self.close_connection = True
            self._body_cache = b""
            return self._body_cache
        try:
            self._body_cache = self.rfile.read(length)
        except Exception:  # noqa: BLE001
            self.close_connection = True
            self._body_cache = b""
        return self._body_cache

    def read_json(self) -> dict:
        try:
            value = json.loads(self._read_body() or b"")
        except Exception:  # noqa: BLE001
            return {}
        return value if isinstance(value, dict) else {}

    def log_message(self, fmt, *args):
        if ACCESS_LOG:
            log("%s - %s" % (self.address_string(), fmt % args))

    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")

    def _check_origin(self) -> bool:
        origin = self.headers.get("Origin", "")
        if not origin:
            return True
        allowed = PUBLIC_ORIGINS | {PUBLIC_BASE, f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"}
        return origin.rstrip("/") in allowed

    def client_ip(self) -> str:
        """The visitor's address: Cloudflare Tunnel header, then proxy headers, then socket."""
        cf = (self.headers.get("CF-Connecting-IP") or "").strip()
        if cf:
            return cf.split(",")[0].strip()
        real = (self.headers.get("X-Real-IP") or "").strip()
        if real:
            return real.split(",")[0].strip()
        xff = (self.headers.get("X-Forwarded-For") or "").strip()
        if xff:
            return xff.split(",")[0].strip()
        return (self.client_address[0] if self.client_address else "") or ""

    def on_home_network(self) -> bool:
        """True when the visitor can reach the PS5 without the TURN relay.

        Arriving from the LAN/tailnet (private source) or sharing this
        deployment's own public egress address (the same home connection
        through the tunnel). The Tailscale-off gate is skipped for them.
        """
        ip = self.client_ip()
        if not ip:
            return False
        if ip in HOME_IP_OVERRIDE:
            return True
        if _ip_is_local(ip):
            return True
        egress = _home_egress_ip()
        return bool(egress and ip == egress)

    # ── cookies ──
    def sign(self, value: str) -> str:
        mac = hmac.new(COOKIE_SECRET.encode(), value.encode(), hashlib.sha256).hexdigest()[:32]
        return f"{value}.{mac}"

    def unsign(self, raw: str) -> str:
        if not raw or "." not in raw:
            return ""
        value, mac = raw.rsplit(".", 1)
        expected = hmac.new(
            COOKIE_SECRET.encode(), value.encode(), hashlib.sha256
        ).hexdigest()[:32]
        return value if hmac.compare_digest(mac, expected) else ""

    def set_cookie(self, name: str, value: str, max_age: int) -> str:
        secure = "; Secure" if COOKIE_SECURE else ""
        return (
            f"{name}={self.sign(value)}; Path=/; Max-Age={max_age}; "
            f"HttpOnly; SameSite=Lax{secure}"
        )

    def clear_cookie(self, name: str) -> str:
        secure = "; Secure" if COOKIE_SECURE else ""
        return f"{name}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax{secure}"

    # ── static ──
    def serve_file(self, target: Path, content_type: str | None = None,
                   cache: str = "no-store", csp: bool = False) -> None:
        try:
            body = target.read_bytes()
        except OSError:
            return self.send_json({"error": "not found"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", content_type or MIME.get(target.suffix, "application/octet-stream"))
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self._security_headers()
        if csp:
            self.send_header(
                "Content-Security-Policy",
                "default-src 'self'; img-src 'self' data:; style-src 'self' "
                "'unsafe-inline'; script-src 'self'; connect-src 'self' "
                f"{WS_ORIGINS}; manifest-src 'self'; base-uri 'none'; "
                "frame-ancestors 'none'",
            )
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_join(self) -> None:
        """Serve the static PS5Upload join page, seeding its guest name from
        the invite's `n` parameter so an OIDC user does not inherit the last
        guest's name (for example a friend's name) from localStorage."""
        name = ""
        try:
            name = (urllib.parse.parse_qs(urlsplit(self.path).query).get("n", [""])[0] or "").strip()[:32]
        except Exception:  # noqa: BLE001
            pass
        try:
            body = JOIN_PAGE.read_bytes() if JOIN_PAGE.is_file() else engine_join_page()
        except Exception as exc:  # noqa: BLE001
            log(f"join page unavailable: {exc}")
            return self.send_json({"error": "join page unavailable"}, 502)
        if name:
            script = (
                "<script>try{localStorage.setItem('ps5upload.join.name',"
                + json.dumps(name).replace("<", "\\u003c")
                + ")}catch(e){}</script>"
            ).encode()
            if b"<head>" in body:
                body = body.replace(b"<head>", b"<head>" + script, 1)
            else:
                body = script + body
        if TURN_CONFIG:
            turn = json.dumps(TURN_CONFIG).replace("<", "\\u003c")
            script = (
                "<script>(()=>{const O=window.RTCPeerConnection;if(!O)return;"
                "const t=" + turn + ";const W=function(c,...a){c=c||{};"
                "const s=Array.isArray(c.iceServers)?c.iceServers.slice():[];"
                "if(!s.some(x=>String((x&&x.urls)||'').includes('turn:')))s.push(t);"
                "c.iceServers=s;return new O(c,...a)};"
                "W.prototype=O.prototype;Object.setPrototypeOf(W,O);"
                "window.RTCPeerConnection=W})();</script>"
            ).encode()
            body = _inject_head(body, script)
        body = _inject_head(body, _tailnet_notice_scripts(self.on_home_network()))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_join_lang(self, name: str) -> None:
        """Proxy the join page's per-language JSON from the engine."""
        if not re.fullmatch(r"[A-Za-z0-9_-]+\.json", name):
            return self.send_json({"error": "not found"}, 404)
        try:
            with urllib.request.urlopen(ENGINE_URL + "/join/lang/" + name, timeout=10) as r:
                body = r.read()
        except Exception:  # noqa: BLE001
            return self.send_json({"error": "not found"}, 404)
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=3600")
        self._security_headers()
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def serve_static(self, rel: str, cache: str = "public, max-age=3600") -> None:
        rel = urllib.parse.unquote(rel).lstrip("/")
        if not rel or ".." in rel.split("/"):
            return self.send_json({"error": "not found"}, 404)
        target = (STATIC_DIR / rel).resolve()
        try:
            target.relative_to(STATIC_DIR.resolve())
        except ValueError:
            return self.send_json({"error": "not found"}, 404)
        if not target.is_file():
            return self.send_json({"error": "not found"}, 404)
        if target.suffix in (".html", ".webmanifest", ".js"):
            # `no-cache` still permits storing, and Safari will happily reuse a
            # stored shell for hours -- that is how a phone showed an old button
            # while the server was already correct. Do not let it store at all.
            cache = "no-store, must-revalidate"
        self.serve_file(target, cache=cache, csp=target.suffix == ".html")

    # ── routes ──
    def do_GET(self):  # noqa: C901
        self._body_cache = None
        if (self.headers.get("Content-Length") or "0") != "0":
            self._read_body()
        path = urlsplit(self.path).path
        if path == "/healthz":
            return self.send_json({"ok": True, "service": "playlink"})
        if path == "/ws":
            # The join page always opens its hub socket at /ws. Relay that to
            # the local engine's join signal instead of the public hub: the
            # public hub cannot traverse CGNAT, while the engine has a
            # Tailscale host candidate and is reachable from the app.
            return self.handle_engine_ws()
        if path == "/ts/api/join/signal":
            return self.handle_engine_ws()
        if path == "/api/pad/ws":
            # The engine's pad page (a phone as the controller) opens this
            # socket on its own origin. Serving the page here makes it a
            # same-origin wss:// again, which an HTTPS page requires.
            # The pad's token rides in the query string; dropping it makes the
            # engine answer 400 for a link that is perfectly valid.
            q = urlsplit(self.path).query
            return self.handle_engine_ws("/api/pad/ws" + (f"?{q}" if q else ""))
        if path in ("/pad", "/pad/"):
            return self.serve_pad()
        if path == "/join":
            return self.redirect("/join/")
        if path == "/join/":
            return self.serve_join()
        if path.startswith("/join/lang/") and path.endswith(".json"):
            return self.serve_join_lang(path[len("/join/lang/"):])
        if path == "/manifest.webmanifest":
            return self.serve_file(STATIC_DIR / "manifest.webmanifest", "application/manifest+json", "no-cache")
        if path == "/sw.js":
            return self.serve_file(STATIC_DIR / "sw.js", "application/javascript; charset=utf-8", "no-cache")
        if path == "/favicon.ico":
            return self.send_json({}, 204)
        if path.startswith("/app-icon/"):
            return self.serve_static(path[len("/"):], "public, max-age=86400")
        if path.startswith("/static/"):
            return self.serve_static(path[len("/static/"):], "no-store, must-revalidate")
        if path == "/login":
            return self.start_login()
        if path in ("/logout", "/signout"):
            return self.sign_out()
        if path == "/auth/callback":
            return self.finish_login()
        if path in ("/", "/index.html"):
            if not self.current_sub():
                # The owner's front door is sign-in first: open the site, get the
                # OIDC hop, land in the UI. Friends use /guest and never sign in.
                return self.redirect("/login")
            return self.serve_file(STATIC_DIR / "index.html", "text/html; charset=utf-8",
                                   "no-store, must-revalidate", csp=True)
        if path in ("/guest", "/guest/"):
            # Nothing is public: friends sign in like the host, then take a pad
            # in the same UI. Kept as a redirect so old links keep working.
            return self.redirect("/")
        if path == "/api/party/status":
            # Handled before the session is resolved, so check it here: the seat
            # map names the holder, and nothing on this app is public any more.
            if not self.current_user():
                return self.send_json({"error": "unauthenticated"}, 401)
            return self.send_json(party_status())
        if path == "/api/state":
            user = self.current_user()
            if not user:
                return self.send_json({"error": "unauthenticated"}, 401)
            claim = active_claim()
            return self.send_json({
                "ok": True,
                "now": now(),
                "server_time": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "me": {"sub": user["sub"], "name": user.get("display_name") or "Player", "owner": bool(user.get("owner"))},
                "owner_name": owner_name(),
                "claim": claim_json(claim, user["sub"]) if claim else None,
                "console": console_summary(),
                "owner_busy": owner_busy(),
                "last_error": get_state("last_error", ""),
                "turn": TURN_CONFIG,
                "on_home": self.on_home_network(),
            })
        self.send_json({"error": "not found"}, 404)

    def do_POST(self):  # noqa: C901
        # Drain the body before any early return: an unread body poisons the
        # next keep-alive request on this connection (see _read_body).
        self._body_cache = None
        self._read_body()
        path = urlsplit(self.path).path
        if not self._check_origin():
            return self.send_json({"error": "bad origin"}, 403)
        user = self.current_user()
        if path == "/api/logout":
            sid = self.signed_cookie(COOKIE_NAME)
            if sid:
                with db() as conn:
                    conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
            return self.send_json({"ok": True}, headers={"Set-Cookie": self.clear_cookie(COOKIE_NAME)})
        if not user:
            return self.send_json({"error": "unauthenticated"}, 401)

        if path == "/api/party/request":
            # Every friend is signed in now, so the name comes from the session:
            # nothing is typed and nothing has to match by hand. The invite is
            # rewritten with that name so the join page is prefilled with it.
            body = self.read_json()
            name = str(user.get("display_name") or user.get("email") or "Player").strip()[:24]
            try:
                seat = int(body.get("seat") or 0)
            except (TypeError, ValueError):
                seat = 0
            if not name:
                return self.send_json({"ok": False, "error": "name_required",
                                       "message": "Type your name first."}, 400)
            if seat not in range(2, MAX_PLAYERS + 2):
                return self.send_json({"ok": False, "error": "bad_seat",
                                       "message": f"No P{seat} on this console."}, 400)
            status = party_status()
            if not status["open"] or not status["invite"]:
                return self.send_json({"ok": False, "error": "no_room",
                                       "message": f"No room is open — ask {owner_name()} to claim the PS5."}, 409)
            # The page hides the join button from the host; this is the same rule
            # where it counts. P1 is the console's own controller, so a host who
            # seats himself as a guest trades his TV pad for a remote one.
            # DEV has exactly one identity (`dev:<DEV_USER>`), so every request
            # there looks like the host's own and the guard would be meaningless.
            holder_row = get_claim(status["claim_id"]) or {}
            if not DEV_USER and holder_row.get("sub") and holder_row.get("sub") == user.get("sub"):
                return self.send_json({"ok": False, "error": "you_are_host",
                                       "message": "You are hosting this room — play on the TV, or end the session."}, 409)
            for entry in status["seats"]:
                if entry["n"] == seat and entry["state"] == "taken":
                    return self.send_json({"ok": False, "error": "seat_taken",
                                           "message": f"P{seat} is taken."}, 409)
            _seat_requests[name.lower()] = {"seat": seat, "at": now(), "done": False}
            add_event(status["claim_id"], "seat_request", f"{name} -> P{seat}")
            log(f"seat request: {name} -> P{seat}")
            # Prefill the guest name on the join page so the seat matches without
            # the friend retyping anything.
            return self.send_json({"ok": True, "seat": seat, "name": name,
                                   "url": rewrite_invite(status["invite"], name)})

        if path == "/api/claim":
            body = self.read_json()
            mode = str(body.get("mode") or "").strip().lower()
            party = bool(body.get("party", True)) if mode not in ("solo", "party") else (mode == "party")
            if owner_busy():
                return self.send_json({"error": "owner_busy", "message": f"{owner_name()} is using the PS5."}, 409)
            existing = active_claim()
            if existing:
                return self.send_json({"error": "in_use", "message": "The PS5 is busy."}, 409)
            snap = console_summary()
            if snap["state"] in ("busy", "owner_busy"):
                return self.send_json({"error": "busy", "message": snap["detail"]}, 409)
            if snap["state"] == "fault":
                return self.send_json({"error": "engine_unreachable", "message": snap["detail"]}, 503)
            holder = user.get("display_name") or "Player"
            claim = create_claim(user["sub"], holder, party=party, mode=mode or None)
            if not claim:
                return self.send_json({"error": "in_use", "message": "Someone else just claimed the PS5."}, 409)
            set_state("last_error", "")
            threading.Thread(target=start_claim, args=(claim["id"],), daemon=True).start()
            return self.send_json({"ok": True, "claim": claim_json(claim, user["sub"])})

        if path == "/api/release":
            claim = active_claim()
            if not claim:
                return self.send_json({"ok": True, "claim": None})
            if claim["sub"] != user["sub"] and not user.get("owner"):
                return self.send_json({"error": "forbidden"}, 403)
            reason = "released" if claim["sub"] == user["sub"] else "owner_cancel"
            begin_close(claim["id"], reason, standby=not owner_busy())
            return self.send_json({"ok": True})

        if path == "/api/owner-busy":
            if not user.get("owner"):
                return self.send_json({"error": "owner only"}, 403)
            body = self.read_json()
            busy = bool(body.get("busy"))
            set_state("owner_busy", "1" if busy else "0")
            if busy:
                claim = active_claim()
                if claim:
                    begin_close(claim["id"], "owner_busy", standby=False)
            return self.send_json({"ok": True, "owner_busy": busy})

        self.send_json({"error": "not found"}, 404)

    # ── auth flow ──
    def sign_out(self):
        """Clear this app's session, then end the IdP session too.

        Signing out has to drop the browser's IdP session as well: bouncing to
        /login (or leaving the Pocket ID cookie alive) signed the same person
        straight back in, which made the Sign out button look dead. Pocket ID's
        /logout needs the browser's own IdP cookie so it can confirm, so the
        redirect has to happen in the browser. With no issuer configured (dev),
        fall back to a plain Signed out page.
        """
        sid = self.signed_cookie(COOKIE_NAME)
        if sid:
            with db() as conn:
                conn.execute("DELETE FROM sessions WHERE id=?", (sid,))
        if OIDC_ISSUER:
            return self.redirect(
                f"{OIDC_ISSUER}/logout",
                headers={"Set-Cookie": self.clear_cookie(COOKIE_NAME)},
            )
        body = brand_page(
            "Signed out",
            "This browser is out of Playlink.",
            "<a class=\"primary\" href=\"/\">Continue</a>",
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Set-Cookie", self.clear_cookie(COOKIE_NAME))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def start_login(self):
        if DEV_USER or self.current_sub():
            return self.redirect("/")
        try:
            d = discover()
        except Exception as exc:  # noqa: BLE001
            log(f"oidc discovery failed: {type(exc).__name__}")
            return self.fail("The identity provider is unreachable. Try again shortly.")
        verifier = b64url(secrets.token_bytes(48))
        challenge = b64url(hashlib.sha256(verifier.encode()).digest())
        state = b64url(secrets.token_bytes(16))
        params = {
            "response_type": "code",
            "client_id": OIDC_CLIENT_ID,
            "redirect_uri": OIDC_REDIRECT_URI,
            "scope": "openid profile email groups",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        url = d["authorization_endpoint"] + "?" + urllib.parse.urlencode(params)
        query = urllib.parse.parse_qs(urlsplit(self.path).query)
        if (query.get("prompt") or [""])[0].strip().lower() == "login":
            # The IdP holds its own session, so a bare /login signs the same
            # person straight back in. prompt=login makes it ask who you are,
            # which is the only way to test the friend experience on one laptop.
            url += "&" + urllib.parse.urlencode({"prompt": "login"})
        mode = (query.get("mode") or [""])[0].strip().lower()
        self.send_response(302)
        self.send_header("Location", url)
        self.send_header("Set-Cookie", self.set_cookie("pl_state", state, 600))
        self.send_header("Set-Cookie", self.set_cookie("pl_verifier", verifier, 600))
        if mode in ("solo", "party"):
            # Remember what the visitor pressed on the landing page, so the claim
            # starts by itself when they come back instead of asking again.
            self.send_header("Set-Cookie", self.set_cookie("pl_mode", mode, 900))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def finish_login(self):
        qs = urllib.parse.parse_qs(urlsplit(self.path).query)
        code = (qs.get("code") or [""])[0]
        state = (qs.get("state") or [""])[0]
        want_state = self.signed_cookie("pl_state")
        verifier = self.signed_cookie("pl_verifier")
        if not code or not state or state != want_state or not verifier:
            return self.fail("Login expired or was tampered with. Please try again.")
        try:
            d = discover()
            tok = http_post_form(d["token_endpoint"], {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": OIDC_REDIRECT_URI,
                "client_id": OIDC_CLIENT_ID,
                "client_secret": OIDC_CLIENT_SECRET,
                "code_verifier": verifier,
            })
        except Exception as exc:  # noqa: BLE001
            log(f"token exchange failed: {type(exc).__name__}")
            return self.fail("Could not complete sign-in. Please try again.")
        claims = jwt_claims(tok.get("id_token", ""))
        sub = claims.get("sub") or ""
        if not sub:
            return self.fail("The identity provider returned no subject.")
        groups = claims.get("groups")
        if groups is None:
            try:
                ui = http_get_json(d["userinfo_endpoint"], tok.get("access_token", ""))
                groups = ui.get("groups")
                claims = {**ui, **claims}
            except Exception as exc:  # noqa: BLE001
                log(f"userinfo lookup failed: {type(exc).__name__}")
        groups = groups or []
        if isinstance(groups, str):
            groups = [groups]
        if REQUIRED_GROUPS and not (set(REQUIRED_GROUPS) & set(groups)):
            log(f"denied {sub}: groups={groups} allowed={REQUIRED_GROUPS}")
            return self.fail("This account is not in the PS5 players group.")
        upsert_user(
            sub,
            claims.get("email", ""),
            claims.get("name") or claims.get("preferred_username", ""),
        )
        sid = create_session(sub)
        mode = (self.signed_cookie("pl_mode") or "").strip().lower()
        target = f"/?claim={mode}" if mode in ("solo", "party") else "/"
        self.send_response(302)
        self.send_header("Location", target)
        self.send_header("Set-Cookie", self.set_cookie(COOKIE_NAME, sid, SESSION_DAYS * 86400))
        self.send_header("Set-Cookie", self.clear_cookie("pl_state"))
        self.send_header("Set-Cookie", self.clear_cookie("pl_verifier"))
        self.send_header("Set-Cookie", self.clear_cookie("pl_mode"))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def fail(self, message: str):
        body = brand_page(
            "Access problem",
            message,
            "<a class=\"primary\" href=\"/login\">Try again</a>",
        )
        self.send_response(403)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ── engine signal tunnel ──
    def serve_pad(self):
        """The engine's pad page, served from this origin.

        It connects to /api/pad/ws on location.host, so it has to come from
        this app's public HTTPS origin for the socket to be wss:// and for the
        phone to reach the engine through this relay."""
        try:
            with urllib.request.urlopen(ENGINE_URL.rstrip("/") + "/pad", timeout=20) as r:
                body = r.read()
        except Exception as exc:
            log(f"pad page fetch failed: {exc}")
            return self.send_json({"error": "pad page unavailable"}, 502)
        body = _inject_head(body, _tailnet_notice_scripts(self.on_home_network()))
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def handle_engine_ws(self, upstream_path: str = "/api/join/signal"):
        """Relay a page's socket to the local engine.

        The join page is served over HTTPS from this app's public origin. Its
        Tailscale invite field points at this route instead of the engine's plain
        http://100.x URL. The engine only accepts loopback Host/Origin, so the
        relay connects to 127.0.0.1 and sets both to the engine's loopback
        address; the browser only ever sees a same-origin wss:// socket.
        """
        if self.headers.get("Upgrade", "").lower() != "websocket":
            return self.send_json({"error": "websocket upgrade required"}, 400)
        key = self.headers.get("Sec-WebSocket-Key", "")
        if not key:
            return self.send_json({"error": "missing websocket key"}, 400)
        upstream = None
        headers_sent = False
        try:
            ep = urlsplit(ENGINE_URL)
            host = ep.hostname or "127.0.0.1"
            port = ep.port or (443 if ep.scheme == "https" else 80)
            netloc = ep.netloc or f"{host}:{port}"
            raw = socket.create_connection((host, port), timeout=20)
            upstream = raw
            upstream.settimeout(300)
            request = (
                f"GET {upstream_path} HTTP/1.1\r\n"
                f"Host: {netloc}\r\n"
                f"Upgrade: websocket\r\n"
                f"Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                f"Sec-WebSocket-Version: 13\r\n"
                f"Origin: http://{netloc}\r\n"
                f"User-Agent: Mozilla/5.0 Playlink/1.0\r\n"
                f"\r\n"
            ).encode()
            upstream.sendall(request)
            head, leftover = _recv_until(upstream, b"\r\n\r\n")
            status_line = head.split(b"\r\n", 1)[0].decode(errors="replace")
            if " 101 " not in status_line:
                log(f"engine signal handshake failed: {status_line[:120]}")
                return self.send_json({"error": "engine refused websocket"}, 502)
            accept = base64.b64encode(
                hashlib.sha1(
                    (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()
                ).digest()
            ).decode()
            self.send_response_only(101)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.send_header("Sec-WebSocket-Accept", accept)
            self.end_headers()
            self.wfile.flush()
            headers_sent = True
            if leftover:
                self.wfile.write(leftover)
                self.wfile.flush()
            closed = threading.Event()
            threading.Thread(
                target=_pump_client_to_upstream,
                args=(self, upstream, closed),
                daemon=True,
            ).start()
            log("engine signal tunnel open")
            try:
                while True:
                    data = upstream.recv(65536)
                    if not data:
                        break
                    self.wfile.write(data)
                    self.wfile.flush()
            except (OSError, ConnectionResetError):
                pass
            finally:
                closed.set()
                try:
                    self.connection.shutdown(socket.SHUT_RD)
                except OSError:
                    pass
        except Exception as exc:  # noqa: BLE001
            log(f"engine signal tunnel error: {type(exc).__name__}: {exc}")
            if not headers_sent:
                try:
                    self.send_json({"error": "engine signal unavailable"}, 502)
                except Exception:  # noqa: BLE001
                    pass
        finally:
            if upstream is not None:
                try:
                    upstream.close()
                except OSError:
                    pass
            self.close_connection = True


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main() -> int:
    if not DEV_USER:
        missing = [name for name, value in {
            "OIDC_ISSUER": OIDC_ISSUER,
            "OIDC_CLIENT_ID": OIDC_CLIENT_ID,
            "OIDC_CLIENT_SECRET": OIDC_CLIENT_SECRET,
            "OIDC_REDIRECT_URI": OIDC_REDIRECT_URI,
            "COOKIE_SECRET": COOKIE_SECRET,
        }.items() if not value]
        if missing:
            log("missing required env: " + ", ".join(missing))
            return 1
        if len(COOKIE_SECRET) < 32:
            log("COOKIE_SECRET must be at least 32 characters")
            return 1
    init_db()
    if not JOIN_PAGE.is_file():
        try:
            log(f"join page loaded from engine ({len(engine_join_page())} bytes)")
        except Exception as exc:  # noqa: BLE001
            log(f"join page not loaded yet (engine unavailable?): {exc}")
    threading.Thread(target=monitor_loop, daemon=True).start()
    if not HOME_IP_OVERRIDE:
        threading.Thread(target=_home_egress_loop, daemon=True).start()
    log(
        f"listening on 0.0.0.0:{PORT} engine={ENGINE_URL} console={PS5_HOST} "
        f"public={PUBLIC_BASE} dev_user={'yes' if DEV_USER else 'no'} "
        f"group={REQUIRED_GROUP or '(any)'}"
    )
    threading.Thread(target=_pad_approver, daemon=True).start()
    Server(("0.0.0.0", PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
