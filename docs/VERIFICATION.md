# Verification plan

Every change ships in two layers: **automated checks** (repeatable, run locally
or in CI) and **human checks** (you, on the real console and phone). Work top to
bottom and tick each box only when the expected result is observed.

Legend: **[auto]** can be run by an agent/CI · **[human]** needs the operator at the
console, phone, or browser.

## 0. Automated checks (any clean checkout)

| # | Check | Command | Expected |
|---|---|---|---|
| 1 | Python syntax | `python3 -m py_compile app.py tests/*.py` | exit 0, no output |
| 2 | JS syntax | `node --check static/app.js && node --check static/tailnet.js` | exit 0, no output |
| 3 | Profile mapping | `python3 tests/profile_mapping.py` | `PASS OIDC profile mapping…` |
| 4 | Tailnet probe contract | `node tests/tailnet-probe.js` | `ALL TAILNET PROBE TESTS PASSED` |
| 5 | Integration suite | `python3 tests/integration.py` | 19 × `PASS …`, ends `ALL PLAYLINK INTEGRATION TESTS PASSED` |
| 6 | Container build | `docker build -t playlink:test .` | image built |
| 7 | Compose syntax | copy `.env.example` → `.env`, then `docker compose config -q` | exit 0 |
| 8 | Env template | with `.env` = `.env.example`, `docker compose config -q` | exit 0 |
| 9 | Leak sweep | see below | zero unexpected hits |
| 10 | Clean-room boot | fresh dir + `docker compose build` + `up -d --wait` (build fresh — a stale local `ghcr.io/0x27angel/playlink:latest` tag will otherwise hide changes) | container `healthy`; `/healthz` → `{"ok":true,"service":"playlink"}`; log `join page loaded from engine (… bytes)` |
| 11 | CI | push branch / PR to GitHub | `.github/workflows/ci.yml` green |
| 12 | Release | tag `v0.1.0` | `release.yml` publishes `ghcr.io/0x27angel/playlink:0.1.0`; anonymous `docker pull` succeeds |

Leak sweep (must be clean before the public import; the internal release
sheet `docs/PUBLIC-RELEASE.md` is **not** part of the public tree):

```bash
grep -rniE 'angel\.is|10\.10\.|/home/angel|alexa|jordan' \
  app.py static README.md SECURITY.md CONTRIBUTING.md CHANGELOG.md \
  THIRD_PARTY_NOTICES.md docs tests .env.example compose.yaml Dockerfile .github \
  --exclude=VERIFICATION.md --exclude=PUBLIC-RELEASE.md --exclude-dir=__pycache__
```

`tests/` must use neutral fixtures (Alice/Bob/Carol, `192.0.2.10`).

## 1. Human checkpoints — live deployment

### A. Access and identity **[human]**

- [x] Signed out, `https://play.example.com/` in a private window redirects to the
      Pocket ID login and then lands in the Playlink UI.
- [x] `curl -i https://play.example.com/api/state` without a cookie → `401`.
- [x] Signing out lands on the identity provider's logout (Pocket ID confirm
      page) and the app session is gone; signing in again asks for credentials.
      No cookie → signing out again is harmless.
- [x] Optional: an account outside `playlink` is refused after login.

### B. Solo claim (phone) **[human]**

- [x] Tap **Claim PS5**: the UI shows progress (waking the console) and the PS5
      wakes.
- [x] No PS5 profile picker appears; the stream runs as your own profile.
- [x] The phone shows 1080p60 video; the timer is visible and counts down from
      3:00:00.
