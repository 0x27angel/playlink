# Changelog

All notable changes to Playlink are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- Solo claims now open a Play Together room with the stream seat offered, and
  the play link is the room invite: the claimant's browser joins as Player 1
  (the stream's controller) and the picture/sound arrive on the join page's
  WebRTC video and audio tracks. The old phone-as-controller pad link
  (`/pad` + WebSocket picture frames, relayed over TCP) was jittery in solo;
  it is no longer minted (the `/pad` route still serves legacy links). Solo
  keeps its h264 stream, the claimant's own profile and the CLAIM_SECONDS cap.

### Added

- `PLAYLINK_PARTY_STREAM_SEAT=1`: a party room offers the stream's controller to
  the first friend (engine `stream_seat` + picture off on this device), so the
  friend plays on the stream's paired profile instead of a Quick Play pad.
  Fixes games that count console users: ProsperoEden saw the stream profile's
  idle pad as PS5 controller 2 and connected only 2 pads for a 2-player game,
  leaving a Quick Play pad unconnected.
- `PLAYHUB_URL` (game-ledger wire): when set, claim open/close POST to
  `<url>/api/ingest/claim` (idempotent by claim id) carrying the holder's
  Pocket ID sub, mode, party flag, guest count and timings; `claims.title_id`
  records the running game sampled from the engine `process/list`. A down
  ledger never fails a claim; optional `PLAYHUB_INGEST_TOKEN` header.

## [0.1.1] — 2026-12-14

### Changed

- GitHub account renamed to `0x27angel`: repository, release and container image
  references now use `github.com/0x27angel/playlink` and
  `ghcr.io/0x27angel/playlink`.
- README intro and project description rewritten in plainer, self-hosted
  wording.

## [Unreleased] — v0.1.0

### Added

- OIDC sign-in (discovery + authorization code + PKCE, confidential client),
  group allow-list and owner identity.
- Solo claims with a 3-hour cap and **Play Together** (party) claims with no
  expiry; one active claim per instance.
- Automatic console wake, PS5Upload helper check, room open, invite link with
  the guest's name prefilled, guest admission, and standby on close.
- Phone-as-controller pad link for solo claims; co-op seats P2–P4 for party
  claims.
- Optional webhook failure alerts and an optional TURN relay profile in
  `compose.yaml`.
- Tailscale-off notice: when a TURN relay is configured, the main page,
  `/join/` and `/pad` run a shared WebRTC relay probe (`static/tailnet.js`)
  against it. A definitive "no relay candidate" disables claim/join behind a
  "Turn on Tailscale to play" card (with Check again, and a per-tab Continue
  anyway escape for same-Wi-Fi players); the probe fails open when TURN is
  unset, WebRTC is missing, or the probe errors. Visitors on the home network
  (LAN/tailnet source, or the deployment's own public egress IP; auto-detected
  or `PLAYLINK_HOME_IP`) are never gated: `/api/state` reports `on_home` and
  the engine-served pages skip the gate.
- Dockerfile (Python 3.12 alpine, non-root, read-only rootfs), self-contained
  `compose.yaml`, `.env.example`, GitHub Actions CI and GHCR release workflow.
- Full environment-variable reference and verification checklist.

### Changed

- Sign out now clears the app session and redirects to the identity provider's
  logout endpoint (`OIDC_ISSUER/logout`) so the provider SSO session ends too;
  with no issuer configured it shows a plain Signed out page.

- The guest join page is fetched from the PS5Upload engine (`GET /join`) and
  cached in memory instead of being vendored in the repository.
- Neutral defaults: `PUBLIC_BASE`, empty profile map, required `PS5_HOST`,
  `REQUIRED_GROUP=playlink`; eliminated personal hostnames from code and docs.

### Fixed

- A slow console boot no longer fails the claim: if `wake-login` exceeds
  `PLAYLINK_WAKE_TIMEOUT` (60 s) the app waits up to `PLAYLINK_WAKE_SLOW_WAIT`
  (120 s) for the console to answer over DDP and retries the sign-in, instead
  of ending the claim while the console was already waking.

### Removed

- Legacy public-hub WebSocket proxy, unused `INVITE_SECONDS`, and the bundled
  third-party join page.
