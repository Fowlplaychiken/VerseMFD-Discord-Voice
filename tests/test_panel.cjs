// SPDX-License-Identifier: MIT
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const moduleRoot = path.join(__dirname, "..", "module", "voice-comms");
const source = fs.readFileSync(path.join(moduleRoot, "main.js"), "utf8");
const panel = "voice-comms-panel";
const session = "0123456789abcdef".repeat(2);
const secondSession = "fedcba9876543210".repeat(2);

function fixture(send = () => true) {
  let now = 1_800_000_000_000;
  let sequence = 0;
  const published = [];
  const sent = [];
  const events = {};
  const copy = data => JSON.parse(JSON.stringify(data));
  vm.runInNewContext(source, {
    Date: { now: () => now },
    vmfd: {
      onLink: handler => { events.link = handler; },
      onCommand: handler => { events.command = handler; },
      onTick: handler => { events.tick = handler; },
      onShutdown: handler => { events.shutdown = handler; },
      publish: data => published.push(copy(data)),
      link: { send: data => { sent.push(copy(data)); return send(); } }
    }
  }, { timeout: 1000 });

  const open = (overrides = {}) => {
    events.link({ type: "open", id: 1, local: true, hello: { app: "Voice Comms" }, ...overrides });
  };
  function frame(overrides = {}) {
    return {
      t: "voice.state", v: 1, session, seq: ++sequence, at: now, source: "voice",
      state: "connected", speakers: ["Pilot A"], muted: false, deafened: false,
      can_control: true, level: null, focus: "off", channel: "Crew",
      ...overrides
    };
  }
  function push(data, id = 1) {
    events.link({ type: "message", id, data });
  }
  function audio(overrides = {}) {
    return frame({
      source: "audio", state: "active", speakers: [], can_control: false, channel: null,
      muted: null, deafened: null, level: 64, ...overrides
    });
  }
  function tap(name, overrides = {}) {
    events.command({ panel, layout: panel, name, args: {}, ...overrides });
  }
  function advance(ms, tick = true) {
    now += ms;
    if (tick) events.tick();
  }
  return { now: () => now, open, frame, push, audio, tap, advance, sent, published, events,
    value: () => published.at(-1) };
}

test("module exposes a single native compact panel with only link and publish permissions", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(moduleRoot, "module.json"), "utf8"));
  const manifestPaths = new Set(manifest.values.map(value => value.path));
  const panelRoot = path.join(moduleRoot, "panels");
  const standalone = fs.readdirSync(panelRoot).filter(name => (
    fs.existsSync(path.join(panelRoot, name, "panel.json"))
  ));
  assert.deepEqual(standalone, [panel]);
  const layout = JSON.parse(fs.readFileSync(path.join(panelRoot, standalone[0], "panel.json"), "utf8"));
  assert.equal(manifest.id, "voice-comms");
  assert.equal(manifest.name, "Voice Comms");
  assert.equal(manifest.version, "0.1.0");
  assert.equal(manifest.license, "MIT");
  assert.equal(manifest.api, 1);
  assert.deepEqual(manifest.permissions, { link: true, publish: true });
  assert.equal(layout.id, panel);
  assert.equal(layout.format, 3);
  assert.equal(layout.license, "MIT");
  assert.ok(fs.existsSync(path.join(moduleRoot, manifest.icon)));
  assert.ok(fs.existsSync(path.join(moduleRoot, manifest.run.script)));
  assert.match(fs.readFileSync(path.join(moduleRoot, "LICENSE"), "utf8"), /^MIT License/);
  assert.deepEqual(new Set(Object.keys(fixture().value())), manifestPaths);
  for (const [, bound] of JSON.stringify(layout).matchAll(/plugins\.voice-comms\.([a-z.]+)/g)) {
    assert.ok(manifestPaths.has(bound), `${bound} is declared`);
  }
  const buttons = layout.widgets.filter(widget => widget.type === "button");
  assert.deepEqual(buttons.map(widget => widget.tap[0].command), [
    "mic_toggle", "headset_toggle", "focus_off", "focus_lower", "focus_silence"
  ]);
  for (const widget of layout.widgets) {
    const [x, y, w, h] = widget.rect;
    assert.ok(x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= 1 && y + h <= 1);
  }
  for (const button of buttons) {
    assert.equal(button.unavailable, "hide");
    assert.ok(button.rect[2] >= 0.3 && button.rect[3] >= 0.2);
    assert.equal(button.tap[0].plugin, manifest.id);
  }
});

