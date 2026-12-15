# Playlink

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="static/brand/lockup.svg" />
    <img src="static/brand/lockup-light.svg" alt="Playlink" width="340" />
  </picture>
</p>

<p align="center">
  Playlink lets you and your friends play on one PS5 from anywhere: sign in, see whether the console is free, and start a 1080p60 Remote Play session in your browser — or share a private link so a friend joins as Player 2–4. It wakes the console, opens the play room, and puts the console back into rest mode when the session ends.
</p>

<p align="center">
  <sub>Not affiliated with or endorsed by Sony Interactive Entertainment Inc. "PlayStation", "PS4" and "PS5" are trademarks of Sony Interactive Entertainment Inc., used for identification only.</sub>
</p>

<p align="center">
  <a href="https://github.com/antonangel/playlink/releases"><img alt="release" src="https://img.shields.io/github/v/release/antonangel/playlink?display_name=tag&sort=semver&color=blue" /></a>
  <a href="LICENSE"><img alt="license" src="https://img.shields.io/badge/license-MIT-green" /></a>
  <img alt="platforms" src="https://img.shields.io/badge/platforms-Linux_·_Docker-lightgrey" />
  <img alt="python" src="https://img.shields.io/badge/python-3.12-blue" />
  <a href="https://github.com/antonangel/playlink/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/antonangel/playlink/actions/workflows/ci.yml/badge.svg?branch=main" /></a>
</p>

---

## What it does

- **One shared PS5, from anywhere.** Sign in with your own login provider
  (OIDC) — only people in your group get in. The page shows whether the console
  is free, who holds it, and when that claim ends. There is no account
  database and no password: sign-in is delegated to the provider you already
  run (tested: Pocket ID).
- **Solo play in the browser.** Tap **Claim PS5**: Playlink wakes the console,
  signs your console profile in, checks the PS5Upload helper, and starts a
  1080p60 Remote Play stream. On a phone the same page is your controller —
  **Connect to PS5** opens the pad in a new tab, or copy the link to another
  device. The stream runs as your own profile, so the TV never asks who is
  playing.
- **Play together.** Tap **Play together** and send the private invite link. A
  friend joins as Player 2–4 from their browser (Quick Play on the TV picker);
  the host keeps the TV's own controller on P1. Party rooms have no time cap
  and stay open until ended; a guest who drops out has a 5-minute grace window
  and the room stays open.
- **Wakes and rests the console.** Waking signs the right profile in, not just
  powers the console on: a slow boot out of deep rest is waited out and the
  sign-in retried. When the session ends, Playlink waits 15 s and sends the
  console to standby unless the owner has marked "I'm using it".
- **A state machine, not a bridge.** One active claim at a time. Solo claims
  cap at 3 hours; a solo claim nobody joins closes after 10 minutes; a stream
  the console dropped ends itself after 90 s instead of reserving the console
  for the rest of the claim. Cleanup is idempotent and confirms standby
  (DDP code 620). Playlink never talks to the PS5 itself — the PS5Upload
  engine does the console work.
- **Guests without an account.** The guest join page is fetched from the
  engine (`GET /join`) and served at `/join/` with the guest's name and the
  optional TURN config injected. Invite links are bearer-like for the life of
  the claim — don't post them publicly.
- **Home-network aware relay gate.** When a TURN relay is configured, the main
  page, `/join/` and `/pad` probe whether the browser can reach a relay and
  show a "Turn on Tailscale to play" card when it cannot (with a per-tab
  **Continue anyway** escape for players on the same Wi-Fi). Visitors the
  server recognises as **on the home network** — LAN/tailnet source, or the
  deployment's own public egress address — skip the gate. With no TURN
  configured the check is invisible, and it fails open when WebRTC is missing.
- **Notify me when it's free.** While someone else holds the console, one tap
  asks the page to tell you when it is free again — kept in `localStorage` and
  settled by the page's own `/api/state` poll. No push service: the tab or
  installed PWA has to stay open.
- **Runs in a small container.** Dockerfile is Python 3.12 alpine, non-root
  (uid 1000), read-only rootfs; state is one SQLite file on a volume.
  Host networking, behind your HTTPS reverse proxy.

## What it doesn't do

- **Stream or wake anything by itself.** It needs an already-jailbroken
  (homebrew-enabled) PS5 running the PS5Upload helper and the PS5Upload engine
  on the same host. Playlink is the front door and the claim state machine.
