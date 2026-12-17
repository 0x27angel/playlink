# Configuration

All configuration is environment variables (`.env.example` is the template).
Empty optional values disable the feature.

## Core

| Variable | Default | Purpose |
|---|---|---|
| `PS5_HOST` | — (required) | Console LAN address. Shared with the PS5Upload engine. |
| `ENGINE_URL` | `http://127.0.0.1:19113` | PS5Upload engine base URL (same host, never public). |
| `PUBLIC_BASE` | `http://127.0.0.1:8099` | Public HTTPS origin written into invites and used as the default OIDC callback base. |
| `PUBLIC_ORIGINS` | `PUBLIC_BASE` | Comma-separated origins accepted for POST `Origin`; the CSP `connect-src` is built from them. |
| `PORT` | `8099` | HTTP listen port. |
| `DB_PATH` | `/data/app.db` | SQLite database path. |
| `STATIC_DIR` | `/app/static` | PWA static assets directory. |
| `JOIN_PAGE` | `/app/join.html` | Optional local join-page override. When the file is absent (the default in the container), the page is fetched from the engine `GET /join` and cached. |
| `ACCESS_LOG` | off | Set `1` to log every request. |

## Auth and owner

| Variable | Default | Purpose |
|---|---|---|
| `OIDC_ISSUER` | — (required) | OIDC issuer URL (discovery at `<issuer>/.well-known/openid-configuration`; tested with Pocket ID). |
| `OIDC_CLIENT_ID` | — (required) | Confidential OIDC client id (authorization code + PKCE). |
| `OIDC_CLIENT_SECRET` | — (required) | OIDC client secret. |
| `OIDC_REDIRECT_URI` | `<PUBLIC_BASE>/auth/callback` | OIDC callback URL. |
| `REQUIRED_GROUP` | `playlink` | Comma-separated OIDC groups allowed to sign in. Empty allows any authenticated user. |
| `OWNER_SUBS` | empty | Comma-separated OIDC `sub` values that identify the owner (may mark the console busy). |
| `OWNER_EMAILS` | empty | Same by email. |
| `COOKIE_SECRET` | — (required) | At least 32 characters; HMAC key for session/state cookies (`openssl rand -hex 32`). |
| `COOKIE_SECURE` | `1` | Send `Secure` cookies; set `0` only for plain-http development. |
| `DEV_USER` | empty | Local development only: one fake identity, no OIDC. Never set in production. |

## Claims and limits

| Variable | Default | Purpose |
|---|---|---|
| `CLAIM_SECONDS` | `10800` | Solo claim time cap (3 h). Play Together (party) claims have no expiry. |
| `NO_SHOW_SECONDS` | `600` | Close a solo claim when no guest connects after the invite. |
| `GRACE_SECONDS` | `300` | Reconnect grace after a live guest disconnects. |
| `SEAT_READY_SECONDS` | `90` | Wait for the helper's pad-binding companion during claim bring-up. |
| `SEAT_REQUEST_SECONDS` | `900` | Lifetime of an unanswered party seat request. |
| `STREAM_DOWN_SECONDS` | `90` | End a live claim after the console's stream has been down this long. |
| `STANDBY_SETTLE_SECONDS` | `15` | Wait after close before sending standby. |
| `PLAYLINK_WAKE_TIMEOUT` | `60` | Seconds `wake-login` may take before the app waits for the console itself (`PLAYLINK_WAKE_SLOW_WAIT`) and retries the sign-in. |
| `PLAYLINK_WAKE_SLOW_WAIT` | `120` | Seconds to wait for a slow-booting console (DDP awake) before retrying `wake-login`. |
| `PARTY_RESTART_MAX` | `3` | Maximum stream restarts per party claim. |
| `PARTY_RESTART_GAP` | `60` | Seconds between party restart attempts. |
| `MAX_PLAYERS` | `3` | Maximum guests (players 2–4; the PS5 tops out at four players including the host). |
| `PLAYLINK_STANDBY` | `1` | Send the console to standby after a claim closes (`0` disables). |
| `PLAYLINK_PARTY_STREAM_SEAT` | `0` | Party rooms offer the stream's controller to the first friend (`/api/join/settings` `stream_seat` + picture off on this device). The friend plays as the stream's paired profile instead of getting a Quick Play pad. Needed by games that count console users (ProsperoEden); friends 2–3 still use Quick Play. |

