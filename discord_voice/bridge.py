# SPDX-License-Identifier: GPL-3.0-only
"""One local VerseMFD session. Push state changes and expire missing sources."""

from __future__ import annotations

import asyncio
import json
import secrets
import time
import unicodedata

from . import link, meter, rpc


_MAX_AGE = 2.6
_TAP_AGE_MS = 2000
_TAP = frozenset(("t", "v", "session", "seq", "sentAt", "action"))
_AUDIO = frozenset(("starting", "active", "idle", "waiting", "unavailable"))
_CALL = frozenset(("starting", "connected", "not_in_call", "needs_login", "denied", "unavailable"))
_FOCUS = {"focus_off": "off", "focus_lower": "lower", "focus_silence": "silence"}
_TICK = 0.15


def _title(value):
    if not isinstance(value, str):
        return None
    safe = "".join(c for c in value[:256] if c not in "<>{}" and unicodedata.category(c)[0] != "C")
    return " ".join(safe.split())[:32].rstrip() or None


def _blank(state="unavailable"):
    return dict(state=state, speakers=[], channel=None, muted=None, deafened=None,
                can_control=False, level=None)


def _reading(source, raw):
    """Only the selected adapter's explicit fields may reach the screen."""
    state = raw.get("state") if type(raw) is dict else None
    if type(state) is not str or state not in (_AUDIO if source == "audio" else _CALL):
        return _blank()
    result = _blank(state)
    if source == "audio" and state in ("active", "idle"):
        level = raw.get("level")
        if (type(level) is not int or not 0 <= level <= 100 or
                raw.get("active") is not (state == "active")):
            return _blank()
        result["level"] = level
    elif source == "voice" and state == "connected":
        labels = raw.get("speakers")
        if type(labels) is not list:
            return _blank()
        result["channel"] = _title(raw.get("channel"))
        result["speakers"] = [s for label in labels[:3] if (s := _title(label))]
        for key in ("muted", "deafened"):
            result[key] = raw.get(key) if type(raw.get(key)) is bool else None
        result["can_control"] = raw.get("can_control") is True
    return result


class Commands(asyncio.Queue):
    """Do not queue another tap behind a command waiting for Discord."""

    def __init__(self):
        super().__init__(maxsize=1)
        self.busy = False

    def put_nowait(self, item):
        if self.busy:
            raise asyncio.QueueFull
        super().put_nowait(item)
        self.busy = True

    def task_done(self):
        super().task_done()
        self.busy = False


class Session:
    def __init__(self, source, *, clock=time.monotonic):
        if source not in ("audio", "voice"):
            raise ValueError("Choose one audio or voice source.")
        self.source = source
        self.clock = clock
        self.key = secrets.token_hex(16)
        self.received = self.sent = 0
        self.last_tap = 0
        self.commands = Commands()
        self.mode = "off"
        self.updated = clock()
        self.reading = _blank("starting")

    def report(self, raw):
        self.updated = self.clock()
        self.reading = _reading(self.source, raw)

    def current(self):
        if not 0 <= self.clock() - self.updated <= _MAX_AGE:
            return _blank()
        return self.reading

    def radio(self):
        data = self.current()
        if data["state"] == "active" or data["speakers"]:
            return self.mode
        return "off"

    def apply(self, text, now_ms):
        try:
            event = link._object(text)
        except (link._Invalid, ValueError, RecursionError):
            return False
        if (set(event) != _TAP or event["t"] != "voice.tap" or type(event["v"]) is not int
                or event["v"] != 1 or event["session"] != self.key
                or type(event["seq"]) is not int or event["seq"] != self.received + 1
                or type(event["sentAt"]) is not int or type(event["action"]) is not str):
            return False
        self.received = event["seq"]
        stamp, action = event["sentAt"], event["action"]
        if stamp < self.last_tap or not 0 <= now_ms - stamp <= _TAP_AGE_MS:
            return False
        self.last_tap = stamp
        data = self.current()
        if action in _FOCUS:
            if action != "focus_off" and data["state"] not in ("connected", "idle", "active", "waiting"):
                return False
            self.mode = _FOCUS[action]
            return True
        if not data["can_control"] or data["state"] != "connected" or self.commands.busy:
            return False
        enabled = {
            "mute": data["muted"] is False,
            "unmute": data["muted"] is True and data["deafened"] is False,
            "deafen": data["deafened"] is False,
            "undeafen": data["deafened"] is True,
        }
        if not enabled.get(action):
            return False
        self.commands.put_nowait(action)
        return True

    def snapshot(self, now_ms):
        self.sent += 1
        return {"t": "voice.state", "v": 1, "session": self.key, "seq": self.sent, "at": now_ms,
                "source": self.source, **self.current(), "focus": self.mode}


async def serve(ws, signals, *, client_id=None, login=False, controls=False):
    """Stop every owned task on user exit or a lost desktop link. No reconnect loop."""
    session = Session("voice" if client_id else "audio")
    source = (rpc.run_rpc(client_id, session.report, session.commands, login=login, controls=controls)
              if client_id else meter.run_meter(session.report))
    worker = asyncio.create_task(source)
    rx = asyncio.create_task(ws.recv())
    previous = None
    deadline = 0.0
    next_pulse = 0.0
    try:
        while not signals.stopping():
            now = time.monotonic()
            if worker.done():
                # A finished source may show its final denial, never a frozen call.
                if worker.cancelled() or worker.exception() or session.reading["state"] not in (
                        "needs_login", "denied", "unavailable"):
                    session.report(_blank())
                else:
                    session.report(session.reading)
            tapped = rx.done()
            if tapped:
                session.apply(rx.result(), time.time_ns() // 1_000_000)
                rx = asyncio.create_task(ws.recv())
            current = (session.current(), session.mode)
            if now >= next_pulse or tapped:
                signals.pulse(session.radio())
                next_pulse = now + _TICK
            if now >= deadline or current != previous or tapped:
                frame = session.snapshot(time.time_ns() // 1_000_000)
                await asyncio.wait_for(ws.send(json.dumps(frame, allow_nan=False)), 0.9)
                deadline = now + 1.0
                previous = current
            await asyncio.wait((rx,), timeout=_TICK)
    finally:
        signals.pulse("off")
        rx.cancel()
        worker.cancel()
        await asyncio.gather(rx, worker, return_exceptions=True)
