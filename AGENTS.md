# AGENTS.md

Instructions for AI coding agents that are asked to install, configure or
change Playlink. For what the project is and what it does, read
[`README.md`](README.md); everything below assumes that context.

## Install checklist

1. **Prerequisites.** A Linux host with Docker Engine + Compose v2 (host
   networking required — Docker Desktop is not supported), the
   [PS5Upload](https://github.com/phantomptr/ps5upload) engine reachable at
   `http://127.0.0.1:19113`, an OIDC provider with a group, and an HTTPS
   reverse proxy. The PS5 must be already jailbroken with the PS5Upload helper
   loaded and Remote Play enabled; **do not attempt to jailbreak a console**.
2. **Firewall the engine.** The engine has **no password** and binds
   `0.0.0.0:19113`/`:19114`. Allow those ports only from the LAN/Tailscale, set
   `PS5UPLOAD_ALLOW_IP` on the engine, and never route them through a proxy or
   expose them to the internet.
3. **Create the OIDC client.** Confidential client named `Playlink`,
   authorization code + PKCE, callback `https://<public-host>/auth/callback`,
   restricted to your group (default name: `playlink`).
4. **Fill `.env`.** `cp .env.example .env`, then set at least:
   - `PS5_HOST` — console LAN address
   - `PUBLIC_BASE` — public HTTPS origin (e.g. `https://play.example.com`)
   - `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`
   - `OWNER_SUBS` (or `OWNER_EMAILS`) — the owner's OIDC `sub`
   - `COOKIE_SECRET` — at least 32 characters (`openssl rand -hex 32`)

   Never echo secret values back to the user. Optional variables (TURN,
   standby, claim limits, profile map, alert webhook) are documented in
   [`docs/CONFIGURATION.md`](docs/CONFIGURATION.md).
5. **Start it.** `docker compose up -d --build`, then verify:
   `curl -fsS http://127.0.0.1:8099/healthz` must return
   `{"ok":true,"service":"playlink"}`.
6. **Expose only the proxy.** Point the HTTPS reverse proxy at
   `127.0.0.1:8099` and forward the `/ws` upgrade; deny plain `8099` on public
   interfaces. Ask the user before changing firewall rules, proxies, or DNS.
7. **Hand over.** Open the public URL, sign in, and walk through
   [`docs/VERIFICATION.md`](docs/VERIFICATION.md) with the user.

## Guardrails

- Never set `DEV_USER` in a deployment — it bypasses OIDC entirely.
- Never expose `8099`, `19113` or `19114` to the internet; only 80/443.
- Do not commit `.env`, tokens or cookies.
- `app.py` is a single-file Python 3.12 stdlib server; the front end is a
  no-build vanilla JS PWA. Do not add dependencies or vendored assets — the
  guest join page is fetched from the engine at runtime (`GET /join`).
- Ask before destructive or hard-to-reverse actions (restarts of a console in
  use, secret rotation, data deletion, host/OS changes).

## Before opening a change

```bash
python3 -m py_compile app.py tests/*.py
node --check static/app.js && node --check static/tailnet.js
python3 tests/profile_mapping.py
node tests/tailnet-probe.js
python3 tests/integration.py
```

All must pass. See [`CONTRIBUTING.md`](CONTRIBUTING.md) and
[`SECURITY.md`](SECURITY.md).
