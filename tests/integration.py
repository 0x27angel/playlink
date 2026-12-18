#!/usr/bin/env python3
"""End-to-end Playlink state-machine test against tests/fake_engine.py."""
from __future__ import annotations

import json
import http.client
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
APP_PORT = 18097  # free test port (8097 belongs to Playhub since 2026-12-17)
ENGINE = "http://127.0.0.1:19199"
DB = Path("/tmp/playlink-integration.db")


class LedgerCapture(BaseHTTPRequestHandler):
    """Minimal Playhub double: records POST /api/ingest/claim bodies."""

    posts: list = []

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}
        if self.path == "/api/ingest/claim":
            LedgerCapture.posts.append(body)
        raw = b'{"ok":true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, format, *args):  # noqa: A002
        pass


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def req(method: str, path: str, body=None, base=APP_PORT, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    hdrs = {"Content-Type": "application/json"}
    if headers:
        hdrs.update(headers)
    request = urllib.request.Request(
        f"http://127.0.0.1:{base}{path}", data=data, method=method,
        headers=hdrs,
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw) if raw else {}
        except Exception:
            return exc.code, {"raw": raw.decode(errors="replace")}


def wait(predicate, timeout: float, label: str):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            last = predicate()
        except Exception as exc:  # startup races, transient connection refusals
            last = None
        if last:
            return last
        time.sleep(0.35)
    raise AssertionError(f"timed out waiting for {label}; last={last}")


def get_text(path: str, base=APP_PORT, headers=None):
    request = urllib.request.Request(f"http://127.0.0.1:{base}{path}", headers=headers or {})
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status, response.read().decode("utf-8", "replace")


def state():
    code, data = req("GET", "/api/state")
    assert code == 200, (code, data)
    return data


def main() -> int:
    DB.unlink(missing_ok=True)
    fake = subprocess.Popen([PY, str(ROOT / "tests" / "fake_engine.py")],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    ledger = ThreadingHTTPServer(("127.0.0.1", 0), LedgerCapture)
    threading.Thread(target=ledger.serve_forever, daemon=True).start()
    env = os.environ.copy()
    env.update({
        "DEV_USER": "alice",
        "OIDC_ISSUER": "https://id.example.test",
        "PORT": str(APP_PORT),
        "DB_PATH": str(DB),
        "ENGINE_URL": ENGINE,
        "PS5_HOST": "192.0.2.10",
        "PLAYHUB_URL": f"http://127.0.0.1:{ledger.server_address[1]}",
        "PLAYLINK_PROFILE_MAP": json.dumps({"alice": "Alice"}),
        "PUBLIC_BASE": f"http://127.0.0.1:{APP_PORT}",
        "HUB_PUBLIC_HOST": f"127.0.0.1:{APP_PORT}",
        "PLAYLINK_HOME_IP": "203.0.113.50",
        "COOKIE_SECURE": "0",
        "CLAIM_SECONDS": "120",
        "NO_SHOW_SECONDS": "60",
        "GRACE_SECONDS": "6",
        "STREAM_DOWN_SECONDS": "2",
        "SEAT_READY_SECONDS": "3",
        "STANDBY_SETTLE_SECONDS": "1",
        "PLAYLINK_WAKE_TIMEOUT": "1",
        "PLAYLINK_WAKE_SLOW_WAIT": "10",
        "PLAYLINK_TURN_URL": "turn:relay.test:9444?transport=tcp",
        "PLAYLINK_TURN_USER": "u",
        "PLAYLINK_TURN_PASS": "p",
    })
    app = subprocess.Popen([PY, "-u", str(ROOT / "app.py")], cwd=str(ROOT), env=env,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        wait(lambda: req("GET", "/healthz")[0] == 200, 10, "app health")
        s = state()
        assert s["console"]["state"] == "asleep", s
        assert s["claim"] is None, s

        # The join page comes from the engine (GET /join) with the guest name injected.
        code, join_page = get_text("/join/?n=Alice")
        assert code == 200 and "fake join page" in join_page, join_page[:120]
        assert "ps5upload.join.name" in join_page and '"Alice"' in join_page, join_page[:240]
        code, lang_page = get_text("/join/lang/fr.json")
        assert code == 200 and "bonjour" in lang_page, lang_page[:120]
        print("PASS join page fetched from the engine + name injected + lang proxied")

        # Tailscale-off gate contract: TURN config on state, notice script +
        # config injected into the engine-served pages, main-page card markup,
        # and CSP still closed to the app origin only.
        assert s["turn"] == {
            "urls": "turn:relay.test:9444?transport=tcp",
            "username": "u",
            "credential": "p",
        }, s.get("turn")
        assert "window.__playlinkTurn=" in join_page and "/static/tailnet.js" in join_page, join_page[:300]
        code, pad_page = get_text("/pad")
        assert code == 200 and "fake pad page" in pad_page, pad_page[:120]
        assert "window.__playlinkTurn=" in pad_page and "/static/tailnet.js" in pad_page, pad_page[:300]
        with urllib.request.urlopen(f"http://127.0.0.1:{APP_PORT}/", timeout=10) as response:
            index_page = response.read().decode("utf-8", "replace")
            index_csp = response.headers.get("Content-Security-Policy", "")
        assert 'id="tailnet-card"' in index_page and 'id="tailnet-continue"' in index_page, index_page[:240]
        assert 'id="tailnet-actions"' in index_page and 'id="tailnet-sub"' in index_page, index_page[:240]
        assert "/static/tailnet.js" in index_page, index_page[:240]
        assert "connect-src 'self'" in index_csp and "ts.net" not in index_csp, index_csp
        code, probe_js = get_text("/static/tailnet.js")
        assert code == 200 and "PlaylinkTailnet" in probe_js, probe_js[:120]
        print("PASS tailscale-off notice: state.turn + join/pad injection + main card + CSP untouched")

        # On the home network: same home egress IP, or LAN/tailnet source, skip
        # the gate (state.on_home + injected marker); a remote visitor does not.
        code, home = req("GET", "/api/state", headers={"CF-Connecting-IP": "203.0.113.50"})
        assert code == 200 and home.get("on_home") is True, (code, home.get("on_home"))
        code, remote = req("GET", "/api/state", headers={"CF-Connecting-IP": "198.51.100.7"})
        assert code == 200 and remote.get("on_home") is False, (code, remote.get("on_home"))
        code, tail = req("GET", "/api/state", headers={"X-Forwarded-For": "100.64.0.9"})
        assert code == 200 and tail.get("on_home") is True, (code, tail.get("on_home"))
        code, join_home = get_text("/join/?n=Alice", headers={"CF-Connecting-IP": "203.0.113.50"})
        assert "window.__playlinkOnHome=true" in join_home, join_home[:200]
        code, join_remote = get_text("/join/?n=Alice", headers={"CF-Connecting-IP": "198.51.100.7"})
        assert "window.__playlinkOnHome" not in join_remote, join_remote[:200]
        code, pad_remote = get_text("/pad", headers={"CF-Connecting-IP": "198.51.100.7"})
        assert "window.__playlinkOnHome" not in pad_remote, pad_remote[:200]
        code, pad_home = get_text("/pad", headers={"CF-Connecting-IP": "203.0.113.50"})
        assert "window.__playlinkOnHome=true" in pad_home, pad_home[:200]
        print("PASS on_home: home egress + tailnet skip the gate, remote keeps it")

        # Sign out drops our session and hands off to the IdP logout by default.
        conn = http.client.HTTPConnection("127.0.0.1", APP_PORT, timeout=10)
        conn.request("GET", "/logout")
        resp = conn.getresponse(); resp.read()
        assert resp.status == 302, resp.status
        assert resp.getheader("Location") == "https://id.example.test/logout", resp.getheader("Location")
        assert "pl_session=" in (resp.getheader("Set-Cookie") or ""), resp.getheader("Set-Cookie")
        conn.close()
        print("PASS sign out clears the session and redirects to OIDC_ISSUER/logout")

        # Owner busy toggle.
        code, _ = req("POST", "/api/owner-busy", {"busy": True})
        assert code == 200, code
        assert state()["console"]["state"] == "owner_busy"
        code, _ = req("POST", "/api/owner-busy", {"busy": False})
        assert code == 200, code

        # Claim -> starting -> live, auto-admit, invite rewrite.
        code, _ = req("POST", "/api/claim", {})
        assert code == 200, code
        live = wait(lambda: state()["claim"] if (state().get("claim") or {}).get("state") == "live" else None, 20, "live")
        assert live["mine"] is True, live
        from urllib.parse import parse_qs, urlsplit
        invite_parts = urlsplit(live["invite"])
        assert invite_parts.path == "/join/", live["invite"]
        assert parse_qs(invite_parts.query).get("n") == ["Alice"], invite_parts.query
        frag = parse_qs(invite_parts.fragment)
        assert frag.get("hub", [""])[0] == f"127.0.0.1:{APP_PORT}", frag
        # Play together (party) has no time cap: no expiry, no countdown.
        assert live["mode"] == "party", live
        assert live["expires_at"] == 0, live
        assert live["remaining_s"] is None, live
        connected = wait(lambda: state()["claim"] if state()["claim"]["guest_connected"] else None, 12, "guest connected")
        assert connected["mine"] is True, connected

        code, calls = req("GET", "/_calls", base=19199)
        assert code == 200
        paths = [c["path"] for c in calls["calls"]]
        assert "/api/join/decide" in paths, paths
        settings_calls = [c for c in calls["calls"] if c["path"] == "/api/join/settings"]
        assert settings_calls, paths
        seats = settings_calls[-1]["body"].get("guest_profiles")
        # Party binds no guest profile: the host holds Player 1 on the console
        # and a claim must never depend on which account the TV was left in.
        assert seats == [], seats
        assert settings_calls[-1]["body"].get("stream_seat") is False, settings_calls[-1]["body"]

        # Explicit release: close, stop, standby.
        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 15, "release cleanup")
        final = wait(lambda: state() if state()["console"]["state"] == "asleep" else None, 6, "console asleep after release")
        assert final["claim"] is None, final
        code, calls = req("GET", "/_calls", base=19199)
        assert code == 200
        paths = [c["path"] for c in calls["calls"]]
        for needed in ("/api/join/close", "/api/ps5/rp/stop", "/api/ps5/power/control"):
            assert needed in paths, (needed, paths)
        print("PASS explicit release + standby")

        # Unexpected disconnect on a SOLO claim: after the guest is connected,
        # drop it and wait for the grace to expire; cleanup must run. A party
        # claim deliberately does not close here — that is the next case.
        code, _ = req("POST", "/api/claim", {"party": False})
        assert code == 200, code
        wait(lambda: state()["claim"] if (state().get("claim") or {}).get("state") == "live" else None, 20, "live 2")
        wait(lambda: state()["claim"]["guest_connected"], 12, "guest connected 2")
        code, _ = req("GET", "/_disconnect", base=19199)
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 15, "disconnect cleanup")
        final = wait(lambda: state() if state()["console"]["state"] == "asleep" else None, 6, "console asleep after disconnect")
        assert final["claim"] is None, final
        print("PASS disconnect grace + standby (solo)")

        # A party claim survives the guest leaving: no grace close, no no-show
        # close. The room must still be live well past GRACE_SECONDS (6 s here).
        req("POST", "/_set_processes", {"processes": [
            {"kind": "app", "title_id": "PPSA02100", "name": "Stray",
             "memory_mib": 4096}]}, base=19199)
        code, _ = req("POST", "/api/claim", {})
        assert code == 200, code
        wait(lambda: state()["claim"] if (state().get("claim") or {}).get("state") == "live" else None, 20, "live party")
        assert state()["claim"]["party"] is True, state()["claim"]
        party_cid = state()["claim"]["id"]
        wait(lambda: state()["claim"].get("title_id") == "PPSA02100", 12, "claim title_id")
        wait(lambda: state()["claim"]["guest_connected"], 12, "party guest connected")
        code, _ = req("GET", "/_disconnect", base=19199)
        assert code == 200, code
        time.sleep(9)  # 1.5x GRACE_SECONDS
        claim = state().get("claim")
        assert claim and claim["state"] == "live", claim
        print("PASS party claim survives the guest leaving")

        # The cap is solo-only: force this party claim's expiry into the past
        # and it must stay live across monitor ticks (the old code closed it
        # with timeout_3h here).
        with sqlite3.connect(DB) as conn:
            conn.execute("UPDATE claims SET expires_at=? WHERE active=1", (int(time.time()) - 5,))
        time.sleep(5)  # two monitor ticks
        claim = state().get("claim")
        assert claim and claim["state"] == "live", claim
        assert claim["expires_at"] == 0 and claim["remaining_s"] is None, claim
        print("PASS party claim ignores the expiry clock")

        # Public room status: friends see free pads without an account, and the
        # seat request hands back the same invite (never a rotated key).
        code, st = req("GET", "/api/party/status")
        assert code == 200, (code, st)
        assert st["open"] is True and st["invite"], st
        # MAX_PLAYERS counts guests: P1 is the TV, so three guests are P2-P4.
        assert [s["n"] for s in st["seats"]] == [1, 2, 3, 4], st["seats"]
        code, ask = req("POST", "/api/party/request", {"name": "Guest", "seat": 3})
        assert code == 200, (code, ask)
        assert ask["url"] == st["invite"], (ask, st["invite"])
        code, again = req("GET", "/api/party/status")
        assert again["invite"] == st["invite"], "invite key rotated on its own"
        print("PASS public status + seat request (no rotation)")

        # The engine lets an idle session go; a knock must bring the room back
        # instead of closing the claim, and the restart is capped.
        code, _ = req("POST", "/_server_shutdown", {}, base=19199)  # rp off, room closed
        assert code == 200, code
        code, _ = req("POST", "/_request_join", {"id": 21}, base=19199)
        assert code == 200, code
        wait(lambda: len([c for c in req("GET", "/_calls", base=19199)[1]["calls"]
                          if c["path"] == "/api/ps5/rp/start"]) >= 2, 20, "party restart")
        claim = state().get("claim")
        assert claim and claim["state"] == "live", claim
        print("PASS party restart on knock")

        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 25, "party release cleanup")
        print("PASS party release cleanup")

        # The ledger wire: claim open + close reached Playhub, keyed by claim id,
        # carrying the holder's Pocket ID sub, the party flag and the game title.
        posts = [p for p in LedgerCapture.posts if p.get("claim_id") == party_cid]
        opens = [p for p in posts if "ended_at" not in p]
        closes = [p for p in posts if "ended_at" in p]
        assert opens and closes, posts
        assert opens[0]["holder_sub"] == "dev:alice", opens[0]
        assert (opens[0]["party"], opens[0]["mode"]) == (1, "party"), opens[0]
        assert opens[-1].get("title_id") == "PPSA02100", opens
        assert closes[-1]["ended_at"] >= opens[0]["started_at"], closes[-1]
        print("PASS ledger wire: claim open + close posted to Playhub")

        # SOLO claim: same join room as party, with the stream seat offered.
        # The stream runs as the claimant's OWN profile and the joining guest
        # takes the stream's controller (Player 1). The join page's video
        # track is why solo uses the room now — the old pad link drew the
        # picture from WebSocket frames (jittery). Running as the engine's
        # chosen second user would seat the guest on a pad their account does
        # not own — the game launches under the other user and controls go dead.
        solo_t0 = time.time()
        code, _ = req("POST", "/api/claim", {"mode": "solo"})
        assert code == 200, code
        wait(lambda: state()["claim"] if (state().get("claim") or {}).get("state") == "live" else None, 20, "live solo")
        solo = state()["claim"]
        assert solo["mode"] == "solo", solo
        assert solo["party"] is False, solo
        # Solo keeps the CLAIM_SECONDS cap (120 s in this test harness).
        assert solo["expires_at"] - solo["created_at"] == 120, solo
        assert solo["remaining_s"] > 0, solo
        calls = req("GET", "/_calls", base=19199)[1]["calls"]
        starts = [c for c in calls if c["path"] == "/api/ps5/rp/start"]
        body = (starts[-1].get("body") or {}) if starts else {}
        assert body.get("user") == "Alice", body
        # No pad link is minted any more; the room is opened with stream_seat on
        # and the invite is the play link.
        assert not any(c["path"] == "/api/ps5/rp/pad-link/internet" for c in calls), "pad link minted"
        settings = [c for c in calls if c["path"] == "/api/join/settings" and c.get("ts", 0) >= solo_t0]
        assert settings and (settings[-1].get("body") or {}).get("stream_seat") is True, settings[-1:]
        assert any(c["path"] == "/api/join/open" and c.get("ts", 0) >= solo_t0 for c in calls), "no join/open"
        assert any(c["path"] == "/api/join/invite" and c.get("ts", 0) >= solo_t0 for c in calls), "no invite"
        assert any(c["path"] == "/api/ps5/rp/picture"
                   and (c.get("body") or {}).get("on") is False
                   and c.get("ts", 0) >= solo_t0 for c in calls), "picture off not asked"
        invite = solo.get("invite") or ""
        assert "/join/" in invite, invite
        assert solo.get("pad_url") in ("", None), solo.get("pad_url")
        print("PASS solo runs as the player's own profile on the stream's controller")

        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 25, "solo release cleanup")
        print("PASS solo release cleanup")

        # A slow boot (wake-login longer than its timeout) must still land the
        # claim: wait for DDP to answer, then ask for the sign-in again.
        code, _ = req("POST", "/_set_delay", {"wake": 2.0}, base=19199)
        assert code == 200, code
        code, _ = req("POST", "/api/claim", {"mode": "solo"})
        assert code == 200, code
        wait(lambda: state()["claim"] if (state().get("claim") or {}).get("state") == "live" else None, 40, "live slow wake")
        slow_calls = req("GET", "/_calls", base=19199)[1]["calls"]
        wake_calls = [c for c in slow_calls if c["path"] == "/api/ps5/power/wake-login"]
        assert len(wake_calls) >= 2, wake_calls[-4:]
        print("PASS slow wake-login timeout still lands the claim live")
        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 25, "slow wake release cleanup")
        code, _ = req("POST", "/_set_delay", {"wake": 0}, base=19199)
        assert code == 200, code

        # Release during wake/start must not send a power command into the
        # in-flight wake. This is the race that left the console in repair mode.
        code, calls = req("GET", "/_calls", base=19199)
        assert code == 200
        before = [c for c in calls["calls"]
                  if c["path"] == "/api/ps5/power/control" and (c.get("body") or {}).get("action") == "standby"]
        code, _ = req("POST", "/_set_delay", {"wake": 1.5}, base=19199)
        assert code == 200, code
        code, _ = req("POST", "/api/claim", {})
        assert code == 200, code
        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 20, "race release cleanup")
        code, calls = req("GET", "/_calls", base=19199)
        after = [c for c in calls["calls"]
                 if c["path"] == "/api/ps5/power/control" and (c.get("body") or {}).get("action") == "standby"]
        assert len(after) == len(before), (len(before), len(after), calls["calls"][-12:])
        print("PASS no standby while wake/start is in flight")

        # A PS5 shut down by the guest picking the host profile must not get a
        # second power command; Playlink only closes the room/stream.
        code, _ = req("POST", "/api/claim", {})
        assert code == 200, code
        wait(lambda: state()["claim"] if (state().get("claim") or {}).get("state") == "live" else None, 20, "live 3")
        code, _ = req("POST", "/_server_shutdown", {}, base=19199)
        assert code == 200, code
        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 20, "server shutdown cleanup")
        code, calls = req("GET", "/_calls", base=19199)
        after = [c for c in calls["calls"]
                 if c["path"] == "/api/ps5/power/control" and (c.get("body") or {}).get("action") == "standby"]
        assert len(after) == len(before), (len(before), len(after), calls["calls"][-12:])
        print("PASS no standby after PS5-initiated shutdown")

        # ── keep-alive: an answer that never read the POST body must not poison
        # the next request on the same connection. That bug put a red
        # "Request failed (501)" on screen after a claim that had succeeded.
        conn = http.client.HTTPConnection("127.0.0.1", APP_PORT, timeout=10)
        conn.request("POST", "/nope", body='{"x":1}',
                     headers={"Content-Type": "application/json"})
        r1 = conn.getresponse()
        r1.read()
        assert r1.status == 404, r1.status
        conn.request("GET", "/api/state")
        r2 = conn.getresponse()
        r2.read()
        assert r2.status == 200, r2.status
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", APP_PORT, timeout=10)
        conn.request("POST", "/api/claim", body="{}",
                     headers={"Content-Type": "application/json"})
        r1 = conn.getresponse()
        r1.read()
        assert r1.status == 200, r1.status
        conn.request("GET", "/api/state")
        r2 = conn.getresponse()
        body2 = r2.read()
        assert r2.status == 200, (r2.status, body2[:200])
        conn.close()
        wait(lambda: (state().get("claim") or {}).get("state") == "live", 20, "live 4")
        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 20, "keep-alive claim cleanup")
        print("PASS claim + state on one keep-alive connection (no 501)")

        # ── party binds no guest profile, so the seat-companion gate is gone: the
        # room opens and a knock is admitted even while the helper reports the
        # companion as starting. P1 is the TV's own controller and never joinable.
        code, _ = req("POST", "/_set_companion", {"state": "starting"}, base=19199)
        assert code == 200, code
        # Keep the invite from fabricating a guest: the seat map must open with
        # P2 free and only the explicit knock (id 8) below may take it.
        code, _ = req("POST", "/_no_guest", {"on": True}, base=19199)
        assert code == 200, code
        code, _ = req("POST", "/api/claim", {})
        assert code == 200, code
        wait(lambda: (state().get("claim") or {}).get("state") == "live", 25,
             "party live without a companion")
        code, calls = req("GET", "/_calls", base=19199)
        assert code == 200
        settings_calls = [c for c in calls["calls"] if c["path"] == "/api/join/settings"]
        assert settings_calls, "no join/settings"
        assert settings_calls[-1]["body"].get("guest_profiles") == [], settings_calls[-1]

        code, status = req("GET", "/api/party/status")
        assert code == 200, code
        assert status["seats"][0] == {"n": 1, "state": "taken", "who": "TV"}, status["seats"][0]
        assert status["seats"][1]["state"] == "free", status["seats"][1]

        code, _ = req("POST", "/_request_join", {"id": 8}, base=19199)
        assert code == 200, code

        def admitted_8():
            code, calls = req("GET", "/_calls", base=19199)
            assert code == 200
            return any(c["path"] == "/api/join/decide"
                       and (c.get("body") or {}).get("id") == 8 for c in calls["calls"])

        wait(admitted_8, 10, "knock admitted while the companion was starting")
        print("PASS party binds nothing, admits at once, and P1 is the TV")
        code, _ = req("POST", "/_no_guest", {"on": False}, base=19199)
        assert code == 200, code
        code, _ = req("POST", "/api/release", {})
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 20, "party release")

        # ── a live claim whose stream the console dropped must end itself
        # instead of reserving the console for the rest of the 3 hours.
        code, _ = req("POST", "/_no_guest", {"on": True}, base=19199)
        assert code == 200, code
        code, calls = req("GET", "/_calls", base=19199)
        assert code == 200
        standby_before = len([
            c for c in calls["calls"]
            if c["path"] == "/api/ps5/power/control"
            and (c.get("body") or {}).get("action") == "standby"
        ])
        code, _ = req("POST", "/api/claim", {})
        assert code == 200, code
        wait(lambda: (state().get("claim") or {}).get("state") == "live", 20, "live 6")
        code, _ = req("POST", "/_server_shutdown", {}, base=19199)
        assert code == 200, code
        wait(lambda: state().get("claim") is None, 10, "stream-down close")
        code, calls = req("GET", "/_calls", base=19199)
        after = [c for c in calls["calls"]
                 if c["path"] == "/api/ps5/power/control" and (c.get("body") or {}).get("action") == "standby"]
        assert len(after) == standby_before, (standby_before, len(after))
        code, _ = req("POST", "/_no_guest", {"on": False}, base=19199)
        assert code == 200, code
        print("PASS dead stream ends the claim, without a standby")

        # ── Party + stream seat (PLAYLINK_PARTY_STREAM_SEAT=1): the room offers
        # the stream's controller to the first friend instead of a Quick Play
        # pad, and this device's picture is marked off so the engine frees it.
        db2 = Path(str(DB) + ".seat")
        db2.unlink(missing_ok=True)
        port2 = free_port()
        env2 = dict(env, PORT=str(port2), DB_PATH=str(db2),
                    PUBLIC_BASE=f"http://127.0.0.1:{port2}",
                    HUB_PUBLIC_HOST=f"127.0.0.1:{port2}",
                    PLAYLINK_PARTY_STREAM_SEAT="1")
        app2 = subprocess.Popen([PY, "-u", str(ROOT / "app.py")], cwd=str(ROOT), env=env2,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            wait(lambda: req("GET", "/healthz", base=port2)[0] == 200, 10, "app2 health")
            code, _ = req("POST", "/api/claim", {}, base=port2)
            assert code == 200, code
            wait(lambda: (req("GET", "/api/state", base=port2)[1].get("claim") or {}).get("state") == "live",
                 20, "live seat")
            code, calls = req("GET", "/_calls", base=19199)
            assert code == 200
            seat_calls = [c for c in calls["calls"] if c["path"] == "/api/join/settings"]
            assert seat_calls[-1]["body"].get("stream_seat") is True, seat_calls[-1]["body"]
            assert any(c["path"] == "/api/ps5/rp/picture"
                       and (c.get("body") or {}).get("on") is False
                       for c in calls["calls"]), "picture off was not asked"
            print("PASS party stream seat: stream_seat on + picture off for the room")
            code, _ = req("POST", "/api/release", {}, base=port2)
            assert code == 200, code
            wait(lambda: req("GET", "/api/state", base=port2)[1].get("claim") is None,
                 20, "seat release")
        finally:
            app2.terminate()
            try:
                app2.wait(timeout=5)
            except subprocess.TimeoutExpired:
                app2.kill()

        print("ALL PLAYLINK INTEGRATION TESTS PASSED")
        return 0
    finally:
        app.terminate()
        fake.terminate()
        try:
            app.wait(timeout=5)
        except subprocess.TimeoutExpired:
            app.kill()
        try:
            fake.wait(timeout=5)
        except subprocess.TimeoutExpired:
            fake.kill()
        out = ""
        try:
            out = app.stdout.read() if app.stdout else ""
        except Exception:
            pass
        if out:
            print("--- app log tail ---")
            print("\n".join(out.splitlines()[-50:]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print("FAIL:", exc)
        sys.exit(1)