## Profiles, invites, relay, TURN, alerts

| Variable | Default | Purpose |
|---|---|---|
| `PLAYLINK_PROFILE_MAP` | `{}` | JSON map of lowercase OIDC name/email/sub tokens → console profile names, e.g. `{"alice":"Alice"}`. |
| `PLAYLINK_GUEST_PROFILE` | `Guest` | Console profile used when no map entry matches. |
| `HUB_PUBLIC_HOST` | host of `PUBLIC_BASE` | Host written into the invite's `hub` field. Playlink serves `/ws` on its own origin and relays it to the local engine signal. |
| `PLAYLINK_TAILSCALE_JOIN` | `<PUBLIC_BASE>/ts/join` | Value written into the invite's `ts` field (optional Tailscale path). |
| `PLAYLINK_TURN_URL` | empty | Optional TURN ICE URL injected into the join page, e.g. `turn:host:3478?transport=tcp`. |
| `PLAYLINK_TURN_USER` | empty | TURN username. |
| `PLAYLINK_TURN_PASS` | empty | TURN password. |
| `PLAYLINK_HOME_IP` | auto | Public egress IP(s) of the deployment (comma list). Visitors from the LAN/tailnet or this address skip the Tailscale-off gate. Empty: auto-detected via Cloudflare trace. |
| `NOTIFYD_URL` | empty | Optional webhook base URL; failure alerts POST JSON to `<url>/emit` (empty disables). |
| `NOTIFYD_TOKEN` | empty | Token sent in the `X-Emit-Token` header for that webhook. |
| `PLAYLOG_URL` | empty | Playlog/Playhub (the game ledger) base URL, e.g. `http://127.0.0.1:8097`. When set, claim open/close (and the first running-game title id) POST to `<url>/api/ingest/claim` so the ledger's session knows who played and in which mode. Empty disables the wire; a down ledger never fails a claim. |
| `PLAYLOG_INGEST_TOKEN` | empty | Sent as `X-Playlog-Token` when the ledger sets `PLAYLOG_INGEST_TOKEN` on its side. |

## PS5Upload engine notes

- Tested with engine 13.1.x (`ghcr.io/phantomptr/ps5upload-engine-webui`). Run
  it on the same host with host networking; Playlink's `ENGINE_URL` is
  `http://127.0.0.1:19113`. Engine 13.x binds `0.0.0.0:19113`/`:19114` with no
  password — restrict it with `PS5UPLOAD_ALLOW_IP` and a host firewall to
  LAN/Tailscale only.
- The engine has **no password** and grants power/install/save access. Gate it
  with `PS5UPLOAD_ALLOW_IP` and never expose `19113`/`19114` through the proxy.
- Playlink fetches the guest join page from the engine (`GET /join`) and proxies
  its language files (`/join/lang/<code>.json`); no join page is vendored here.

## Local check (no OIDC, no wake)

Run the app against the real engine read-only with a dev identity on a private
port:

```bash
DEV_USER=alice PORT=8096 DB_PATH=/tmp/playlink-dev.db \
  PUBLIC_BASE=http://127.0.0.1:8096 \
  python3 app.py
```

Then:

```bash
curl -fsS http://127.0.0.1:8096/healthz
curl -fsS http://127.0.0.1:8096/api/state | jq .
curl -fsS http://127.0.0.1:8096/join/ -o /dev/null -w '%{http_code}\n'
```

`DEV_USER` must never be set in the Compose deployment.
