// SPDX-License-Identifier: MIT
(function () {
  "use strict";

  const PANEL = "voice-comms-panel";
  const FRESH_MS = 3000;
  const fields = [
    "t", "v", "session", "seq", "at", "source", "state", "speakers", "muted",
    "deafened", "can_control", "level", "focus", "channel"
  ];
  const voiceStates = ["starting", "connected", "not_in_call", "needs_login", "unavailable", "denied"];
  const audioStates = ["starting", "unavailable", "active", "idle", "waiting"];
  const focusModes = ["off", "lower", "silence"];
  let linkId = null;
  let session = null;
  let receivedSeq = 0;
  let receivedAt = 0;
  let sentSeq = 0;
  let latest = null;
  let pending = null;
  let rendered = null;

  function exactFields(obj, keys) {
    return obj !== null && typeof obj === "object" && !Array.isArray(obj) &&
      Object.keys(obj).length === keys.length && keys.every(function (key) {
        return Object.prototype.hasOwnProperty.call(obj, key);
      });
  }

  function label(value) {
    return typeof value === "string" && value.length <= 64 &&
      value.trim().length > 0 && Array.from(value).length <= 32;
  }

  function displayLabel(text) {
    return text.replace(/[<>{}\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069]/g, "").trim();
  }

  function optionalBool(value) {
    return value === null || typeof value === "boolean";
  }

  function validSnapshot(data, now) {
    if (!exactFields(data, fields) || data.t !== "voice.state" || data.v !== 1 ||
        typeof data.session !== "string" || !/^[a-f0-9]{32}$/.test(data.session) ||
        !Number.isSafeInteger(data.seq) || data.seq <= receivedSeq ||
        !Number.isSafeInteger(data.at) || data.at <= 0 || data.at < receivedAt ||
        data.at > now || now - data.at > FRESH_MS ||
        !Array.isArray(data.speakers) || data.speakers.length > 3 ||
        !Array.from(data.speakers).every(label) || !optionalBool(data.muted) ||
        !optionalBool(data.deafened) || typeof data.can_control !== "boolean" ||
        (data.level !== null && (!Number.isInteger(data.level) || data.level < 0 || data.level > 100)) ||
        !focusModes.includes(data.focus) || (data.channel !== null && !label(data.channel))) {
      return false;
    }
    if (data.source === "audio") {
      return audioStates.includes(data.state) && (data.state !== "waiting" || data.level === null) && data.speakers.length === 0 && data.channel === null &&
        !data.can_control && data.muted === null && data.deafened === null;
    }
    return data.source === "voice" && voiceStates.includes(data.state) &&
      (!data.can_control || data.state === "connected");
  }

  function fresh(now) {
    return latest !== null && now >= latest.at && now - latest.at <= FRESH_MS;
  }

  function focusSource(state) {
    return state !== null && ["connected", "active", "idle", "waiting"].includes(state.state);
  }

  function micAvailable(state) {
    return callControls(state) && typeof state.muted === "boolean" &&
      (!state.muted || state.deafened === false);
  }

  function callControls(state) {
    return state !== null && state.source === "voice" && state.state === "connected" && state.can_control;
  }

  function render(now) {
    if (!fresh(now)) latest = null;
    const state = latest;
    const call = state !== null && state.source === "voice" && state.state === "connected";
    const audio = state !== null && state.source === "audio" && focusSource(state);
    const channel = call && state.channel !== null ? displayLabel(state.channel) : "";
    const speakers = call ? state.speakers.map(displayLabel).filter(Boolean) : [];

    let status = linkId === null ? "Companion disconnected" : "Waiting for current state";
    let activity = "";
    if (call) {
      status = channel ? "Discord call · " + channel : "Discord call";
      activity = speakers.length ? speakers.join(" · ") : "No active speakers";
    } else if (audio) {
      status = "Discord app audio";
      activity = state.state === "waiting" ? "Waiting for Discord audio" :
        state.state === "active" ? "Audio detected" : "Quiet";
    } else if (state !== null) {
      status = {
        starting: "Connecting to Discord",
        not_in_call: "No Discord call",
        needs_login: "Discord authorization needed",
        unavailable: state.source === "audio" ? "Discord app audio unavailable" : "Discord unavailable",
        denied: "Discord access denied"
      }[state.state];
    }

    let controlLine = audio ? "Includes notifications" : "";
    if (pending !== null && state !== null) {
      controlLine = pending.action.startsWith("focus_") ? "Radio focus requested" : "Waiting for Discord state";
    } else if (call) {
      const mic = state.muted === null ? "" : state.muted ? "Mic muted" : "Mic unmuted";
      const headset = state.deafened === null ? "" : state.deafened ? "Deafened" : "Deafen off";
      controlLine = [mic, headset].filter(Boolean).join(" · ");
    }

    const enableFocus = focusSource(state) && pending === null;
    const allowOff = session !== null && linkId !== null && (pending === null || pending.action !== "focus_off");
    const values = {
      status: status,
      activity: activity,
      "call.controls": controlLine,
      "audio.level": audio ? state.level : null,
      "mic.toggle": pending === null && micAvailable(state) ? state.muted : null,
      "headset.toggle": pending === null && callControls(state) ? state.deafened : null,
      "focus.label": allowOff || enableFocus ? "Radio focus" : "",
      "focus.off": allowOff ? state !== null && state.focus === "off" : null,
      "focus.lower": enableFocus ? state.focus === "lower" : null,
      "focus.silence": enableFocus ? state.focus === "silence" : null
    };
    const fingerprint = JSON.stringify(values);
    if (fingerprint !== rendered && vmfd.publish(values) !== false) rendered = fingerprint;
  }

  function reset(nextLink) {
    linkId = nextLink;
    session = null;
    receivedSeq = 0;
    receivedAt = 0;
    sentSeq = 0;
    latest = null;
    pending = null;
    render(Date.now());
  }

  vmfd.onLink(function (event) {
    if (!event) return;
    if (event.type === "open") {
      // The SDK directs sends to the current link. An open replaces the previous route.
      const local = event.local === true && Number.isSafeInteger(event.id) &&
        event.hello && event.hello.app === "Voice Comms";
      reset(local ? event.id : null);
      return;
    }
    if (linkId === null || event.id !== linkId) return;
    if (event.type === "close") {
      reset(null);
      return;
    }
    const now = Date.now();
    const data = event.data;
    if (event.type !== "message" || !validSnapshot(data, now) ||
        (session !== null && data.session !== session)) return;
    session = data.session;
    receivedSeq = data.seq;
    receivedAt = data.at;
    latest = { ...data, speakers: data.speakers.slice() };
    if (pending !== null && data.seq > pending.after && data.at > pending.sentAt) pending = null;
    render(now);
  });

  function requestedAction(name, state) {
    if (name === "focus_off") return pending && pending.action === "focus_off" ? null : "focus_off";
    if (pending !== null || state === null) return null;
    if (name === "mic_toggle" && micAvailable(state)) return state.muted ? "unmute" : "mute";
    if (name === "headset_toggle" && callControls(state) && typeof state.deafened === "boolean") {
      return state.deafened ? "undeafen" : "deafen";
    }
    if (name === "focus_lower" && focusSource(state) && state.focus !== "lower") return name;
    if (name === "focus_silence" && focusSource(state) && state.focus !== "silence") return name;
    return null;
  }

  vmfd.onCommand(function (command) {
    if (linkId === null || session === null || !command || command.panel !== PANEL ||
        (command.layout !== undefined && command.layout !== PANEL) ||
        (command.args !== undefined && !exactFields(command.args, [])) ||
        !Number.isSafeInteger(sentSeq + 1)) return;
    const now = Date.now();
    const action = requestedAction(command.name, fresh(now) ? latest : null);
    if (action === null) {
      render(now);
      return;
    }
    pending = { action: action, after: receivedSeq, sentAt: now };
    try {
      if (vmfd.link.send({ t: "voice.tap", v: 1, session: session, seq: ++sentSeq, sentAt: now, action: action }) === false) {
        reset(null);
        return;
      }
    } catch (_) {
      // Delivery is uncertain. Rebind on a new open event and never repeat this tap.
      reset(null);
      return;
    }
    render(now);
  });

  vmfd.onTick(function () { render(Date.now()); });
  vmfd.onShutdown(function () { reset(null); });
  reset(null);
})();
