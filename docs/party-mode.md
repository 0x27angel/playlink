# Playlink party mode — adaptation from the working iPhone path

Date: 2026-12-12 (03:10) · Repo: `playlink`

## What was proven tonight

| claim | evidence |
|---|---|
| The Playlink invite **is** a working browser client, iPhone included | `https://play.example.com/join/?n=…#room&k&fp&hub=play.example.com&ts=/ts/join`; engine: `Player 2 connected (socket 10): picture on the video track, sound on the audio track` → `the PS5 took Player 2's first controller input` |
| The engine's own `ts.net` origin is the broken one | page loads, socket never arrives; raw IP fails TLS (cert names the host) |
| A claim invite is already a **party** invite | page reads *"Play on your friend's PS5 as Player 2, 3 or 4"*; `players_in` counts guests; engine cap `max_guests: 3` |
| Knocks need no human | `app.py:1102-1104` auto-approves every pending id when the companion is ready |
| The stream runs as the **secondary user**, so the host keeps the DualSense | `_start_stream` sends no `user` (`app.py:702-709`); engine's chosen user is a non-foreground profile |
| Guests are seated P2–P4 on the console, not as the host | `Player 2 picked a user on the TV; PS and Create are off for them` |

## The one real gap: the session dies between friends

- `rp/start {"keep_alive_s"}` clamps to **600 s**; there is **no keepalive route** in the engine
  openapi (checked `/api/ps5/rp/*` and `/api/join/playing` — the latter is only the
  "host saw the guest pick a user" ack).
- An active guest keeps the session alive; when the last guest leaves, the session ends and
  `_monitor_live` closes the claim (`session_ended`, `STREAM_DOWN_SECONDS`).
- Therefore *"friend leaves for ten minutes, comes back"* needs the stream **restarted and the
  room reopened on the next knock**, not a longer grace timer. Extending
  `GRACE_SECONDS`/`NO_SHOW_SECONDS` alone buys nothing: the session is already gone.

## Design

```
claim (party)                         monitor (every ~5 s)
  wake / helper                        guests connected?  → last_connected_at, stay live
  rp/start (engine picks a non-foreground user)         no guests:
  join/open                             session alive? → idle, keep waiting
  invite (one link, shared)             session gone?  → can we reboot the party?
  state=live                                console awake && party && under attempt cap
                                            → rp/start, join/open, re-arm invite, stay live
                                          else → close (session_ended)
```

Rules:

1. **`party` is a claim property**, default `true` for the always-home case; set `false` for
   one-off solo testing. Store on the claim (`party INTEGER NOT NULL DEFAULT 1`) so restarts
   remember it; migrate with the existing `_ensure_*` column helper.
2. **Never rotate the key while the claim is party-live.** One invite per claim, handed out
   once; re-mint only on an explicit "new link" action. Rotation produces
   `your place in a game was lost` on every open guest page.
3. **No `grace` close, no `no_show` close, and no 3-hour cap in party mode.** The claim ends
   on release, an explicit kick-everyone, or a failed restart — never because the room went
   quiet or the clock ran out. `CLAIM_SECONDS` caps solo claims only; a party claim is stored
   with `expires_at = 0` (no expiry) and the monitor never times it out.
4. **Restart budget**: at most 3 stream restarts per claim, 60 s apart, and only when the
   console answers (ping/DDP). Each restart writes `party_restart` to events. A crash must
   not become a restart loop against a console that needs repair mode.
5. **Seats are shown, not allocated.** Surface `players_in`, `max_guests` and per-guest
   `player`/`state` from `/api/join` in `/api/state` and the page ("P2 free, P3 free"), so a
   friend knows whether to bother. No per-guest links.
6. **The host is never a guest.** The host plays on the console as the owner's console profile; if the console's
   foreground user and the stream user collide, the stream dies — `rp/start` must keep
   choosing the non-foreground user (already true today, assert it before start).

## Test seams (integration.py + fake_engine.py)

