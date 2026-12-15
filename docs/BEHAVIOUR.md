# Behaviour

What Playlink does between **Claim PS5** and **End session**: the
claim state machine, party rooms, the busy-page notify wish, and the `/ws`
relay.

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

### Why `/ws`

The PS5Upload join page always opens its hub socket at `/ws`. Playlink serves
`/ws` on its own origin and relays it to the local engine's join signal instead
of the public hub. The public hub cannot traverse the host's CGNAT; the engine
has a Tailscale host candidate. The room invite still gates entry. The separate
`/ts/api/join/signal` route is kept for the engine's `ts` invite field.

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