- **Manage users.** No user database, no passwords: sign-in is OIDC only and
  `REQUIRED_GROUP` decides who gets in.
- **Push notifications.** "Notify me when it's free" only works while the
  page/PWA is open.
- **More than one console per instance**, or more than one active claim at a
  time.
- **Host on macOS or Windows.** Docker Desktop is not supported — host
  networking is required.

## Install

Pre-built images live on GHCR: `ghcr.io/antonangel/playlink`. Every release tag
publishes `:<version>` and `:latest` (`0.1.0` is the first release).

| What | How |
|---|---|
| Docker image | `docker pull ghcr.io/antonangel/playlink:0.1.0` |
| Compose (recommended) | Copy [`compose.yaml`](compose.yaml) and [`.env.example`](.env.example) → `.env`, fill in OIDC + `PS5_HOST` + `COOKIE_SECRET`, then `docker compose up -d` |
| From source | `git clone https://github.com/antonangel/playlink && cd playlink && cp .env.example .env && docker compose up -d --build` |
| Optional TURN relay | Set `PLAYLINK_TURN_*` in `.env`, then `docker compose --profile turn up -d` (coturn, UDP :3478) |

### What you need

- **PS5:** an already-jailbroken (homebrew-enabled) console with a working
  payload loader (no specific loader is required; tested on firmware 13.20),
  the **PS5Upload helper** running on the console (TCP :9120; the engine can
  restore it via `POST /api/pkg/payload-restore`), Remote Play enabled (PIN
  gate open) and a paired console user profile (`rp_users`). Playlink does not
  jailbreak or modify the console and ships no exploit code.
- **Host:** any Linux box with Docker Engine and Compose v2 — Ubuntu, Debian,
  NixOS, a homelab mini PC, or a cloud VPS. Playlink, the **PS5Upload engine**
  (`ghcr.io/phantomptr/ps5upload-engine-webui`, `network_mode: host`) and your
  HTTPS reverse proxy run on the same host; that host must reach the PS5 over
  the LAN or a Tailscale tailnet. For a VPS, either join it to the PS5's
  tailnet or run the stack on a machine at home.
