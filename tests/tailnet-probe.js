#!/usr/bin/env node
/* Unit test for static/tailnet.js — the TURN relay probe contract, with a
 * fake RTCPeerConnection in a vm context (no browser, no network). */
'use strict';

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const SRC = fs.readFileSync(path.join(__dirname, '..', 'static', 'tailnet.js'), 'utf8');
const TURN = { urls: 'turn:relay.test:9444?transport=tcp', username: 'u', credential: 'p' };

function load(RTCPeerConnection) {
  const win = {};
  const ctx = { window: win, setTimeout, clearTimeout, Promise };
  if (RTCPeerConnection !== undefined) ctx.RTCPeerConnection = RTCPeerConnection;
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  assert.ok(win.PlaylinkTailnet && typeof win.PlaylinkTailnet.probe === 'function',
    'probe exported on window.PlaylinkTailnet');
  return win.PlaylinkTailnet;
}

// behavior: 'relay' | 'complete' | 'hang' | 'throw'
function fakePC(behavior) {
  return class FakePC {
    constructor(opts) {
      if (behavior === 'throw') throw new Error('boom');
      this.opts = opts;
      this.iceGatheringState = 'new';
      this.onicecandidate = null;
      this.onicegatheringstatechange = null;
      this.closed = false;
    }
    createDataChannel() {}
    createOffer() { return Promise.resolve({ type: 'offer', sdp: 'v=0' }); }
    setLocalDescription() {
      if (behavior === 'relay') {
        setTimeout(() => {
          this.iceGatheringState = 'gathering';
          if (this.onicecandidate) {
            this.onicecandidate({ candidate: {
              candidate: 'candidate:1 1 udp 2122260223 10.0.0.5 54321 typ relay raddr 0.0.0.0 rport 0',
            } });
          }
        }, 5);
      } else if (behavior === 'complete') {
        setTimeout(() => {
          this.iceGatheringState = 'complete';
          if (this.onicegatheringstatechange) this.onicegatheringstatechange();
        }, 5);
      }
      return Promise.resolve();
    }
    close() { this.closed = true; }
  };
}

(async () => {
  let t = load(fakePC('relay'));
  assert.strictEqual(await t.probe(TURN, 1000), 'ok');
  console.log('PASS relay candidate -> ok');

  t = load(fakePC('complete'));
  assert.strictEqual(await t.probe(TURN, 1000), 'off');
  console.log('PASS gathering complete without relay -> off');

  t = load(fakePC('hang'));
  const started = Date.now();
  assert.strictEqual(await t.probe(TURN, 60), 'off');
  assert.ok(Date.now() - started >= 45, 'waited for the timeout');
  console.log('PASS no relay before timeout -> off');

  t = load(fakePC('throw'));
  assert.strictEqual(await t.probe(TURN, 1000), 'unknown');
  console.log('PASS constructor throw -> unknown');

  t = load(undefined);
  assert.strictEqual(await t.probe(TURN, 1000), 'unknown');
  console.log('PASS no RTCPeerConnection -> unknown');

  t = load(fakePC('relay'));
  assert.strictEqual(await t.probe(null, 1000), 'unknown');
  assert.strictEqual(await t.probe({}, 1000), 'unknown');
  console.log('PASS missing TURN config -> unknown');

  console.log('ALL TAILNET PROBE TESTS PASSED');
})().catch((err) => {
  console.error('FAIL:', err && err.message ? err.message : err);
  process.exit(1);
});
