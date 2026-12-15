/* Playlink — small, dependency-free status/claim UI. */
'use strict';

const $ = (id) => document.getElementById(id);
const ui = {
  userName: $('user-name'),
  logout: $('logout'),
  dot: $('dot'),
  consoleLabel: $('console-label'),
  statusTitle: $('status-title'),
  statusSub: $('status-sub'),
  claimActions: $('claim-actions'),
  claimBtn: $('claim-btn'),
  partyBtn: $('party-btn'),
  claimHint: $('claim-hint'),
  statusCard: $('status-card'),
  sessionCard: $('session-card'),
  sessionTitle: $('session-title'),
  sessionSub: $('session-sub'),
  timer: $('timer'),
  inviteWrap: $('invite-wrap'),
  inviteLink: $('invite-link'),
  inviteCopy: $('invite-copy'),
  inviteOpen: $('invite-open'),
  guestState: $('guest-state'),
  padWrap: $('pad-wrap'),
  padLink: $('pad-link'),
  padCopy: $('pad-copy'),
  padPending: $('pad-pending'),
  releaseBtn: $('release-btn'),
  ownerCard: $('owner-card'),
  busyBtn: $('busy-btn'),
  installCard: $('install-card'),
  installBtn: $('install-btn'),
  installHelp: $('install-help'),
  installDismiss: $('install-dismiss'),
  installSheet: $('install-sheet'),
  installSteps: $('install-steps'),
  notifyWrap: $('notify-wrap'),
  notifyBtn: $('notify-btn'),
  notifyHint: $('notify-hint'),
  partyJoin: $('party-join'),
  partyJoinBtn: $('party-join-btn'),
  tailnetCard: $('tailnet-card'),
  tailnetTitle: $('tailnet-title'),
  tailnetSub: $('tailnet-sub'),
  tailnetActions: $('tailnet-actions'),
  tailnetCheck: $('tailnet-check'),
  tailnetContinue: $('tailnet-continue'),
  error: $('error'),
};

let current = null;
let tick = null;
let loading = false;
let pending = false;

function fmt(seconds) {
  const s = Math.max(0, Math.floor(Number(seconds) || 0));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const r = s % 60;
  return h > 0
    ? `${h}:${String(m).padStart(2, '0')}:${String(r).padStart(2, '0')}`
    : `${m}:${String(r).padStart(2, '0')}`;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
    ...options,
  });
  let data = {};
  try { data = await response.json(); } catch (_) {}
  if (response.status === 401) {
    window.location.href = '/login';
    throw new Error('Sign in required');
  }
  if (!response.ok) {
    throw new Error(data.message || data.error || `Request failed (${response.status})`);
  }
  return data;
}

function showError(message) {
  if (!message) {
    ui.error.hidden = true;
    ui.error.textContent = '';
    return;
  }
  ui.error.textContent = message;
  ui.error.hidden = false;
}

function setDot(state) {
  ui.dot.className = 'dot ' + (state || '');
}

// ── "notify me when it's free" ──
// The busy card can arm a wish; the page's own /api/state poll settles it. No
// server work: while this tab lives the poll is the timer, and a closed tab or
// a sleeping phone is out of reach — which is what the hint text promises.
const WISH_KEY = 'playlinkFreeWish';
const NOTIFY_ICON = '/app-icon/icon-192.png';