- **Engine:** it has no password and binds `0.0.0.0:19113`/`:19114`: restrict it
  with `PS5UPLOAD_ALLOW_IP` and a LAN/Tailscale-only host firewall (see
  [Firewall / exposure](#firewall--exposure)). Playlink reaches it at
  `http://127.0.0.1:19113`.
- **Proxy and identity:** an HTTPS reverse proxy that forwards `:8099` and the
  `/ws` upgrade, and an OIDC provider with a group (e.g. `playlink`). Optional:
  a TURN relay or Tailscale Serve for guests outside the LAN, and an
  `NOTIFYD_URL` webhook for failure alerts.
- Upstream [PS5Upload](https://github.com/phantomptr/ps5upload) supplies both
  the console helper and the host engine; Playlink has no PS5 protocol of its
  own.

## Quick start

1. On an already-jailbroken PS5 with your loader running, make sure the
   PS5Upload helper is loaded and Remote Play is enabled with a paired console
   profile.
2. Run the PS5Upload engine on the host with host networking (
   `ghcr.io/phantomptr/ps5upload-engine-webui`) and keep it firewalled to LAN /
   Tailscale. It should answer `curl -fsS http://127.0.0.1:19113/join`.
3. Create a confidential OIDC client `Playlink` with PKCE and callback
   `https://play.example.com/auth/callback`, restricted to your group (e.g.
   `playlink`). Put the client id/secret in `.env`, set `OWNER_SUBS` (or
   `OWNER_EMAILS`) to the owner's OIDC `sub`, and generate a 32+ byte
   `COOKIE_SECRET` (`openssl rand -hex 32`).
4. `cp .env.example .env`, fill in `PS5_HOST`, `PUBLIC_BASE` and the OIDC
   values, then `docker compose up -d --build`. Check it came up:
   `curl -fsS http://127.0.0.1:8099/healthz` → `{"ok":true,"service":"playlink"}`.
5. Point your HTTPS reverse proxy at `127.0.0.1:8099` and `/ws`, open the public
   URL, sign in, and walk through [`docs/VERIFICATION.md`](docs/VERIFICATION.md).

`Dockerfile` is Python 3.12 alpine, non-root (uid 1000), read-only rootfs.
Compose uses host networking because Playlink reaches the PS5Upload engine on
loopback (`127.0.0.1:19113`) while the PS5 must reach the engine's LAN address
(engine install traffic uses `:19113` too). State lives in the `playlink-data`
volume (`/data/app.db`). With no TURN configured the relay check is invisible;
when TURN is set, the egress address used by the home-network skip is looked up
from Cloudflare's trace endpoint every 10 minutes — pin it with
`PLAYLINK_HOME_IP` when it is static.

### Firewall / exposure

- Expose **only** your HTTPS reverse proxy (80/443) to the internet.
- `8099` is plain HTTP meant for the proxy. On a host where the proxy connects
  over loopback, deny `8099` inbound on public interfaces — e.g.
  `sudo ufw deny 8099/tcp` on Ubuntu/Debian (loopback is unaffected) — or
  restrict it in your firewall / cloud security group.
- Never expose the engine's `19113`/`19114` to the internet. Allow them only
  from the LAN or Tailscale — the PS5 uses `19113` for install traffic — and
  keep `PS5UPLOAD_ALLOW_IP` to those ranges. Godoxy/nginx must never route them.
- On a VPS, mirror these rules in the provider's security group.

## Architecture

```text
browser (owner/guest) ──HTTPS──▶ Playlink ──HTTP──▶ PS5Upload engine ──LAN──▶ PS5
         │                          │               (127.0.0.1:19113)        (helper :9120)
         └── wss://…/ws ───────────▶ /api/join/signal
```

- **Playlink** (this repo) is the gate and claim state machine: OIDC sign-in,
  one active claim, invite links, presence/standby decisions, and the PWA.
- **PS5Upload engine** (separate project, you supply it) does the console work:
  Remote Play, pad binding, power and the Play Room. It has no password and
  binds `0.0.0.0:19113`/`:19114`, so firewall it to LAN/Tailscale only.
- **PS5Upload helper** runs on the console and is needed for play rooms.
- Invite links point at Playlink's `/join/`. The guest page itself is fetched
  from the engine, and Playlink injects the guest name and optional TURN config.

### Why `/ws`

The PS5Upload join page always opens its hub socket at `/ws`. Playlink serves
`/ws` on its own origin and relays it to the local engine's join signal instead
of the public hub. The public hub cannot traverse the host's CGNAT; the engine
has a Tailscale host candidate. The room invite still gates entry. The separate
`/ts/api/join/signal` route is kept for the engine's `ts` invite field.

## Configuration

All configuration is environment variables (`.env.example` is the template).
Empty optional values disable the feature.

### Core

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

### Auth and owner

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

### Claims and limits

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

### Profiles, invites, relay, TURN, alerts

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

### PS5Upload engine notes

- Tested with engine 13.1.x (`ghcr.io/phantomptr/ps5upload-engine-webui`). Run
  it on the same host with host networking; Playlink's `ENGINE_URL` is
  `http://127.0.0.1:19113`. Engine 13.x binds `0.0.0.0:19113`/`:19114` with no
  password — restrict it with `PS5UPLOAD_ALLOW_IP` and a host firewall to
  LAN/Tailscale only.
- The engine has **no password** and grants power/install/save access. Gate it
  with `PS5UPLOAD_ALLOW_IP` and never expose `19113`/`19114` through the proxy.
- Playlink fetches the guest join page from the engine (`GET /join`) and proxies
  its language files (`/join/lang/<code>.json`); no join page is vendored here.

## Session lifecycle

- One active claim; one guest; 1080p60 / 15 Mbps.
- Solo claims have a hard cap of **180 minutes**. **Play together** (party) rooms
  have no time cap and stay open until ended. No automatic extension.
- The guest link is only published once the PS5 helper's pad-binding companion
  is running: a guest admitted before that gets the TV "Who's using this
  controller?" picker, and picking the host's own profile ends the host stream.
  The claim fails safely (and stops the stream) if the console cannot seat.
- Explicit **End session** closes the room and stops the stream immediately.
- A live claim whose stream the console dropped (the PS5 shut the session down,
  the guest picked the host profile) ends itself after 90 s instead of
  reserving the console for the rest of the claim.
- Unexpected disconnect starts a **5-minute reconnect grace**. If the guest
  does not return, Playlink closes the room and stops the stream.
- After close, Playlink sends the console to standby **unless** the owner has
  marked "I'm using it". Normal disconnects are not operational alerts.
- Cleanup is idempotent and verifies `ddp-status` code 620; a failure raises
  `cleanup_failed` through notifyd.

## Party: a friend taps a pad to join

Only friends can sign in, so an open room is joinable from the page itself: a
signed-in visitor sees **`Join as Player 2`** (the first free pad) and one tap
posts `{seat}` to `/api/party/request`, which rewrites the room invite with that
session's display name and navigates straight to it. Nothing is typed and no
link has to be sent first. The pads above it (`P1 · TV`, `P2 · free`) stay
status.

The button is hidden from the claim holder — P1 is the console's own controller,
so a host seating himself as a guest would trade his TV pad for a remote one —
and the server refuses that call with **`409 you_are_host`** (skipped under
`DEV_USER`, where every request is the same single identity). The host keeps
**Copy friend link** for somebody who is not at a screen. With no free pad the
card says so instead of offering an action that cannot work.

## Busy page: notify me when it's free

While someone else holds the console the status card offers **Notify me when
it's free**. The tap is the only thing that asks for notification permission;
the wish is then kept in `localStorage` and settled by the page's own
`/api/state` poll — the first poll that sees no claim and a `free`/`asleep`
console posts a local notification and clears the wish. It never fires for a
session the visitor started themselves, and never while the owner has marked the
console busy. The tab or installed PWA has to stay open: there is no push
subscription, so a closed tab or a sleeping phone is out of reach.

## Security model

- **Sign-in is OIDC** (discovery + authorization code + PKCE, confidential
  client); only members of `REQUIRED_GROUP` get in. Everyone admitted is trusted
  to play; the owner may mark the console busy.
- **The PS5Upload engine is trusted and unauthenticated.** It binds
  `0.0.0.0:19113`/`:19114` with no password: restrict it with
  `PS5UPLOAD_ALLOW_IP` plus a LAN/Tailscale-only host firewall, and never route
  `19113`/`19114` through a proxy. Playlink reaches it at
  `http://127.0.0.1:19113`. It can power, install, and change saves on the console.
- **HTTPS is required.** Session cookies are HMAC-signed with `COOKIE_SECRET`
  and `Secure` by default; the CSP keeps scripts/styles same-origin and sockets
  limited to `PUBLIC_ORIGINS`.
- **Invite links are bearer-like for the life of a claim.** One active claim at
  a time; closing it closes the room. Do not post invite links publicly.
- See [`SECURITY.md`](SECURITY.md) for the full model and how to report issues,
  and [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) for the Rubik font licence.

## Build and test

| Command | What it does |
|---|---|
| `python3 -m py_compile app.py tests/*.py` | Python syntax check |
| `node --check static/app.js && node --check static/tailnet.js` | JavaScript syntax check |
| `python3 tests/profile_mapping.py` | OIDC identity → console profile mapping |
| `node tests/tailnet-probe.js` | relay-probe contract against a fake `RTCPeerConnection` |
| `python3 tests/integration.py` | end-to-end claim state machine against a fake engine (19 checks, no hardware) |
| `docker build -t playlink:test .` | image build |

GitHub Actions runs all of these plus the Docker build on every push; the
release workflow publishes `ghcr.io/antonangel/playlink` on `v*` tags. The full
matrix — clean-room boot plus the human checklist for sign-in, solo, party, LTE
and release — is in [`docs/VERIFICATION.md`](docs/VERIFICATION.md).

### Local check (no OIDC, no wake)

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

## Tech stack

- **Server:** Python 3.12 stdlib HTTP server + SQLite — no framework, no build
  step.
- **Front end:** vanilla JS PWA (`static/`), CSS custom properties, self-hosted
  Rubik font. Served `no-store` for the app files.
- **Engine:** PS5Upload engine (separate project) called over HTTP on loopback.
- **Auth:** OIDC authorization code + PKCE with a confidential client.
- **Packaging:** Docker (alpine, non-root, read-only rootfs), Compose with host
  networking, GitHub Actions CI + GHCR release workflow.

## Supported platforms

- **Host:** Linux with Docker Engine and Compose v2 (host networking required —
  Docker Desktop on macOS/Windows is not supported).
- **Browser:** any modern browser on desktop, phone or tablet; the UI is a PWA
  that can be installed. Phone-as-controller uses the browser's WebRTC.
- **PS5:** an already-jailbroken console with a working loader (tested on
  firmware 13.20), PS5Upload helper, Remote Play enabled, and a paired
  console profile (`rp_users`).
- **Engine:** PS5Upload engine 13.1.x (`ghcr.io/phantomptr/ps5upload-engine-webui`).
- **OIDC:** any provider with discovery, authorization code + PKCE and
  confidential clients (tested with Pocket ID).

## Limitations

- One console per Playlink instance; host networking is required.
- Solo claims cap at 3 hours. Play Together rooms have no cap but only 3 guest
  seats (the PS5 tops out at four players including the host).
- The notify-me wish only works while the page/PWA is open — there is no push
  service.
- Guests behind strict NAT/LTE need a TURN relay (`PLAYLINK_TURN_*`) or
  Tailscale for video.
- The join page and play-room protocol come from PS5Upload; tested with engine
  13.1.x and Pocket ID.

## Troubleshooting

- The join page fails to load: check `docker logs playlink` for
  `join page unavailable` and confirm the engine answers
  `curl -fsS http://127.0.0.1:19113/join` (no trailing slash).
- Sign-in loops: confirm `OIDC_REDIRECT_URI` matches the client callback and
  `PUBLIC_BASE` is the public HTTPS origin.
- More failure cases: [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md).

## Design and brand

The UI wears the Playlink brand pack: warm graphite `#171715` surfaces, burnt
orange `#F28A32` as the only accent, ivory `#F3F0EA` text, muted grey `#A6A098`,
Rubik. The badge — a rounded square with a small pointer above it — is the
repeating motif: header lockup, status marker, the `P1`–`P4` seat chips and the
install step numbers all borrow it. A single clay `#E2725B` carries fault and
error states only; the pack defines no status colours.

- Tokens live once, at the top of `static/app.css`. Artwork is in `static/brand/`
  (lockup, symbol, favicon); icons are in `static/app-icon/`, generated from the
  pack's 1024 tile with the maskable variant re-centred inside the 80 % safe
  circle.
- **Rubik is self-hosted** at `static/fonts/rubik-latin.woff2`, and must stay
  that way: the shell's CSP is `script-src 'self'` with `style-src 'self'`, so the
  brand pack's Google Fonts `<link>` is blocked in production. The same rule is
  why a preview stub must be a served file or a CDP injection, never an inline
  `<script>`.
- `static/*` is served `no-store`, while `/app-icon/` is cached for a day — a
  changed icon needs a new filename or a fresh install to appear.

## FAQ

Common problems — the join page not loading, sign-in loops, the Tailscale/relay
gate, wake failures — are in [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md).
Engine and PS5 questions belong to the upstream
[PS5Upload](https://github.com/phantomptr/ps5upload) docs.

## Contributing

- Report bugs: [GitHub Issues](https://github.com/antonangel/playlink/issues)
- Pull requests welcome. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) and run the
  checks above before opening.
- Security problems: [`SECURITY.md`](SECURITY.md).

## Disclaimer

> **Playlink is provided for research, educational, interoperability and
> homebrew development purposes only.** It is not affiliated with, endorsed
> by, sponsored by or connected to Sony Interactive Entertainment Inc.
> "PlayStation", "PS4" and "PS5" are trademarks of Sony Interactive
> Entertainment Inc., used here for identification only. Other names
> (Tailscale, Pocket ID, Docker, Cloudflare, coturn and others) belong to
> their owners.
>
> **Use this software entirely at your own risk.** It is provided "as is",
> without warranty of any kind, express or implied, as stated in the
> [license](LICENSE).

Playlink contains no Sony code, keys or assets, and it does not bypass,
disable or circumvent any technical protection measure. It only talks over
HTTP to the PS5Upload engine, a separate open-source project you install and
run yourself, on a console you have already modified — Playlink does not
jailbreak, modify or unlock any console.

Playlink drives that console through PS5Upload: it can wake it, start Remote
Play streams and put it into rest mode. What you run on your console and who
you invite is your responsibility — share invite links only with people you
trust, follow the laws where you live, keep backups of anything you care
about, and accept that modifying a console can affect your warranty, account
or online access. No piracy: this tool must not be used to copy, distribute
or run software you do not lawfully own or are licensed to use.

## License

MIT — see [LICENSE](LICENSE). The Rubik font is under the SIL Open Font
License; see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
