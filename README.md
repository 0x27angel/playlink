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
  is free, who holds it, and when the claim ends.
- **Solo in the browser.** Tap **Claim PS5**: Playlink wakes the console, signs
  your profile in, checks the PS5Upload helper and starts a 1080p60 Remote Play
  stream. On a phone the same page is the controller — **Connect to PS5** opens
  the pad, or copy the link to another device.
- **Play together.** Tap **Play together** and send the private invite link: a
  friend joins as Player 2–4 while the host keeps the TV's controller on P1.
  Party rooms have no time cap and stay open until ended.
- **Wakes and rests the console.** A slow boot out of deep rest is waited out
  and the sign-in retried. When the session ends, Playlink sends the console to
  standby ~15 s after the stream stops, unless the owner has marked
  "I'm using it".
- **Not a bridge.** One active claim at a time; solo claims cap at 3 hours; a
  stream the console drops ends itself after 90 s. Playlink never talks to the
  PS5 itself — the PS5Upload engine does the console work.
- **Guests without an account.** The join page comes from the engine and is
  served at `/join/` with the guest's name filled in. Invite links are
  bearer-like for the life of the claim — don't post them publicly.
- **Home-network aware.** When a TURN relay is configured, browsers that cannot
  reach it get a "Turn on Tailscale to play" card (with a per-tab Continue
  anyway escape); devices on the home LAN/tailnet or the deployment's own
  egress address skip the check.
- **Small container.** Python 3.12 alpine, non-root, read-only rootfs, one
  SQLite file; host networking behind your HTTPS reverse proxy.

## What it doesn't do

- **Stream or wake anything by itself.** It needs an already-jailbroken
  (homebrew-enabled) PS5 running the PS5Upload helper and the PS5Upload engine
  on the same host. Playlink is the front door and claim state machine.
- **Manage users.** No user database, no passwords: sign-in is OIDC only and
  `REQUIRED_GROUP` decides who gets in.
- **Push notifications.** "Notify me when it's free" only works while the
  page/PWA is open.
- **More than one console per instance**, or more than one active claim at a
  time.
- **Host on macOS or Windows.** Docker Desktop is not supported — host
  networking requires Linux.

## What you need

- **PS5:** an already-jailbroken (homebrew-enabled) console with a working
  payload loader (no specific loader is required; tested on firmware 13.20),
  the **PS5Upload helper** running on the console (TCP :9120; the engine can
  restore it via `POST /api/pkg/payload-restore`), Remote Play enabled (PIN
  gate open) and a paired console user profile (`rp_users`). Playlink does not
  jailbreak or modify the console and ships no exploit code.
- **Host:** Linux with Docker Engine and Compose v2 (host networking required).
  Playlink, the [PS5Upload](https://github.com/phantomptr/ps5upload) engine
  (`ghcr.io/phantomptr/ps5upload-engine-webui`, host networking) and your HTTPS
  reverse proxy run on one machine that can reach the PS5 over the LAN or
  Tailscale.
- **Identity and proxy:** an OIDC provider with a group (tested: Pocket ID) and
  an HTTPS reverse proxy that forwards `:8099` and `/ws`.
- **Optional:** a TURN relay or Tailscale Serve for guests outside the LAN; a
  notifyd webhook for failure alerts.

## Install

Pre-built images live on GHCR: `ghcr.io/antonangel/playlink`. Every release tag
publishes `:<version>` and `:latest` (`0.1.0` is the first release).

| What | How |
|---|---|
| Docker image | `docker pull ghcr.io/antonangel/playlink:0.1.0` |
| Compose (recommended) | Copy [`compose.yaml`](compose.yaml) and [`.env.example`](.env.example) → `.env`, fill in OIDC + `PS5_HOST` + `COOKIE_SECRET`, then `docker compose up -d` |
| From source | `git clone https://github.com/antonangel/playlink && cd playlink && cp .env.example .env && docker compose up -d --build` |
| Optional TURN relay | Set `PLAYLINK_TURN_*` in `.env`, then `docker compose --profile turn up -d` (coturn, UDP :3478) |

### Quick start

1. Run the PS5Upload engine on the host with host networking, reachable at
   `http://127.0.0.1:19113`, firewalled to LAN/Tailscale with
   `PS5UPLOAD_ALLOW_IP`. It has **no password** — never expose `19113`/`19114`
   to the internet.
2. Create a confidential OIDC client `Playlink` with PKCE and callback
   `https://play.example.com/auth/callback`, restricted to your group (e.g.
   `playlink`).
3. `cp .env.example .env`, fill `PS5_HOST`, `PUBLIC_BASE`, the OIDC values and
   `OWNER_SUBS`/`OWNER_EMAILS`, and generate `COOKIE_SECRET`
   (`openssl rand -hex 32`). Then `docker compose up -d --build`.
4. Check `curl -fsS http://127.0.0.1:8099/healthz` →
   `{"ok":true,"service":"playlink"}`. Point the proxy at `127.0.0.1:8099`
   plus `/ws`, open your public URL, sign in, and walk through
   [`docs/VERIFICATION.md`](docs/VERIFICATION.md).

### Firewall

- Expose **only** the HTTPS reverse proxy (80/443) to the internet.
- `8099` is plain HTTP meant for the proxy — deny it on public interfaces
  (`sudo ufw deny 8099/tcp`; loopback is unaffected).
- Never expose or route the engine's `19113`/`19114`: allow them only from the
  LAN or Tailscale.
- On a VPS, mirror these rules in the provider's security group.

## How it works

```text
browser (owner/guest) ──HTTPS──▶ Playlink ──HTTP──▶ PS5Upload engine ──LAN──▶ PS5
         │                          │               (127.0.0.1:19113)        (helper :9120)
         └── wss://…/ws ───────────▶ /api/join/signal
```

Playlink is the gate and claim state machine: OIDC sign-in, one active claim,
invite links, standby decisions, and the PWA — Python 3.12 stdlib + SQLite and
a vanilla JS front end, no build step. The **PS5Upload engine** (separate
project) does the console work: Remote Play, pad binding, power and the Play
Room. The guest join page is fetched from the engine (`GET /join`) and served at
`/join/` with the guest name and optional TURN config injected.

## Documentation

| Doc | What's in it |
|---|---|
| [Configuration](docs/CONFIGURATION.md) | Every environment variable and its default |
| [Behaviour](docs/BEHAVIOUR.md) | Session lifecycle, party rooms, busy page, `/ws`, limitations |
| [Security](SECURITY.md) | Security model, exposure rules, reporting a vulnerability |
| [Verification](docs/VERIFICATION.md) | Automated checks and the human checklist |
| [Troubleshooting](docs/TROUBLESHOOTING.md) | Common failures and fixes |
| [Design](docs/DESIGN.md) | Brand tokens and assets |
| [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) | Pull requests and release notes |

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
release workflow publishes `ghcr.io/antonangel/playlink` on `v*` tags.

## Contributing

- Report bugs: [GitHub Issues](https://github.com/antonangel/playlink/issues)
- Pull requests welcome — read [`CONTRIBUTING.md`](CONTRIBUTING.md) and run the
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
