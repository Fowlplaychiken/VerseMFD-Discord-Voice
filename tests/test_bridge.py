# SPDX-License-Identifier: GPL-3.0-only
"""Exercise the actual adapter boundary without a Discord login or live audio."""

import asyncio
import json
import os
import time
import unittest
import uuid
from unittest.mock import patch

from discord_voice import bridge, signal_bus


def tap(session, action, /, **fields):
    event = dict(t="voice.tap", v=1, session=session.key, seq=session.received + 1,
                 sentAt=100_000, action=action)
    return session.apply(json.dumps({**event, **fields}), 100_000)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.now = 1.0
        self.audio = bridge.Session("audio", clock=lambda: self.now)
        self.voice = bridge.Session("voice", clock=lambda: self.now)

    def test_audio_can_be_armed_before_a_call_but_does_not_invent_speech(self):
        self.audio.report({"state": "waiting", "speakers": ["ignored"], "can_control": True})
        self.assertTrue(tap(self.audio, "focus_lower"))
        self.assertEqual("off", self.audio.radio())
        self.assertFalse(tap(self.audio, "unmute"))
        self.audio.report({"state": "active", "active": True, "level": 54,
                           "muted": False, "channel": "ignored", "speakers": ["ignored"]})
        frame = self.audio.snapshot(100_001)
        self.assertEqual(("lower", [], 54, None, None, False),
                         (self.audio.radio(), frame["speakers"], frame["level"], frame["muted"],
                          frame["channel"], frame["can_control"]))
        self.assertTrue(tap(self.audio, "focus_silence"))
        self.assertEqual("silence", self.audio.radio())
        self.audio.report({"state": "idle", "active": False, "level": 0})
        self.assertEqual("off", self.audio.radio())

    def test_source_loss_releases_focus_and_removes_names(self):
        self.voice.report(dict(state="connected", channel="Flight", speakers=["Pilot"],
                               can_control=True, muted=False, deafened=False))
        self.assertTrue(tap(self.voice, "focus_lower"))
        self.assertEqual("lower", self.voice.radio())
        self.now += 2.7
        self.assertEqual("off", self.voice.radio())
        self.assertFalse(tap(self.voice, "mute"))
        self.assertFalse(tap(self.voice, "focus_silence"))
        self.assertTrue(tap(self.voice, "focus_off"))
        self.assertEqual([], self.voice.snapshot(100_006)["speakers"])

    def test_disconnected_source_cannot_leak_state_or_settings(self):
        for state in ("denied", "needs_login", "not_in_call", "unavailable", "unknown"):
            self.voice.report(dict(state=state, speakers=["Pilot"], channel="Private", can_control=True))
            frame = self.voice.snapshot(100_001)
            self.assertFalse(frame["can_control"])
            self.assertIsNone(frame["channel"])
            self.assertEqual([], frame["speakers"])
            self.assertFalse(tap(self.voice, "deafen"))

    def test_speaker_limit_names_and_snapshot_allowlist(self):
        self.voice.report(dict(state="connected", speakers=["<Echo>\u202e", "Bravo", "C"*60, "Delta"],
                               channel="{Fleet}\n", extra="discard this", muted=1, deafened=True))
        frame = self.voice.snapshot(100_002)
        self.assertNotIn("extra", frame)
        self.assertEqual(["Echo", "Bravo", "C"*32], frame["speakers"])
        self.assertIsNone(frame["muted"])
        self.assertEqual("Fleet", frame["channel"])
        self.assertFalse(tap(self.voice, "undeafen"))

    def test_each_tap_is_fresh_bound_and_single_use(self):
        self.audio.report({"state": "active", "active": True, "level": 20})
        for fields in ({"session": self.voice.key}, {"seq": 2}, {"v": True}, {"seq": True},
                       {"extra": "x"}, {"sentAt": 97_999}, {"sentAt": 100_001}):
            self.assertFalse(tap(self.audio, "focus_lower", **fields))
        self.assertFalse(self.audio.apply('{"v":1,"v":1}', 100_000))
        self.assertFalse(self.audio.apply('{"x":NaN}', 100_000))
        self.assertTrue(tap(self.audio, "focus_lower"))
        self.assertFalse(tap(self.audio, "focus_off", seq=self.audio.received))
        self.assertEqual("lower", self.audio.radio())
        self.assertFalse(tap(self.audio, "focus_off", sentAt=99_999))
        self.assertTrue(tap(self.audio, "focus_off"))

    def test_reject_malformed_peaks_and_cross_source_updates(self):
        for peak in (True, 0.8, 101, -1, "0", None):
            self.audio.report(dict(state="active", active=True, level=peak))
            self.assertEqual("unavailable", self.audio.current()["state"])
        self.audio.report(dict(state="active", active=False, level=1))
        self.assertEqual("unavailable", self.audio.current()["state"])
        self.voice.report(dict(state="active", active=True, level=30))
        self.assertFalse(tap(self.voice, "focus_lower"))

    def test_voice_write_is_absolute_and_unmute_needs_confirmed_undeafen(self):
        self.voice.report(dict(state="connected", speakers=[], can_control=True, muted=True, deafened=True))
        self.assertFalse(tap(self.voice, "unmute"))
        self.assertTrue(tap(self.voice, "undeafen"))
        self.assertEqual("undeafen", self.voice.commands.get_nowait())
        self.assertFalse(tap(self.voice, "undeafen"))
        self.voice.commands.task_done()
        self.voice.report(dict(state="connected", speakers=[], can_control=True, muted=True, deafened=False))
        self.assertFalse(tap(self.voice, "mute"))
        self.assertTrue(tap(self.voice, "unmute"))
        self.assertEqual("unmute", self.voice.commands.get_nowait())
        self.voice.commands.task_done()


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_link_loss_cancels_worker_and_releases_radio(self):
        pulses = []
        stop = asyncio.Event()
        messages = asyncio.Queue()

        class Signals:
            def stopping(self):
                return False

            def pulse(self, mode):
                pulses.append(mode)

        async def audio(report):
            try:
                report(dict(state="active", active=True, level=10))
                await asyncio.Future()
            finally:
                stop.set()

        class Socket:
            async def recv(self):
                msg = await messages.get()
                if msg is None:
                    raise EOFError
                return msg

            async def send(self, raw):
                state = json.loads(raw)
                if state["state"] != "active":
                    return
                if state["focus"] == "off":
                    await messages.put(json.dumps(dict(t="voice.tap", v=1, seq=1, action="focus_lower",
                        session=state["session"], sentAt=time.time_ns() // 1_000_000)))
                else:
                    await messages.put(None)

        with patch.object(bridge.meter, "run_meter", audio), self.assertRaises(EOFError):
            await asyncio.wait_for(bridge.serve(Socket(), Signals()), 2)
        self.assertTrue(stop.is_set())
        self.assertIn("lower", pulses)
        self.assertEqual("off", pulses[-1])


@unittest.skipUnless(os.name == "nt", "Windows named events")
class SessionEvents(unittest.TestCase):
    def test_isolated_stop_and_pulse_lifetime(self):
        # Use different names from the installed companion and radio on every test.
        prefix = "Local\\VoiceCommsTest." + uuid.uuid4().hex + "."
        with patch.object(signal_bus, "_FOCUS", prefix + "focus."), patch.object(signal_bus, "_STOP", prefix + "stop"):
            self.assertFalse(signal_bus.stop_running())
            with signal_bus.LocalSignals() as bus:
                with self.assertRaises(signal_bus.AlreadyRunning), signal_bus.LocalSignals():
                    self.fail("a second owner started")
                self.assertFalse(bus.stopping())
                bus.pulse("lower")
                self.assertEqual(0, bus.kernel.WaitForSingleObject(bus.focus_handle, 0))
                self.assertEqual(258, bus.kernel.WaitForSingleObject(bus.focus_handle, 0))
                bus.pulse("off")
                self.assertIsNone(bus.focus_handle)
                self.assertTrue(signal_bus.stop_running())
                self.assertTrue(bus.stopping())
            self.assertFalse(signal_bus.stop_running())