test("only a local Voice Comms link can reveal activity or send a tap", () => {
  const app = fixture();
  app.open({ local: false });
  app.push(app.frame());
  app.open({ local: 1 });
  app.push(app.frame());
  app.open({ hello: { app: "Wingman Controls" } });
  app.push(app.frame());
  app.open({ id: "1" });
  app.push(app.frame());
  app.tap("focus_off");
  assert.equal(app.value().status, "Companion disconnected");
  assert.deepEqual(app.sent, []);

  app.open();
  app.push(app.frame(), 88);
  assert.equal(app.value().status, "Waiting for current state");
  app.push(app.frame());
  assert.equal(app.value().status, "Discord call · Crew");
  assert.equal(app.value().activity, "Pilot A");
  app.open({ id: 2, local: false });
  app.tap("mic_toggle");
  assert.equal(app.value().activity, "");
  assert.deepEqual(app.sent, []);
});

test("reconnect drops names and invalidates the old link, session and outgoing sequence", () => {
  const app = fixture();
  app.open();
  app.push(app.frame());
  app.tap("focus_lower");
  assert.equal(app.sent[0].seq, 1);

  app.open({ id: 2 });
  app.push(app.frame(), 1);
  app.events.link({ type: "close", id: 1 });
  assert.equal(app.value().activity, "");
  app.push(app.frame({ session: secondSession, seq: 1, speakers: ["Pilot B"] }), 2);
  assert.equal(app.value().activity, "Pilot B");
  app.push(app.frame({ speakers: ["Wrong session"] }), 2);
  app.tap("headset_toggle");
  assert.equal(app.value().activity, "Pilot B");
  assert.deepEqual(app.sent[1], {
    t: "voice.tap", v: 1, session: secondSession, seq: 1, sentAt: app.now(), action: "deafen"
  });
  app.events.link({ type: "close", id: 2 });
  assert.equal(app.value().activity, "");
  assert.equal(app.value()["focus.off"], null);
});

test("malformed and out-of-order snapshots do not replace last accepted state", () => {
  const app = fixture();
  app.open();
  app.push(app.frame());
  const supplied = [
    { seq: 1 }, { v: 2 }, { t: "voice.tap" }, { session: session.toUpperCase() },
    { session: secondSession }, { at: app.now() + 1 }, { at: app.now() - 3001 },
    { at: app.now() - 1 }, { state: "active" }, { source: "microphone" },
    { can_control: 1 }, { muted: 0 }, { deafened: undefined }, { level: 101 },
    { speakers: ["A", "B", "C", "D"] }, { speakers: ["X".repeat(33)] },
    { channel: "Y".repeat(33) }, { focus: "toggle" }, { payload: "extra" }
  ];
  for (const invalid of supplied) {
    const before = app.published.length;
    app.push(app.frame({ speakers: ["Reject me"], ...invalid }));
    assert.equal(app.published.length, before, JSON.stringify(invalid));
  }
  const missing = app.frame();
  delete missing.level;
  app.push(missing);
  assert.equal(app.value().activity, "Pilot A");
});

test("voice names are bounded by Unicode characters and rendered as plain text", () => {
  const app = fixture();
  app.open();
  app.push(app.frame({ speakers: ["🚀".repeat(32), "A<{ce}>", "\u202eFlight"], channel: "Crew" }));
  assert.equal(app.value().activity, "🚀".repeat(32) + " · Ace · Flight");
  const previous = app.value();
  app.push(app.frame({ speakers: ["🚀".repeat(33)] }));
  assert.deepEqual(app.value(), previous);
});

test("radio focus can be armed before Windows has a Discord audio session", () => {
  const app = fixture();
  app.open();
  app.push(app.audio({ state: "waiting", level: null }));
  assert.equal(app.value().activity, "Waiting for Discord audio");
  assert.equal(app.value()["mic.toggle"], null);
  assert.equal(app.value()["audio.level"], null);
  app.tap("focus_lower");
  assert.equal(app.sent.at(-1).action, "focus_lower");
});

test("audio mode only publishes Discord app audio and level, with no voice actions", () => {
  const app = fixture();
  app.open();
  app.push(app.frame());
  app.push(app.audio());
  assert.equal(app.value().status, "Discord app audio");
  assert.equal(app.value().activity, "Audio detected");
  assert.equal(app.value()["audio.level"], 64);
  assert.equal(app.value()["mic.toggle"], null);
  assert.equal(app.value()["headset.toggle"], null);
  app.tap("mic_toggle");
  app.tap("headset_toggle");
  app.tap("unmute");
  assert.deepEqual(app.sent, []);
  for (const forbidden of [
    { channel: "Wrong" }, { speakers: ["Wrong"] }, { can_control: true }, { muted: false }, { deafened: false }
  ]) app.push(app.audio({ level: 2, ...forbidden }));
  assert.equal(app.value()["audio.level"], 64);
  app.push(app.audio({ state: "idle", level: 0 }));
  assert.equal(app.value().activity, "Quiet");
  assert.equal(app.value()["audio.level"], 0);
});

