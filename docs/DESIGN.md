# Design and brand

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