- [x] **Play in this browser** opens the join page; it joins as Player 1 (the
      stream's controller), the seat chip shows P1 "this device", and picture
      and sound arrive on the WebRTC video and audio tracks.
- [x] **End session**: stream stops, console goes to standby after ~15 s, and
      the page returns to free/asleep.

### C. Party claim (host TV + guest) **[human]**

- [x] With a second signed-in session, claim **Play together**: the room opens
      and the invite appears.
- [x] The invite opens `/join/` with the guest's name prefilled.
- [x] The guest joins as **Player 2**; the TV shows the Quick Play guest; the
      host plays on the TV controller (P1).
- [x] **No expiry countdown** is shown; `/api/state` reports `remaining_s: null`
      for the party claim.
- [x] The guest disconnects → the room stays open through the 5-minute grace
      window; the guest can rejoin.
- [x] **End session** closes the room and returns the console to standby.
- [x] Optional: guests fill seats P2–P4, and a fourth guest is refused.

### D. Remote / invite path **[human]**

- [x] Phone on LTE (Wi-Fi off) with Tailscale **on** and a TURN relay
      configured: the invite link loads the join page over the public HTTPS URL
      and the stream connects via the relay.
- [x] Language switching on the join page works (proxied language file loads).

### E. Console notifications during a claim **[human]**

Context: the engine has a **chosen Remote Play pairing profile** on the
console (`rp_users`: one entry chosen, the owner's left unchosen). Party streams
start through the chosen pairing; solo streams pass the claimant's own profile
instead. The app normally logs one `rp_start attempt=1` per claim and the
engine one `rp_stream: starting a session`.

- [x] During one claim, note what the console shows / when. Correlate with:
      `docker logs playlink | grep 'claim '` and
      `docker logs ps5upload | grep rp_stream`.
- [x] **Expected:** exactly one `starting a session` and one
      `stopped through the API` per claim; no `rp_retry` event. A brief
      connected → disconnected → connected flicker on the console is the
      wake/sign-in handshake followed by the real stream, not two streams.
- [x] If two distinct sessions (different `session N`) appear in the engine log
      for one claim, record the timestamps and open an issue.

### F. Operations **[human/auto]**

- [x] `docker logs playlink` shows `join page loaded from engine (… bytes)` on
      start (or the retry message if the engine was down).
- [x] Via the reverse proxy: `/` → `302`, `/join/` → `200`, `/api/state` → `401`.
- [x] Engine API `19113` / `19114` are firewalled to LAN/Tailscale and gated by
      `PS5UPLOAD_ALLOW_IP` — not reachable from the public internet and never
      proxied. (Engine 13.x binds `0.0.0.0`, so the host firewall is the
      boundary; this deployment opens it on `br0`/`tailscale0` because the PS5
      needs install traffic.)
- [x] After an engine image update: restart `playlink` and confirm the new join
      page size in the log; `/join/` renders on a phone.

### G. Tailscale-off gate **[human]**

Context: with a TURN relay configured, `/`, `/join/` and `/pad` run the shared
WebRTC relay probe (`static/tailnet.js`). A definitive "no relay candidate"
gates play actions behind a "Turn on Tailscale to play" card (main page) or a
full-screen overlay (`/join/`, `/pad`). The gate fails open when TURN is unset,
WebRTC is missing, or the probe errors.

- [x] On a device **off the tailnet** (Tailscale off), open `/` in a private
      window: the page first shows "Checking Tailscale…" and the claim/join
      buttons stay disabled, then the "Turn on Tailscale to play" card appears.
- [x] On the **home network** (phone on home Wi-Fi with no VPN, or a laptop
      with Tailscale connected): `/` shows no checking state and no card, and
      `/join/` + `/pad` open straight to the page with no overlay — the server
      marks the request `on_home` and the gate is skipped.
- [x] With the card showing, **Claim PS5**, **Play together** and any party
      **Join as Player N** are disabled (cannot be tapped).
- [x] Tap **Check again**: the card stays, the button never dims/blinks, and
      a background probe does not re-enable the claim controls.
- [x] Tap **Continue anyway**: the card clears for this tab and the claim/join
      controls enable (LAN play escape). Open a new tab → the gate is back.
- [x] With Tailscale off, open the party invite on `/join/#…`: the full-screen
      gate appears before the join page is usable; **Continue anyway** lets the
      page through. Same on a `/pad#t=…` link.
- [x] Toggle Tailscale **on** and tap **Check again**: the gate clears within
      a few seconds and claim/join controls enable.
- [x] With `PLAYLINK_TURN_URL` unset (no TURN): no card and no overlay appear
      (fail open) — optional, non-production check.

## 2. Verification of the release (Phase 4) **[human]**

- [x] Public tree contains README.md, LICENSE, SECURITY.md, CONTRIBUTING.md,
      CHANGELOG.md, docs/VERIFICATION.md, Dockerfile, compose.yaml,
      .env.example, static/, tests/, .github/workflows/ — and **not**
      `docs/PUBLIC-RELEASE.md`.
- [x] Leak sweep (§0) is clean on the public tree.
- [x] Fresh clone on a non-homelab machine: `cp .env.example .env`, fill the
      required values, `docker compose up -d`, `/healthz` ok, login redirect
      works.
- [x] A second reader who has never seen the repo can follow the README
      prerequisites and quickstart without asking questions; target < 15 min
      from clone to a live login page.
- [x] GitHub: repository public, default branch `main`, tag `v0.1.0` and
      release notes published, CI badge green.
- [x] GHCR: `docker pull ghcr.io/0x27angel/playlink:0.1.0` works anonymously;
      the label/version matches the tag.

## 3. Sign-off

| Area | Checked by | Date | Notes |
|---|---|---|---|
| Automated (§0) | agent/CI | 2026-12-14 | 1–10 PASS (build, fresh clean-room boot, 19/19 integration, tailnet probe, leak sweep clean); 11–12 pending Phase 4 (no GitHub remote yet) |
| Access & identity (§1A) | operator | 2026-12-14 | Pocket ID sign-in; sign-out lands on the identity provider's logout confirm page (app session cleared); `/api/state` 401 without cookie |
| Solo claim (§1B) | operator | 2026-12-14 | wake → own profile (no picker) → 1080p60 → pad controls P1 → End session standby ~15 s |
| Party claim (§1C) | operator | 2026-12-14 | invite prefilled, guest P2, Quick Play, no expiry, disconnect/rejoin, End standby; solo re-tested after hint rewrite |
| Remote / LTE (§1D) | operator | 2026-12-14 | phone LTE + Tailscale + TURN: join page over HTTPS, stream via relay, language switch works |
| Tailscale-off gate (§1G) | operator | 2026-12-14 | card + disabled controls + Check again + Continue anyway; home network skips the gate (laptop w/ Tailscale, phone on Wi-Fi) |
| Console notifications (§1E) | agent/CI | 2026-12-14 | sessions 4–7: exactly one `starting a session` + one `stopped through the API` per claim, 0 `rp_retry` |
| Operations (§1F) | agent/CI | 2026-12-14 | `join page loaded from engine (836366 bytes)`; proxy `/`→302, `/join/`→200, `/api/state`→401; engine 19113/19114 firewalled (br0+tailscale0) with `PS5UPLOAD_ALLOW_IP`, no Godoxy route |
| Release (§2) | operator | 2026-12-14 | public repo `github.com/0x27angel/playlink` (main, tag `v0.1.0`, release notes, CI green); GHCR `ghcr.io/0x27angel/playlink:0.1.0` pulls anonymously; clean-clone compose smoke `/healthz` 200; public tree sheds `docs/PUBLIC-RELEASE.md` |
