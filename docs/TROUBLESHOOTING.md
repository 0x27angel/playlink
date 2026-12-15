# Troubleshooting

Generic failure → cause → fix list for a Playlink deployment. All examples
assume the app, the PS5Upload engine, and your reverse proxy run on the same
Linux host (Ubuntu, Debian, NixOS, a mini PC or a VPS).

## Sign-in

- **Redirect loop or `redirect_uri` mismatch after login.** `PUBLIC_BASE` must be
  the exact public HTTPS origin, and the OIDC client's callback must match
  `OIDC_REDIRECT_URI` (default `<PUBLIC_BASE>/auth/callback`).
- **"This account is not in the PS5 players group."** The signed-in identity's
  `groups` claim does not intersect `REQUIRED_GROUP`; adjust the provider's
  group mapping or the allow-list.
- **401 on `/api/state` in a private window is expected** — only the login
  pages and the invite page are anonymous.

## Join page

- **`join page unavailable` (502) or blank `/join/`.** The page is fetched from
  the engine at startup. Check:
  `curl -fsS http://127.0.0.1:19113/join` (**no trailing slash** — `/join/` on
  the engine is its own SPA shell, not the guest page). Restart `playlink` after
  fixing the engine or after an engine upgrade so it refetches the page.
- **A guest sees a wrong or stale name prefill.** The invite carries `n=<name>`
  and the join page keeps the last name in `localStorage`; use a fresh invite
  link.
- **Join page looks unstyled or old.** Confirm the page loads from the engine
  (`docker logs playlink` prints `join page loaded from engine (… bytes)`), and
  that your reverse proxy passes `/join/lang/*.json` through to Playlink.

## Claim start / wake

- **"The PS5 did not wake: no paired user of this console is …".** The profile
  derived from the OIDC identity is not a paired console user. Sign that
  profile in on the PS5 or map the identity with `PLAYLINK_PROFILE_MAP`
  (`{"alice":"Alice"}`), and set `PLAYLINK_GUEST_PROFILE` for guests.
- **"The PS5 did not wake" / unreachable.** The host must be able to reach the
  console at `PS5_HOST` (LAN or Tailscale), and the console must have network
  in rest mode (Settings → System → Power Saving → Stay Connected to the
  Internet).
- **Companion never becomes ready (party claims).** The PS5Upload helper on
  the console is missing or too old; reload/update it from the engine.
- **Remote Play starts but no video.** Check that the claimed profile can play
  (the stream uses `PLAYLINK_PROFILE_MAP` for solo), that the console is not
  in another Remote Play session, and check the engine logs.

## Remote / LTE guests

- **Works on Wi-Fi, stalls on cellular.** NAT'd guests cannot reach the host
  through the public hub (the host is likely behind CGNAT). Use the optional
  coturn relay (`PLAYLINK_TURN_URL`/`USER`/`PASS`, `docker compose --profile
  turn up -d`), or Tailscale Serve for guests on your tailnet. Router
  port-forwards and UPnP do not help behind CGNAT.
- **TURN relay answers locally but not LTE.** On a VPS or NATed host, set the
  coturn `--external-ip`/`--relay-ip` to the public address and open
  `3478` plus the relay UDP/TCP range (`49160–49200`) in the firewall/security
  group.

## Engine reachability

- **`ENGINE_URL` errors.** Playlink talks to the engine at
  `http://127.0.0.1:19113` by default; the engine must run on the same host
  with `network_mode: host`. If the engine moved, update `ENGINE_URL`.
- **Engine says the caller is not allowed.** Add Playlink's address to
  `PS5UPLOAD_ALLOW_IP` (loopback is normally implied; add the host's LAN or
  Tailscale CIDR for the PS5's install traffic).
- **Exposure check.** The engine binds `0.0.0.0:19113`/`:19114` with no
  password. Confirm your host firewall only allows those ports from the LAN or
  Tailscale, and that no reverse proxy route exists for them.

## Ops

- **Claim stuck after a crash.** Playlink's cleanup is idempotent; wait for the
  monitor loop or `docker restart playlink`. Only restart `playlink`: avoid
  removing/recreating the PS5Upload engine container unless you can re-pair it
  — its Remote Play pairing may live in the container's writable layer.
- **Join page not updating after an engine image upgrade.** Restart `playlink`;
  the page is cached in memory until restart.