function readWish() {
  try {
    const raw = localStorage.getItem(WISH_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch (_) { return null; }
}

function writeWish(wish) {
  try {
    if (wish) localStorage.setItem(WISH_KEY, JSON.stringify(wish));
    else localStorage.removeItem(WISH_KEY);
  } catch (_) { /* private mode: the wish just does not survive a reload */ }
}

function notifySupported() {
  return typeof Notification !== 'undefined';
}

function permissionState() {
  try { return Notification.permission; } catch (_) { return 'denied'; }
}

function showFreeNotification() {
  const title = "The PS5 is free";
  const options = {
    body: 'The console is free now — open Playlink to claim it.',
    icon: NOTIFY_ICON,
    badge: NOTIFY_ICON,
    // One tag across tabs, so two open app tabs cannot double-tap.
    tag: 'playlink-free',
    data: { url: '/' },
  };
  // iOS has no Notification constructor: only a service worker can post one
  // there, so prefer the registration and fall back to the constructor.
  const fallback = () => {
    try {
      const note = new Notification(title, options);
      note.onclick = () => {
        try { window.focus(); } catch (_) {}
        note.close();
      };
    } catch (_) { /* permission revoked since the wish was armed */ }
  };
  if (!navigator.serviceWorker || !navigator.serviceWorker.getRegistration) return fallback();
  navigator.serviceWorker.getRegistration()
    .then((reg) => (reg ? reg.showNotification(title, options) : Promise.reject(new Error('no worker'))))
    .catch(fallback);
}

// Runs on every poll. A wish the visitor satisfies themselves is dropped
// without a notification; owner_busy and in-use states never fire.
function settleWish(claim, state) {
  if (!readWish()) return;
  if (claim && claim.mine) {
    writeWish(null);
    return;
  }
  if (claim) return;                        // somebody is still playing
  if (state === 'free' || state === 'asleep') {
    writeWish(null);                        // clear first: never fire twice
    showFreeNotification();
  }
}

function renderNotify(data) {
  if (!ui.notifyWrap) return;
  const claim = (data && data.claim) || null;
  const state = ((data && data.console) || {}).state || '';
  const mine = !!(claim && claim.mine);
  const claimable = !claim && (state === 'free' || state === 'asleep');
  // The owner marked the console busy themselves: telling them it is busy back
  // is the same noise as the owner card they already get.
  const ownMarker = !!(data && data.me && data.me.owner && data.owner_busy);
  const show = notifySupported() && !mine && !claimable && !ownMarker;
  ui.notifyWrap.hidden = !show;
  if (!show) return;
  const wish = readWish();
  const blocked = permissionState() === 'denied';
  ui.notifyBtn.textContent = wish
    ? 'Notifications on — tap to turn off'
    : "Notify me when it's free";
  ui.notifyHint.hidden = !wish && !blocked;
  ui.notifyHint.textContent = blocked
    ? 'This browser is blocking notifications for Playlink. Allow them in the site settings, then reload.'
    : wish
      ? "We'll tap you the moment the console is free. Keep this tab open — a closed tab cannot reach you."
      : '';
}

async function toggleWish() {
  if (readWish()) {
    writeWish(null);
    renderNotify(current);
    return;
  }
  // The prompt is only ever raised from this tap, never on page load.
  let permission = permissionState();
  if (permission === 'default') {
    try { permission = await Notification.requestPermission(); } catch (_) { permission = 'denied'; }
  }
  if (permission === 'granted') writeWish({ at: Date.now() });
  renderNotify(current);
}

// ── Tailscale-off notice ──
// The probe asks this device's WebRTC stack to gather a relay candidate from
// the configured TURN server (static/tailnet.js). 'off' means the stream cannot
// reach this device; anything else fails open. Spec: forge issue #243.
let tailnetTurn = null;
let tailnetStatus = 'unknown';      // 'unknown' | 'ok' | 'off'
let tailnetStarted = false;
let tailnetResolved = false;
let tailnetProbing = false;
let tailnetTimer = null;
let tailnetOnHome = false;          // server says LAN/tailnet: no relay needed

const TAILNET_TITLE = 'Turn on Tailscale to play';
const TAILNET_SUB = "Playlink loads without it, but the PS5 stream can't reach this device. Toggle Tailscale on, then tap Check again.";

function tailnetContinued() {
  const api = window.PlaylinkTailnet;
  return !!(api && api.continued && api.continued());
}

function tailnetBlocked() {
  return tailnetStatus === 'off' && !tailnetContinued() && !tailnetOnHome;
}

// Hold claim/join while the first probe is still in flight: on Safari an
// off-tailnet relay gather runs to the 6 s timeout, so a visitor on mobile
// data could otherwise claim (and wake the PS5) before the card shows.
// True only once a probe actually started — no TURN or a missing script fails open.
function tailnetChecking() {
  return tailnetStarted && !tailnetResolved && !tailnetContinued() && !tailnetOnHome;
}

function tailnetGate() {
  return tailnetBlocked() || tailnetChecking();
}

function renderTailnet() {
  if (!ui.tailnetCard) return;
  const checking = tailnetChecking();
  const blocked = tailnetBlocked();
  ui.tailnetCard.hidden = !(checking || blocked);
  if (!checking && !blocked) return;
  if (ui.tailnetTitle) ui.tailnetTitle.textContent = checking ? 'Checking Tailscale…' : TAILNET_TITLE;
  if (ui.tailnetSub) ui.tailnetSub.textContent = checking ? 'Making sure this device can reach the PS5 stream.' : TAILNET_SUB;
  if (ui.tailnetActions) ui.tailnetActions.hidden = checking;
}

function stopTailnetTimer() {
  if (tailnetTimer) { clearInterval(tailnetTimer); tailnetTimer = null; }
}

async function checkTailnet() {
  const api = window.PlaylinkTailnet;
  if (!api || !api.probe || !tailnetTurn || tailnetProbing || tailnetContinued() || tailnetOnHome) return;
  // Never toggle the Check again button's disabled state here: the silent
  // 15 s recheck would dim it (button:disabled opacity) for the probe's
  // duration and read as a slow blink on Safari, where a failed relay gather
  // runs to the 6 s timeout. tailnetProbing already blocks overlapping runs.
  tailnetProbing = true;
  let result = 'unknown';
  try { result = await api.probe(tailnetTurn); } catch (_) { result = 'unknown'; }
  tailnetProbing = false;
  const changed = result !== tailnetStatus || !tailnetResolved;
  tailnetResolved = true;
  tailnetStatus = result;
  if (result === 'off' && !tailnetContinued()) {
    if (!tailnetTimer) tailnetTimer = window.setInterval(() => { checkTailnet(); }, 15000);
  } else {
    stopTailnetTimer();
  }
  renderTailnet();
  if (changed) {
    if (current) render(current);
    loadParty();
  }
}

function maybeProbeTailnet() {
  const api = window.PlaylinkTailnet;
  if (tailnetStarted || !tailnetTurn || !api || !api.probe) return;
  if (tailnetOnHome) return;         // LAN/tailnet: no relay needed, no probe
  tailnetStarted = true;
  checkTailnet();
}

function render(data) {
  current = data;
  tailnetTurn = data.turn || null;
  const wasHome = tailnetOnHome;
  tailnetOnHome = !!data.on_home;
  if (tailnetOnHome) stopTailnetTimer();
  else if (wasHome) { tailnetStarted = false; tailnetResolved = false; }
  maybeProbeTailnet();
  const claim = data.claim;
  const console = data.console || {};
  const mine = !!(claim && claim.mine);
  const owner = !!(data.me && data.me.owner);

  // Settle an armed "notify me" wish before painting: the first poll that sees
  // the console free again is the notification.
  settleWish(claim, console.state);

  ui.userName.textContent = (data.me && data.me.name) || 'Player';
  // While your own session runs, "mark it busy" is advice against yourself.
  ui.ownerCard.hidden = !owner || mine;
  ui.busyBtn.textContent = data.owner_busy ? "I'm done" : "I'm using it";
  ui.busyBtn.dataset.busy = data.owner_busy ? '1' : '0';

  ui.sessionCard.hidden = !mine;
  ui.statusCard.hidden = mine;
  ui.claimActions.hidden = true;
  ui.claimHint.textContent = '';
  ui.inviteWrap.hidden = true;
  ui.padWrap.hidden = true;
  ui.padPending.hidden = true;
  ui.guestState.className = 'pill';
  ui.guestState.hidden = true;

  if (mine) {
    ui.dot.className = 'dot ' + (claim.state === 'live' ? 'busy' : '');
    ui.consoleLabel.textContent = claim.state === 'live' ? 'Session live' : 'Preparing session';
    ui.statusTitle.textContent = claim.holder ? `${claim.holder}'s session` : 'Your session';
    ui.statusSub.textContent = 'The PS5 is reserved for you while this session is open.';
    ui.sessionTitle.textContent =
      claim.state === 'live' ? 'Session live' :
      claim.state === 'closing' ? 'Closing session…' :
      'Waking the PS5…';
    ui.sessionSub.textContent =
      claim.state === 'live' ? (claim.mode === 'solo'
        ? ''
        : '') :
      claim.state === 'closing' ? 'The room is closing and the console is going back to sleep.' :
      'This usually takes about a minute. Do not close the app.';
    ui.timer.textContent = fmt(claim.remaining_s);

    const solo = claim.mode === 'solo';
    const live = claim.state === 'live';
    // Only a solo claim is capped; a party room has no clock to show.
    ui.timer.hidden = !solo || typeof claim.remaining_s !== 'number';

    // A solo session has no guest and no room: one device is the controller.
    if (solo) {
      const link = live ? (claim.pad_url || '') : '';
      ui.padWrap.hidden = !link;
      if (link) ui.padLink.href = link;
      ui.padPending.hidden = !(live && !link);
      ui.inviteWrap.hidden = true;
      ui.guestState.hidden = true;
    } else {
      ui.padWrap.hidden = true;
      ui.padPending.hidden = true;
      if (live && claim.invite) {
        if (ui.inviteLink) ui.inviteLink.href = claim.invite;
        if (ui.inviteOpen) ui.inviteOpen.dataset.url = claim.invite;
        ui.inviteWrap.hidden = false;
      }
      if (live) {
        ui.guestState.hidden = false;
        if (claim.guest_connected) {
          ui.guestState.textContent = 'Friends connected';
          ui.guestState.classList.add('live');
        } else if (claim.disconnect_grace_s !== null && claim.disconnect_grace_s !== undefined) {
          ui.guestState.textContent = `Friend disconnected — ${fmt(claim.disconnect_grace_s)} to reconnect`;
          ui.guestState.classList.add('warn');
        } else {
          ui.guestState.textContent = 'Waiting for friends';
        }
      } else {
        ui.guestState.hidden = true;
      }
    }
    ui.releaseBtn.disabled = claim.state === 'closing';
  } else if (claim) {
    setDot('busy');
    ui.consoleLabel.textContent = 'In use';
    // Anonymous on purpose: the person holding the console may be a friend on a
    // remote session, not the owner, and naming them tells the page's visitors
    // who is playing right now.
    ui.statusTitle.textContent = 'The PS5 is busy';
    ui.statusSub.textContent =
      'Someone is playing. The Claim PS5 button appears here the moment the console is free.';
    ui.claimHint.textContent = '';
  } else {
    const state = console.state || 'fault';
    setDot(state);
    ui.consoleLabel.textContent =
      state === 'free' ? 'Ready' :
      state === 'asleep' ? 'Console asleep' :
      state === 'owner_busy' ? 'Owner using it' :
      state === 'busy' ? 'In use' : 'Unavailable';
    ui.statusTitle.textContent =
      state === 'free' ? 'The PS5 is free' :
      state === 'asleep' ? 'The PS5 is asleep' :
      state === 'owner_busy' ? `${(current && current.owner_name) || 'The owner'} is using the PS5` :
      state === 'busy' ? 'The PS5 is in use' : 'Console unavailable';
    ui.statusSub.textContent =
      state === 'free' ? 'Claim it and Playlink wakes the console — you play on this device.' :
      state === 'asleep' ? 'Claim it and Playlink will wake the console for you.' :
      state === 'owner_busy' ? `${(current && current.owner_name) || 'The owner'} marked the console as busy. Check back later.` :
      state === 'busy' ? console.detail || 'A local game or Remote Play session is active.' :
      console.detail || 'Playlink cannot reach the console right now.';
    const allowed = state === 'free' || state === 'asleep';
    ui.claimActions.hidden = !allowed;
    ui.claimBtn.disabled = !allowed || pending || tailnetGate();
    if (ui.partyBtn) ui.partyBtn.disabled = !allowed || pending || tailnetGate();
    if (allowed) {
      // Same two buttons mean different things to the two people reading this:
      // the owner hosts on their own TV, a friend is a solo visitor or a guest.
      const owner = !!(current && current.me && current.me.owner);
      ui.claimHint.textContent = owner
        ? 'Claim PS5: you play here as Player 1.\n'
          + 'Play together: friends can join as players 2–4.'
        : 'Claim PS5: play solo — the console wakes and streams here.\n'
          + 'Play together: the owner hosts; you join with the link they send you.';
    }
  }

  if (!claim && data.last_error) {
    showError(`Last attempt: ${data.last_error}`);
  } else {
    showError('');
  }

  renderNotify(data);
  renderTailnet();
  if (ui.partyJoinBtn) ui.partyJoinBtn.disabled = tailnetGate();
}

function tickTimer() {
  if (!current || !current.claim || !current.claim.mine) return;
  const reward = current.claim;
  if (typeof reward.remaining_s !== 'number') return;
  reward.remaining_s = Math.max(0, reward.remaining_s - 1);
  ui.timer.textContent = fmt(reward.remaining_s);
}

async function load(quiet = false) {
  if (loading) return;
  loading = true;
  try {
    const data = await api('/api/state');
    render(data);
  } catch (error) {
    if (!quiet && error && error.message !== 'Sign in required') showError(error.message);
  } finally {
    loading = false;
  }
}

async function claim(mode) {
  if (pending || tailnetGate()) return;
  pending = true;
  ui.claimBtn.disabled = true;
  if (ui.partyBtn) ui.partyBtn.disabled = true;
  showError('');
  try {
    await api('/api/claim', { method: 'POST', body: JSON.stringify({ mode }) });
    await load();
  } catch (error) {
    showError(error.message);
  } finally {
    pending = false;
    if (current && current.claim) {
      ui.claimBtn.disabled = false;
      if (ui.partyBtn) ui.partyBtn.disabled = false;
    }
  }
}

async function release() {
  if (!window.confirm('End this session and put the PS5 back to sleep?')) return;
  ui.releaseBtn.disabled = true;
  showError('');
  try {
    await api('/api/release', { method: 'POST', body: '{}' });
    showError('');
    // Cleanup is asynchronous. A refresh can race the room/stream teardown;
    // do not turn a successful release into a red "Request failed" banner.
    await new Promise((resolve) => setTimeout(resolve, 900));
    await load(true);
  } catch (error) {
    showError(error.message);
  } finally {
    ui.releaseBtn.disabled = false;
  }
}

async function toggleBusy() {
  const busy = ui.busyBtn.dataset.busy !== '1';
  if (busy && !window.confirm('Mark the PS5 as yours? This ends any guest session.')) return;
  ui.busyBtn.disabled = true;
  showError('');
  try {
    await api('/api/owner-busy', { method: 'POST', body: JSON.stringify({ busy }) });
    await load();
  } catch (error) {
    showError(error.message);
  } finally {
    ui.busyBtn.disabled = false;
  }
}

function logout() {
  // /logout clears our session and hands off to the IdP's logout, so the
  // SSO session ends too and the next sign-in asks who you are.
  window.location.href = '/logout';
}

ui.claimBtn.addEventListener('click', () => claim('solo'));
if (ui.partyBtn) ui.partyBtn.addEventListener('click', () => claim('party'));
ui.releaseBtn.addEventListener('click', release);
ui.busyBtn.addEventListener('click', toggleBusy);
ui.logout.addEventListener('click', logout);
if (ui.notifyBtn) ui.notifyBtn.addEventListener('click', toggleWish);
if (ui.tailnetCheck) ui.tailnetCheck.addEventListener('click', () => { checkTailnet(); });
if (ui.tailnetContinue) ui.tailnetContinue.addEventListener('click', () => {
  if (window.PlaylinkTailnet && window.PlaylinkTailnet.setContinued) window.PlaylinkTailnet.setContinued();
  stopTailnetTimer();
  renderTailnet();
  if (current) render(current);
  loadParty();
});
// A friend's one tap into an open room. takeSeat() posts the free pad and
// navigates to the invite the app rewrote with this session's name.
if (ui.partyJoinBtn) {
  ui.partyJoinBtn.addEventListener('click', () => {
    const seat = Number(ui.partyJoinBtn.dataset.seat || 0);
    if (seat) takeSeat(seat, ui.partyJoinBtn);
  });
}

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}

// ── install to the home screen ──
// Chrome fires beforeinstallprompt once, early, so the event is captured here
// rather than when the card renders. Safari never fires it at all, which is why
// the manual steps exist: there the only install path is the browser menu.
const INSTALL_KEY = 'playlinkInstallDismissed';
let installPrompt = null;

function isStandalone() {
  return Boolean(window.matchMedia && window.matchMedia('(display-mode: standalone)').matches)
    || navigator.standalone === true;
}

function installDismissed() {
  try { return localStorage.getItem(INSTALL_KEY) === '1'; } catch (_) { return false; }
}

function looksLikeIOS() {
  return /iphone|ipad|ipod/i.test(navigator.userAgent)
    || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

// Button names are taken from the vendors' own help pages, not invented:
// Apple "Add a website icon to your Home Screen", Google Chrome "Install a web
// app" (Android + computer), Microsoft Edge "Install this site as an app".
function installPlatform() {
  if (looksLikeIOS()) return 'ios';
  if (/android/i.test(navigator.userAgent)) return 'android';
  return 'desktop';
}

function installSteps() {
  const platform = installPlatform();
  if (platform === 'ios') {
    return [
      'Open Playlink in Safari, then tap Share.',
      'Scroll down and tap Add to Home Screen.',
      'Turn on Open as Web App, then tap Add.'
    ];
  }
  if (platform === 'android') {
    return [
      'Tap More (⋮) next to the address bar.',
      'Tap Install and create shortcut.',
      'Tap Install.'
    ];
  }
  return [
    'Chrome: More (⋮) → Cast, save, and share → Install page as app…',
    'Edge: Settings and more (…) → Apps → Install this site as an app.',
    'Confirm Install.'
  ];
}

function renderInstall() {
  if (!ui.installCard) return;
  const show = !isStandalone() && !installDismissed();
  ui.installCard.hidden = !show;
  if (!show || !ui.installSteps) return;
  if (!ui.installSteps.children.length) {
    installSteps().forEach((text, index) => {
      const li = document.createElement('li');
      const n = document.createElement('span');
      n.className = 'n';
      n.textContent = String(index + 1);
      const label = document.createElement('span');
      label.textContent = text;
      li.append(n, label);
      ui.installSteps.append(li);
    });
  }
}

window.addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault();
  installPrompt = event;
  if (ui.installBtn) ui.installBtn.hidden = false;
});

