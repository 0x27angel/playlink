#!/usr/bin/env python3
"""HITL feedback loop for the LTE + Tailscale join failure.

Run this while the phone (on LTE, Tailscale connected) opens the Playlink
invite and joins. It reads the engine's Play Together peer state and fails when
the guest side has no Tailscale ICE candidate or the path failed.

Usage:
    python3 tests/lte_tailscale_probe.py --once
    python3 tests/lte_tailscale_probe.py --timeout 180

Exit:
    0  GREEN: a peer has a guest Tailscale candidate and a non-failed path
    1  RED:   a peer has no guest Tailscale candidate, or its path failed
    2  UNKNOWN: no peer appeared before the timeout
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ENGINE = "http://127.0.0.1:19113"
CONSOLE = os.environ.get("PS5_HOST", "192.0.2.10")


def read_join() -> dict:
    url = f"{ENGINE}/api/join?console={CONSOLE}"
    with urllib.request.urlopen(url, timeout=8) as response:
        return json.load(response)


def candidate_counts(cands: str) -> dict[str, int]:
    """Count candidate types from 'host ...; guest ...'."""
    out: dict[str, int] = {}
    for side in ("host", "guest"):
        match = re.search(rf"(?:^|;\s*){side}\s+([^;]+)", cands or "")
        if not match:
            continue
        for kind in re.findall(r"(lan|tail|v6|stun4|stun6|relay|hidden):(\d+)", match.group(1)):
            out[f"{side}_{kind[0]}"] = int(kind[1])
    return out


def evaluate(peer: dict) -> tuple[str, str]:
    counts = candidate_counts(str(peer.get("cands") or ""))
    guest_tail = counts.get("guest_tail", 0)
    guest_relay = counts.get("guest_relay", 0)
    path = str(peer.get("path") or "?")
    why = str(peer.get("why") or "")
    since = peer.get("since_s")
    summary = (
        f"gid={peer.get('gid')} path={path} why={why} since_s={since} "
        f"guest_tail={guest_tail} guest_relay={guest_relay} "
        f"host_tail={counts.get('host_tail', 0)} "
        f"guest_stun={counts.get('guest_stun4', 0)}+{counts.get('guest_stun6', 0)}"
    )
    if path == "connected":
        return "GREEN", summary
    if path in {"failed", "left"}:
        return "RED", summary
    return "WAIT", summary


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--interval", type=float, default=2.0)
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--fixture", help="evaluate a captured /api/join peer JSON instead of the live engine")
    args = parser.parse_args()

    if args.fixture:
        with open(args.fixture, "r", encoding="utf-8") as handle:
            fixture = json.load(handle)
        peers = fixture if isinstance(fixture, list) else [fixture]
        for peer in peers:
            verdict, summary = evaluate(peer)
            print(f"{verdict} {summary}", flush=True)
            if verdict == "GREEN":
                return 0
            if verdict == "RED":
                return 1
        return 2

    deadline = time.monotonic() + args.timeout
    last = ""
    while True:
        try:
            join = read_join()
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            print(f"WAIT engine: {type(exc).__name__}", flush=True)
            join = {}
        peers = ((join.get("internet") or {}).get("peers") or []) if isinstance(join, dict) else []
        for peer in peers:
            verdict, summary = evaluate(peer)
            line = f"{verdict} {summary}"
            if line != last:
                print(line, flush=True)
                last = line
            if verdict == "GREEN":
                return 0
            if verdict == "RED" and (args.once or peer.get("path") in {"failed", "left"}):
                return 1
        if args.once:
            print("UNKNOWN no peer in current join state", flush=True)
            return 2
        if time.monotonic() >= deadline:
            print("UNKNOWN timeout: no red/green peer observed", flush=True)
            return 2
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