1. `party claim survives the last guest leaving` — guest connects, disconnects, 2× `GRACE_SECONDS`
   elapse, claim still `live`, `close_reason` empty.
2. `party claim restarts the stream when a knock arrives after the session ended` — `_set_stream(None)`,
   then `_add_pending()`, monitor restarts (`rp/start` count 2) and admits the guest.
3. `restart is capped` — console answers but `rp/start` keeps failing → claim closes
   `session_ended` after 3 attempts, no fourth call.
4. `invite key never rotates on its own` — two monitor ticks, one `join/invite` call total.
5. `solo claim still closes on no_show` — regression guard for `party=false`.
6. `party claim ignores the expiry clock` — force `expires_at` into the past; the claim stays
   live (solo still asserts `expires_at - created_at == CLAIM_SECONDS`).

## Built (2026-12-12, commit a3a5f76)

| piece | where |
|---|---|
| `party` claim flag + live `ALTER TABLE` migration | `app.py` schema, `init_db`, `create_claim` |
| no `grace` / no `no_show` close on a party claim | `_monitor_live` |
| `_party_restart` — 3 attempts max, 60 s apart, only while the console answers | `app.py` |
| `MAX_PLAYERS = 3` (was a hardcoded `max_players: 2`, the real cap on friends) | `_open_room` |
| `GET /api/party/status` — **session required** (401 without one), seats P1–P4 | `party_status()` |
| `POST /api/party/request` — **session required**, `{seat}` only: the name comes from the session, and the answer is the same invite rewritten with it | `do_POST` |
| seat applied when the named guest lands | `_seat_guest`, monitor admit loop |
| one primary `Join as Player N` for a signed-in friend, hidden from the holder | `static/index.html`, `app.js` |

Tests: `tests/integration.py` **13/13** — party survives the guest leaving, no invite
rotation, restart on knock, solo still closes on grace, plus the existing cases.

## Friends join from the page (2026-12-13, app `15f2d01`)

Only friends can reach Playlink, so making them wait for a link the host had to send was a
step with no reason. `/api/party/request` already produced the invite; the page simply never
called it, and `takeSeat()` had been dead code since the chip-buttons were removed.

- A signed-in friend opening the app while a room is open sees the pads (P1 `TV`,
  P2–P4 `free`/holder) and one primary **`Join as Player N`** on the first free pad. The tap
  posts `{seat}`, the app rewrites the invite with that session's display name, and the
  browser navigates to it — nothing typed, no link waited for.
- **The holder never gets the button** (`claim.mine`). P1 is the console's own controller, so
  a host who seats himself as a guest trades his TV pad for a remote one.
  `/api/party/request` refuses the claim holder with **`409 you_are_host`**, so the rule does
  not live only in the page. The guard is skipped when `DEV_USER` is set: dev has exactly one
  identity, so every request there would look like the host's.
- Seat chips stay **status** for everyone (badged `P2`/`P3`/`P4`, `aria-label` per chip).
  The join control is its own row.
- `Copy friend link` stays on the host's card: a friend who is not at a screen still needs a
  URL. The button is an additional door, not a replacement.
- No free pad renders `No pad is free — ask {holder} to tell you when one opens up` rather
  than an instruction that cannot be followed.


Open: `P1` is the stream's own controller, so a friend taking P1 while the host also plays
through the stream is the one combination to avoid; solo claims hand the guest P1 instead.
Cosmetic: a QR for the front door is unnecessary now — friends go to the app directly.

## Out of scope (still open)

- Godoxy front for the engine's *own* page — unnecessary: Playlink already serves the
  working client on the public certificate.
- `guest_profiles` pre-seating (engine-side): guests still pick **Quick Play** on the TV, and
  must never press PS (crashes the console, recorded twice).
- Multiple simultaneous claims: one console, one claim.

## Deploy

`docker compose up -d --force-recreate playlink` only — **never** recreate `ps5upload`, which
wipes the Remote Play pairing (`rp/start` → `no_such_user`). `PLAYLINK_STANDBY=0` stays.