window.addEventListener('appinstalled', () => {
  if (ui.installCard) ui.installCard.hidden = true;
});

if (ui.installBtn) ui.installBtn.addEventListener('click', async () => {
  if (!installPrompt) {
    if (ui.installSheet) ui.installSheet.hidden = false;
    return;
  }
  const prompt = installPrompt;
  installPrompt = null;
  try {
    prompt.prompt();
    const choice = await prompt.userChoice;
    if (choice && choice.outcome === 'accepted' && ui.installCard) ui.installCard.hidden = true;
  } catch (_) {
    if (ui.installSheet) ui.installSheet.hidden = false;
  }
});

if (ui.installHelp) ui.installHelp.addEventListener('click', () => {
  if (ui.installSheet) ui.installSheet.hidden = !ui.installSheet.hidden;
});

if (ui.installDismiss) ui.installDismiss.addEventListener('click', () => {
  try { localStorage.setItem(INSTALL_KEY, '1'); } catch (_) {}
  if (ui.installCard) ui.installCard.hidden = true;
});

renderInstall();

async function takeSeat(seat, btn) {
  if (tailnetGate()) return;
  if (btn) btn.disabled = true;
  try {
    const res = await fetch('/api/party/request', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ seat }),
    });
    const data = await res.json().catch(() => ({}));
    if (res.ok && data.url) {
      location.href = data.url;
      return;
    }
    showError(data.message || 'That pad is not free any more.');
  } catch (err) {
    showError('Could not reach the console.');
  } finally {
    if (btn) btn.disabled = tailnetGate();
  }
}

