#!/usr/bin/env python3
"""Tiny deterministic PS5Upload engine double for Playlink integration tests."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

STATE = {
    "awake": False,
    "standby": True,
    "rp": False,
    "room_open": False,
    "pending": False,
    "pending_ids": [],
    "connected": False,
    "decided": False,
    "page_base": "http://127.0.0.1:8097/",
    "last_end_reason": "",
    "guest_profiles": [],
    "companion": "running",
    "guest_on_invite": True,
    "wake_delay": 0.0,
    "player": 2,
    "seats": [],
    "processes": [],
    "calls": [],
}
STATE_LOCK = threading.Lock()


def record(method: str, path: str, body=None) -> None:
    with STATE_LOCK:
        STATE["calls"].append({"method": method, "path": path, "body": body, "ts": time.time()})


class FakeHandler(BaseHTTPRequestHandler):
    server_version = "FakePS5Upload/1.0"

    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_body(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            return {}
        if n <= 0:
            return {}
        try:
            value = json.loads(self.rfile.read(n))
            return value if isinstance(value, dict) else {}
        except Exception:
            return {}

    def do_GET(self):
        path = urlsplit(self.path).path
        record("GET", self.path)
        with STATE_LOCK:
            if path == "/_calls":
                return self.send_json({"calls": STATE["calls"]})
            if path == "/_disconnect":
                STATE["connected"] = False
                STATE["pending"] = False
                STATE["pending_ids"] = []
                return self.send_json({"ok": True})
            if path == "/api/ps5/power/ddp-status":
                return self.send_json({
                    "code": 620 if STATE["standby"] else 200,
                    "status_text": "Server Standby" if STATE["standby"] else "Logged in",
                    "running_app_name": "",
                })
            if path == "/api/ps5/status":
                return self.send_json({"ok": STATE["awake"]}, 200 if STATE["awake"] else 502)
            if path == "/api/ps5/process/list":
                return self.send_json({"processes": STATE["processes"]})
            if path == "/api/ps5/rp/session":
                if STATE["rp"]:
                    return self.send_json({"session": {"id": "fake"}, "playing": True})
                return self.send_json({
                    "session": None, "playing": False,
                    "last_end": {"reason": STATE["last_end_reason"]} if STATE["last_end_reason"] else {},
                })
            if path == "/api/join/profiles":
                return self.send_json({
                    "users": [
                        {"id": 1, "name": "Alice", "foreground": True},
                        {"id": 2, "name": "Bob", "foreground": False},
                    ],
                    "seats": STATE["guest_profiles"],
                    "companion": STATE["companion"],
                })
            if path == "/join":
                body = (
                    b"<!doctype html><html><head><title>fake join page</title></head>"
                    b"<body>fake join page</body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/pad":
                body = (
                    b"<!doctype html><html><head><title>fake pad page</title></head>"
                    b"<body>fake pad page</body></html>"
                )
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/join/lang/fr.json":
                return self.send_json({"title": "bonjour"})
            if path == "/api/join":
                guests = []
                if STATE["connected"]:
                    guests.append({"id": 7, "name": "Guest", "player": 2,
                                   "connected": True, "state": "playing",
                                   "link": {"sent_kbps": 15000, "rtt_ms": 3}})
                pending = [{"id": i, "name": f"Guest{i}", "role": "player"}
                           for i in STATE["pending_ids"]]
                return self.send_json({
                    "open": STATE["room_open"],
                    "playing": STATE["rp"],
                    "guests": guests,
                    "pending": pending,
                    "players_in": 1 if STATE["connected"] else 0,
                    "max_guests": 3,
                    "console": "192.0.2.10",
                })
        return self.send_json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlsplit(self.path).path
        body = self.read_body()
        record("POST", self.path, body)
        if path == "/api/ps5/power/wake-login":
            with STATE_LOCK:
                delay = float(STATE.get("wake_delay") or 0)
            if delay:
                time.sleep(delay)
            with STATE_LOCK:
                STATE["awake"] = True
                STATE["standby"] = False
            return self.send_json({"ok": True, "signed_in": True})
        with STATE_LOCK:
            if path == "/_set_last_end":
                STATE["last_end_reason"] = str(body.get("reason") or "")
                return self.send_json({"ok": True})
            if path == "/_set_delay":
                STATE["wake_delay"] = float(body.get("wake") or 0)
                return self.send_json({"ok": True})
            if path == "/_set_processes":
                procs = body.get("processes")
                STATE["processes"] = procs if isinstance(procs, list) else []
                return self.send_json({"ok": True})
            if path == "/_set_companion":
                STATE["companion"] = str(body.get("state") or "running")
                return self.send_json({"ok": True})
            if path == "/_no_guest":
                STATE["guest_on_invite"] = not bool(body.get("on", True))
                return self.send_json({"ok": True})
            if path == "/_request_join":
                STATE["pending_ids"].append(int(body.get("id") or 8))
                STATE["pending"] = True
                return self.send_json({"ok": True})
            if path == "/_server_shutdown":
                STATE["rp"] = False
                STATE["room_open"] = False
                STATE["last_end_reason"] = "Server shutting down"
                return self.send_json({"ok": True})
            if path == "/api/ps5/power/wake-login":
                STATE["awake"] = True
                STATE["standby"] = False
                return self.send_json({"ok": True, "signed_in": True})
            if path == "/api/pkg/payload-restore":
                return self.send_json({"ok": True})
            if path == "/api/ps5/rp/start":
                STATE["rp"] = True
                return self.send_json({"started": True, "session": {"id": "fake"}})
            if path == "/api/ps5/rp/picture":
                STATE["picture_off"] = body.get("on") is False
                return self.send_json({"ok": True, "picture": not STATE["picture_off"]})
            if path == "/api/ps5/rp/pad-link/internet":
                self.send_json({
                    "ok": True,
                    "open": True,
                    "url": "http://10.0.0.1:19113/pad#t=faketoken",
                    "pad_ws": "ws://10.0.0.1:19113/api/pad/ws",
                    "internet": {"url": "https://play.example.com/pad/#room=room1&k=key1&fp=fp1&hub=hub.phantomptr.com"},
                })
                return
            if path == "/api/ps5/rp/pad-link":
                self.send_json({"ok": True, "open": True, "url": "http://10.0.0.1:19113/pad#t=faketoken",
                          "pad_ws": "ws://10.0.0.1:19113/api/pad/ws", "pads": [], "pending": []})
                return
            if path == "/api/ps5/rp/stop":
                STATE["rp"] = False
                return self.send_json({"ok": True})
            if path == "/api/join/settings":
                STATE["page_base"] = body.get("page_base", STATE["page_base"])
                if body.get("guest_profiles") is not None:
                    STATE["guest_profiles"] = body.get("guest_profiles")
                return self.send_json({"ok": True, "settings": body})
            if path == "/api/join/open":
                STATE["room_open"] = True
                STATE["pending"] = False
                STATE["pending_ids"] = []
                STATE["connected"] = False
                return self.send_json({"open": True, "playing": STATE["rp"]})
            if path == "/api/join/invite":
                STATE["pending"] = True
                STATE["pending_ids"] = [7] if STATE["guest_on_invite"] else []
                base = STATE["page_base"].rstrip("/")
                fp = "AA:" * 31 + "AA"
                url = (
                    f"{base}/join/#room={'R' * 22}&k={'K' * 16}&fp={fp}"
                    "&hub=hub.phantomptr.com&n=Guest"
                )
                return self.send_json({
                    "share": {"url": url},
                    "internet": {"room": "R" * 22},
                    "code": "ok",
                })
            if path == "/api/join/seat":
                to = body.get("to")
                if to not in (1, 2, 3, 4, "back"):
                    return self.send_json({"error": "player"}, 400)
                STATE["seats"].append({"to": to, "id": body.get("id"), "player": body.get("player")})
                if STATE["connected"]:
                    # the console moves the guest to the requested pad
                    STATE["player"] = 2 if to == "back" else (to if isinstance(to, int) else 2)
                return self.send_json({"ok": True, "player": STATE["player"]})
            if path == "/api/join/decide":
                if body.get("id") == 7 and body.get("allow") is True:
                    STATE["pending"] = False
                    STATE["connected"] = True
                    STATE["decided"] = True
                    return self.send_json({"ok": True})
                return self.send_json({"error": "bad id"}, 400)
            if path == "/api/join/close":
                STATE["room_open"] = False
                STATE["pending"] = False
                STATE["connected"] = False
                return self.send_json({"ok": True})
            if path == "/api/ps5/power/control":
                if body.get("action") == "standby":
                    STATE["standby"] = True
                    STATE["awake"] = False
                    STATE["rp"] = False
                return self.send_json({"ok": True})
        return self.send_json({"error": "not found"}, 404)


def main() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 19199), FakeHandler)
    server.daemon_threads = True
    print("fake engine 127.0.0.1:19199", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