test("read-only and disconnected-from-call voice states never allow voice actions or show stale names", () => {
  const app = fixture();
  app.open();
  app.push(app.frame({ can_control: false }));
  assert.equal(app.value().activity, "Pilot A");
  app.tap("mic_toggle");
  app.tap("headset_toggle");
  app.push(app.frame({ state: "not_in_call", can_control: false }));
  assert.equal(app.value().status, "No Discord call");
  assert.equal(app.value().activity, "");
  app.tap("focus_lower");
  app.tap("focus_silence");
  assert.deepEqual(app.sent, []);
  app.tap("focus_off");
  assert.equal(app.sent[0].action, "focus_off");
});

test("mic and headset toggles derive explicit actions from fresh authoritative state", () => {
  const app = fixture();
  app.open();
  app.push(app.frame());
  app.tap("mic_toggle", { panel: "other-panel" });
  app.tap("mic_toggle", { layout: "other-layout" });
  app.tap("mic_toggle", { args: { action: "unmute" } });
  app.tap("mute");
  assert.deepEqual(app.sent, []);
  app.tap("mic_toggle");
  assert.deepEqual(app.sent[0], { t: "voice.tap", v: 1, session, seq: 1, sentAt: app.now(), action: "mute" });
  assert.equal(app.value()["mic.toggle"], null);
  assert.equal(app.value()["call.controls"], "Waiting for Discord state");
  app.tap("mic_toggle");
  app.tap("headset_toggle");
  app.push(app.frame({ muted: true })); // Same-millisecond update cannot settle the pending tap.
  app.tap("mic_toggle");
  assert.equal(app.sent.length, 1);

  app.advance(1000);
  app.push(app.frame({ muted: true }));
  app.tap("mic_toggle");
  app.advance(1000);
  app.push(app.frame({ muted: false }));
  app.tap("headset_toggle");
  app.advance(1000);
  app.push(app.frame({ muted: true, deafened: true }));
  app.tap("mic_toggle"); // Discord disallows unmute while deafened.
  app.tap("headset_toggle");
  assert.deepEqual(app.sent.map(item => item.action), ["mute", "unmute", "deafen", "undeafen"]);
  assert.deepEqual(app.sent.map(item => item.seq), [1, 2, 3, 4]);
});

test("radio focus mode selection stays authoritative and Off can supersede a pending change", () => {
  const app = fixture();
  app.open();
  app.push(app.audio());
  app.tap("focus_silence");
  assert.equal(app.value()["focus.silence"], null);
  assert.equal(app.value()["focus.off"], true);
  app.tap("focus_lower");
  app.tap("focus_off");
  app.tap("focus_off");
  assert.deepEqual(app.sent.map(item => item.action), ["focus_silence", "focus_off"]);
  app.advance(1000);
  app.push(app.audio({ focus: "lower" }));
  assert.equal(app.value()["focus.lower"], true);
  assert.equal(app.value()["focus.off"], false);
  app.tap("focus_lower");
  assert.equal(app.sent.length, 2);
});

test("staleness clears data and blocks taps even if a tick was delayed, with Off still available", () => {
  const app = fixture();
  app.open();
  app.push(app.frame());
  app.advance(3000);
  assert.equal(app.value().activity, "Pilot A");
  app.advance(1, false);
  app.tap("mic_toggle");
  assert.equal(app.value().status, "Waiting for current state");
  assert.equal(app.value().activity, "");
  assert.equal(app.value()["mic.toggle"], null);
  assert.equal(app.value()["focus.lower"], null);
  app.tap("focus_silence");
  app.tap("focus_off");
  assert.deepEqual(app.sent.map(item => item.action), ["focus_off"]);
  app.advance(1000);
  app.push(app.frame());
  assert.equal(app.value().status, "Discord call · Crew");
  assert.equal(app.value()["mic.toggle"], false);
  app.advance(3001);
  assert.equal(app.value().activity, "");
});

test("a rejected or uncertain send disconnects and does not retry", () => {
  for (const fail of [() => false, () => { throw Error("link lost"); }]) {
    const app = fixture(fail);
    app.open();
    app.push(app.frame());
    app.tap("mic_toggle");
    assert.equal(app.value().status, "Companion disconnected");
    app.advance(1000);
    app.push(app.frame());
    app.tap("mic_toggle");
    app.tap("focus_off");
    assert.equal(app.sent.length, 1);
  }
});

test("shutdown drops all transient panel values", () => {
  const app = fixture();
  app.open();
  app.push(app.frame());
  app.events.shutdown();
  assert.equal(app.value().status, "Companion disconnected");
  assert.equal(app.value().activity, "");
  app.tap("focus_off");
  assert.deepEqual(app.sent, []);
});
