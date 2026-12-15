/* Playlink — can this device reach the TURN relay?
 *
 * The stream only reaches a remote device through the coturn relay on the
 * tailnet. A fetch probe cannot answer that: Chrome's Local Network Access
 * spec treats 100.64.0.0/10 as a local-network address (permission prompt or
 * block from a public origin) and the page CSP keeps connect-src on the app
 * origin. WebRTC ICE is outside both, so this asks the relay the way the stream
 * does: an ICE gathering pass with `iceTransportPolicy: 'relay'` and the app's
 * TURN entry. A `typ relay` candidate means the path works; gathering
 * completing with none (or the timeout) means Tailscale is off.
 *
 * Result contract: 'ok' (relay reachable), 'off' (no relay candidate),
 * 'unknown' (no TURN configured, no WebRTC, or the constructor threw).
 * Callers warn only on 'off' — fail open everywhere else.
 *
 * Loaded by the app page (app.js calls PlaylinkTailnet.probe) and injected
 * into the engine-served /join/ and /pad pages, where window.__playlinkTurn
 * is present and the gate below installs itself.
 */
(function () {
  'use strict';

  var CONTINUE_KEY = 'playlinkTailnetContinue';
  var RECHECK_MS = 15000;
  var TIMEOUT_MS = 6000;

  // The Continue-anyway choice is per tab: a new tab gates again.
  function continued() {
    try { return sessionStorage.getItem(CONTINUE_KEY) === '1'; } catch (e) { return false; }
  }

  function setContinued() {
    try { sessionStorage.setItem(CONTINUE_KEY, '1'); } catch (e) { /* private mode */ }
  }

  function probe(turn, timeoutMs) {
    timeoutMs = timeoutMs || TIMEOUT_MS;
    if (!turn || !turn.urls) return Promise.resolve('unknown');
    if (typeof RTCPeerConnection !== 'function') return Promise.resolve('unknown');
    return new Promise(function (resolve) {
      var done = false;
      var pc = null;
      var timer = null;
      function finish(result) {
        if (done) return;
        done = true;
        if (timer) clearTimeout(timer);
        try { if (pc) pc.close(); } catch (e) { /* already closed */ }
        resolve(result);
      }
      try {
        pc = new RTCPeerConnection({
          iceServers: [{
            urls: turn.urls,
            username: turn.username || '',
            credential: turn.credential || '',
          }],
          iceTransportPolicy: 'relay',
        });
      } catch (e) {
        resolve('unknown');
        return;
      }
      timer = setTimeout(function () { finish('off'); }, timeoutMs);
      pc.onicecandidate = function (event) {
        var text = event && event.candidate && event.candidate.candidate;
        if (text && / typ relay\b/.test(text)) finish('ok');
      };
      pc.onicegatheringstatechange = function () {
        if (pc.iceGatheringState === 'complete') finish('off');
      };
      try {
        pc.createDataChannel('tailnet-probe');
        pc.createOffer().then(function (offer) {
          return pc.setLocalDescription(offer);
        }).catch(function () { finish('off'); });
      } catch (e) {
        finish('unknown');
      }
    });
  }

  window.PlaylinkTailnet = { probe: probe, continued: continued, setContinued: setContinued };

  // ── engine-served pages (/join/, /pad) ──────────────────────────────────
  // The server injects window.__playlinkTurn and this script; build the gate
  // in a shadow root so the engine page's CSS cannot reach it.
  if (typeof window.__playlinkTurn === 'undefined') return;
  // LAN/tailnet visitor: the server marked this request on_home — the stream
  // needs no relay, so never gate or probe here.
  if (window.__playlinkOnHome) return;
  if (continued()) return;
  if (!window.__playlinkTurn || !window.__playlinkTurn.urls) return;
  if (typeof RTCPeerConnection !== 'function') return;

  function installGate(turn) {
    var host = document.createElement('div');
    host.id = 'playlink-tailnet-gate';
    host.style.cssText = 'all:initial;position:fixed;inset:0;z-index:2147483000;display:none;';
    (document.body || document.documentElement).appendChild(host);
    var root = host.attachShadow ? host.attachShadow({ mode: 'open' }) : host;
    root.innerHTML =
      '<style>' +
      '@font-face{font-family:"Rubik";font-style:normal;font-weight:300 900;font-display:swap;' +
      'src:url("/static/fonts/rubik-latin.woff2") format("woff2");}' +
      '.box{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;padding:20px;' +
      'background:#171715;color:#F3F0EA;font-family:"Rubik",system-ui,-apple-system,"Segoe UI",sans-serif;' +
      'font-size:15px;line-height:1.5;}' +
      '.card{width:min(100%,440px);background:#22221F;border:1px solid rgba(242,138,50,.34);' +
      'border-radius:20px;padding:22px;box-shadow:inset 0 1px 0 rgba(243,240,234,.035);}' +
      'h2{margin:0;font-size:21px;line-height:1.2;letter-spacing:-.015em;font-weight:600;}' +
      '.sub{margin:10px 0 0;color:#A6A098;font-size:14px;line-height:1.55;}' +
      '.actions{margin-top:20px;display:flex;align-items:center;gap:10px;flex-wrap:wrap;}' +
      '.check{appearance:none;border:1px solid rgba(243,240,234,.16);border-radius:12px;' +
      'background:#2B2925;color:#F3F0EA;padding:12px 18px;min-height:46px;font:inherit;font-size:15px;' +
      'font-weight:600;cursor:pointer;}' +
      '.check:hover{background:#35322D;}' +
      '.check:disabled{cursor:not-allowed;opacity:.45;}' +
      '.continue{appearance:none;border:0;background:none;color:#A6A098;padding:6px 0;font:inherit;' +
      'font-size:13px;font-weight:500;cursor:pointer;}' +
      '.continue:hover{color:#F3F0EA;}' +
      '[hidden]{display:none!important;}' +
      '</style>' +
      '<div class="box"><div class="card" role="dialog" aria-modal="true" ' +
      'aria-labelledby="playlink-tailnet-title">' +
      '<h2 id="playlink-tailnet-title">Turn on Tailscale to play</h2>' +
      '<p class="sub">Playlink loads without it, but the PS5 stream can\'t reach this device. ' +
      'Toggle Tailscale on, then tap Check again.</p>' +
      '<div class="actions"><button class="check" type="button">Check again</button>' +
      '<button class="continue" type="button">Continue anyway</button></div>' +
      '</div></div>';
    var checkBtn = root.querySelector('.check');
    var continueBtn = root.querySelector('.continue');
    var titleEl = root.querySelector('#playlink-tailnet-title');
    var subEl = root.querySelector('.sub');
    var actionsEl = root.querySelector('.actions');
    var warnTitle = titleEl.textContent;
    var warnSub = subEl.textContent;
    var probing = false;

    function hide() { host.style.display = 'none'; }
    function show() { host.style.display = 'block'; }

    // The overlay goes up in this "checking" state while the first probe runs:
    // on Safari an off-tailnet relay gather runs to the 6 s timeout, and the
    // join page would otherwise be usable before the gate could show.
    function showChecking() {
      titleEl.textContent = 'Checking Tailscale…';
      subEl.textContent = 'Making sure this device can reach the PS5 stream.';
      actionsEl.hidden = true;
    }
    function showWarning() {
      titleEl.textContent = warnTitle;
      subEl.textContent = warnSub;
      actionsEl.hidden = false;
    }

    function run() {
      if (probing || continued()) return;
      // Don't touch checkBtn.disabled around background probes: its opacity
      // drop would blink for as long as the probe runs (the 6 s timeout).
      probing = true;
      probe(turn).then(function (result) {
        probing = false;
        if (result === 'off' && !continued()) { showWarning(); show(); }
        else hide();
      });
    }

    checkBtn.addEventListener('click', function () { showChecking(); run(); });
    continueBtn.addEventListener('click', function () {
      setContinued();
      hide();
    });
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden && !continued()) run();
    });
    window.setInterval(function () {
      if (host.style.display !== 'none' && !continued()) run();
    }, RECHECK_MS);
    showChecking();
    show();
    run();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { installGate(window.__playlinkTurn); });
  } else {
    installGate(window.__playlinkTurn);
  }
})();