async function loadParty() {
  const card = $('party-card');
  if (!card) return;
  // A solo claim has no room: hide the block rather than offer a pad on it.
  if (current && current.claim && current.claim.mode === 'solo') {
    card.hidden = true;
    return;
  }
  try {
    const res = await fetch('/api/party/status', { headers: { Accept: 'application/json' } });
    if (!res.ok) return;
    const st = await res.json();
    card.hidden = !st.open;
    if (!st.open) return;
    const wrap = $('party-seats');
    wrap.innerHTML = '';
    (st.seats || []).forEach((seat) => {
      const chip = document.createElement('span');
      chip.className = 'pill seat' + (seat.state === 'taken' ? ' taken' : '');
      // The badge carries the player number (the brand's own marker); the label
      // is text, never HTML — a console profile name is not ours to trust.
      const n = document.createElement('b');
      n.className = 'seat-n';
      n.textContent = `P${seat.n}`;
      n.setAttribute('aria-hidden', 'true');
      const who = document.createElement('span');
      who.textContent = seat.state === 'taken' ? (seat.who || 'taken') : 'free';
      // The badge is decorative geometry: the chip's own label carries the
      // meaning for a screen reader instead of reading "P2Moss".
      chip.setAttribute('aria-label', `Player ${seat.n}: ${who.textContent}`);
      chip.append(n, who);
      wrap.appendChild(chip);
    });
    // The pads read as status for the host and as a door for a friend: one tap
    // posts /api/party/request, which mints the invite rewritten with the
    // session's own name, so there is nothing to type and no link to wait for.
    // The host never gets that button — seating himself as a guest costs him his
    // own TV pad — and the server refuses the call for the same reason.
    const holder = st.holder || 'Someone';
    const owner = !!(current && current.me && current.me.owner);
    const hosting = !!(current && current.claim && current.claim.mine);
    const freeSeat = (st.seats || []).find((seat) => seat.state === 'free');
    if (ui.partyJoin && ui.partyJoinBtn) {
      const canJoin = !hosting && Boolean(freeSeat);
      ui.partyJoin.hidden = !canJoin;
      if (canJoin) {
        ui.partyJoinBtn.dataset.seat = String(freeSeat.n);
        ui.partyJoinBtn.textContent = `Join as Player ${freeSeat.n}`;
        ui.partyJoinBtn.disabled = tailnetGate();
      }
    }
    $('party-title').textContent = `${holder} is playing`;
    $('party-sub').textContent = `${st.players_in || 0} on the console.`;
    // The host reads what to send; a friend reads what to do once they have it.
    // Every player name here comes from Pocket ID (holder) or from the console
    // profile the engine reports — nothing is typed into the code, and names are
    // escaped because a display name is user-controlled text.
    const esc = (value) => String(value == null ? '' : value).replace(/[&<>"']/g,
      (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
    const hostProfile = (current && current.claim && current.claim.profile) || holder;
    if ($('party-hint')) {
      $('party-hint').hidden = !owner;
      $('party-hint').innerHTML =
        'Friends open the link → <b>Play in this browser</b> (or the PS5Upload app) → enter a name → join.<br>'
        + 'At the TV profile picker: left to <b>Add User</b> → <b>Quick Play</b> → <b>✕</b>. Never pick '
        + `${esc(hostProfile)} — it ends your game.`;
    }
    const friendHint = $('party-hint-friend');
    if (friendHint) {
      friendHint.hidden = owner;
      // A friend with a free pad gets the one-tap path; with none free, saying so
      // beats an instruction they cannot follow.
      friendHint.textContent = (freeSeat && !hosting)
        ? `Tap Join as Player ${freeSeat.n} → the join page opens with your name already `
          + 'in it → Play in this browser (or the PS5Upload app).\n'
          + `At the TV picker: left to Add User → Quick Play → ✕. Never pick ${hostProfile} — `
          + `it ends ${holder}'s game.`
        : `No pad is free — ask ${holder} to tell you when one opens up.`;
    }
  } catch (err) { /* keep the last view */ }
}

function renderAs() {
  const el = $('session-as');
  if (!el) return;
  const claim = current && current.claim;
  const mine = !!(claim && claim.mine);
  // The console profile is the host's. A friend reading "you play as <host>"
  // is being told about somebody else's seat, so only the host sees this line.
  el.hidden = !mine || !claim.profile;
  if (!el.hidden) el.textContent = `You play on the PS5 as ${claim.profile}.`;
}

async function copyLink(url, btn, label) {
  if (!url || !btn) return;
  const was = btn.textContent;
  try {
    await navigator.clipboard.writeText(url);
    btn.textContent = 'Copied';
  } catch (_) {
    // Clipboard needs a secure context and a gesture; the link itself still
    // works, so say what happened instead of failing silently.
    btn.textContent = 'Copy failed';
  }
  setTimeout(() => { btn.textContent = was || label; }, 1600);
}

async function copyPadLink() {
  await copyLink(current && current.claim && current.claim.pad_url, ui.padCopy, 'Copy link');
}

async function copyInviteLink() {
  await copyLink(current && current.claim && current.claim.invite, ui.inviteCopy, 'Copy friend link');
}

if (ui.padCopy) ui.padCopy.addEventListener('click', copyPadLink);
if (ui.inviteCopy) ui.inviteCopy.addEventListener('click', copyInviteLink);
if (ui.inviteOpen) ui.inviteOpen.addEventListener('click', () => {
  const url = ui.inviteOpen.dataset.url;
  if (url) window.open(url, '_blank', 'noopener');
});

// Arriving from the landing page: /?claim=solo|party starts the claim without a
// second press. The parameter is stripped so a refresh does not claim again.
(async () => {
  const params = new URLSearchParams(location.search);
  const intent = (params.get('claim') || '').toLowerCase();
  if (intent !== 'solo' && intent !== 'party') return;
  params.delete('claim');
  const qs = params.toString();
  history.replaceState(null, '', location.pathname + (qs ? '?' + qs : ''));
  await load();
  renderAs();
  if (!current || !current.claim) await claim(intent);
})();

load().then(() => { renderAs(); });
loadParty();
tick = window.setInterval(() => { load().then(() => { renderAs(); }); }, 3000);
window.setInterval(loadParty, 5000);
window.setInterval(tickTimer, 1000);
window.addEventListener('visibilitychange', () => {
  if (!document.hidden) {
    load();
    if (!tailnetContinued()) checkTailnet();
  }
});
