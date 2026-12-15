# Security policy

## Reporting a vulnerability

Please report security problems **privately** through GitHub Security
Advisories ("Report a vulnerability" on this repository's Security tab) instead
of opening a public issue. Include the affected version or commit and clear
reproduction steps. You can expect an initial reply within a few days.

Please do not test against deployments you do not own.

## Security model

Playlink is a small **control plane**. It sits between an authenticated web UI
and a local PS5Upload engine, and it trusts the environment it is deployed in:

- **Users are gated by your OIDC provider.** Only identities in
  `REQUIRED_GROUP` (default `playlink`) can sign in. Everyone who signs in is
  trusted to play on the console; the owner identity (`OWNER_SUBS` /
  `OWNER_EMAILS`) additionally gets the "I'm using it" busy control.
- **The PS5Upload engine is trusted and unauthenticated.** It binds
  `0.0.0.0:19113`/`:19114` with no password: restrict it with
  `PS5UPLOAD_ALLOW_IP` plus a LAN/Tailscale-only host firewall, and never route
  ports `19113`/`19114` through a proxy. Playlink reaches it at
  `http://127.0.0.1:19113`. The engine can power, install, and
  change saves on the console.
- **HTTPS is required in production.** Run Playlink behind a reverse proxy that
  forwards `:8099` and the `/ws` upgrade. `COOKIE_SECURE` defaults to `1`.
- **Sessions** are HMAC-signed with `COOKIE_SECRET` (at least 32 characters);
  keep that value secret and rotate it to invalidate every session.
- **Invite links** are bearer-like room invites for the length of a live claim:
  anyone holding the link can open `/join/` and try to join. Claims are
  single-active, the engine admits guests, and closing the claim removes the
  room. Do not post invite links publicly.
- **Headers**: the app sends a strict CSP (`script-src 'self'`, `style-src
  'self'`), derives `connect-src` from `PUBLIC_ORIGINS`, and serves static files
  with `no-store`.
- **The join page** is fetched from the engine `GET /join` at startup and cached
  in memory; it is not distributed in this repository.

## Known limits

- No built-in rate limiting or WAF — use your reverse proxy or an edge service.
- One console per Playlink instance.
- The engine's host account is effectively root-equivalent for the console.
- `DEV_USER` bypasses OIDC entirely and must never be set in production.
