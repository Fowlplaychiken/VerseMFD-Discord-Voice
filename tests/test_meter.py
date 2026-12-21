import asyncio
import threading
import time
import unittest
from unittest.mock import Mock, patch

from discord_voice import meter


class DiscordImageTests(unittest.TestCase):
    def test_accepts_exact_per_user_channel_paths(self):
        root = r"C:\Users\Pilot\AppData\Local"
        for channel in ("Discord", "DiscordCanary", "DiscordPTB"):
            with self.subTest(channel=channel):
                self.assertTrue(meter._is_discord_image(
                    rf"{root.lower()}\{channel}\app-1.0.9234\{channel.upper()}.exe", root,
                ))

    def test_rejects_other_apps_and_incomplete_attribution(self):
        root = r"C:\Users\Pilot\AppData\Local"
        candidates = (
            "Discord.exe",
            r"C:\Users\Other\AppData\Local\Discord\app-1.0.0\Discord.exe",
            rf"{root}-copy\Discord\app-1.0.0\Discord.exe",
            rf"{root}\Browser\app-1.0.0\Discord.exe",
            rf"{root}\Discord\app-1.0.0\chrome.exe",
            rf"{root}\Discord\app-1.0.0\Update.exe",
            rf"{root}\Discord\app-1.0.0\helpers\Discord.exe",
            rf"{root}\Discord\app-1.0.0\DiscordCanary.exe",
            rf"{root}\Discord\latest\Discord.exe",
            rf"{root}\Discord\..\Discord.exe",
        )
        for image in candidates:
            with self.subTest(image=image):
                self.assertFalse(meter._is_discord_image(image, root))


class RenderSessionTests(unittest.TestCase):
    def setUp(self):
        self.api = Mock()
        self.api.wait.return_value = meter._WAIT_TIMEOUT
        self.session = meter._RenderSession(42, "control", "volume", "meter")

    def test_mute_prevents_reading_peak(self):
        with patch.object(meter, "_read", side_effect=[1, 1]) as read:
            self.assertEqual(self.session.peak(self.api), 0.0)
        self.assertEqual([call.args[0] for call in read.call_args_list], ["control", "volume"])

    def test_unknown_mute_can_fall_back_to_peak(self):
        with patch.object(meter, "_read", side_effect=[1, None, 0.42]):
            self.assertEqual(self.session.peak(self.api), 0.42)

    def test_inactive_and_expired_sessions_do_not_read_peak(self):
        with patch.object(meter, "_read", side_effect=[0, 2]) as read:
            self.assertEqual(self.session.peak(self.api), 0.0)
            self.assertIsNone(self.session.peak(self.api))
        self.assertEqual([call.args[0] for call in read.call_args_list], ["control", "control"])

    def test_process_exit_does_not_read_any_audio_properties(self):
        self.api.wait.return_value = 0
        with patch.object(meter, "_read") as read:
            self.assertIsNone(self.session.peak(self.api))
            read.assert_not_called()

    def test_peak_is_finite_and_bounded(self):
        with patch.object(meter, "_read", side_effect=[1, 0, 1.1, 1, 0, float("nan")]):
            self.assertEqual(self.session.peak(self.api), 1.0)
            self.assertIsNone(self.session.peak(self.api))

    def test_non_single_process_hresult_does_not_return_pid(self):
        def mixed_process_result(interface, slot, result_type, argument_types, output):
            output._obj.value = 42
            return 0x0889000D

        with patch.object(meter, "_invoke", side_effect=mixed_process_result):
            self.assertIsNone(meter._read("control", 14, meter._DWORD))


class ActivityTests(unittest.TestCase):
    def test_silence_hysteresis_uses_sample_time(self):
        activity = meter._Activity()
        self.assertEqual(activity.update((10.0, 0.011), 10.0)["state"], "idle")
        self.assertEqual(
            activity.update((10.1, 0.2), 10.1), {"state": "active", "active": True, "level": 20},
        )
        self.assertTrue(activity.update((10.2, 0.009), 10.2)["active"])
        self.assertTrue(activity.update((10.5, 0.0), 10.5)["active"])
        self.assertEqual(
            activity.update((10.7, 0.0), 10.7), {"state": "idle", "active": False, "level": 0},
        )

    def test_waiting_is_neither_silence_nor_a_failed_meter(self):
        activity = meter._Activity()
        activity.update((1, 0.8), 1)
        waiting = (1.1, meter._Observation.NO_SESSION)
        self.assertEqual(activity.update(waiting, 1.1), {"state": "waiting", "active": False, "level": None})
        self.assertEqual(activity.update(waiting, 2.0)["state"], "unavailable")
        self.assertEqual(activity.update((2.1, 0), 2.1)["state"], "idle")

    def test_missing_and_stale_data_clear_activity(self):
        activity = meter._Activity()
        unavailable = {"state": "unavailable", "active": False, "level": None}
        self.assertEqual(activity.update(None, 1.0), unavailable)
        self.assertTrue(activity.update((2.0, 1.0), 2.0)["active"])
        self.assertEqual(activity.update((2.1, None), 2.1), unavailable)
        self.assertTrue(activity.update((3.0, 1.0), 3.0)["active"])
        self.assertEqual(activity.update((3.0, 1.0), 3.7), unavailable)
        self.assertFalse(activity.update((3.8, 0.0), 3.8)["active"])


class ReportTests(unittest.IsolatedAsyncioTestCase):
    async def test_heartbeat_and_cancellation(self):
        released = threading.Event()
        seen = asyncio.Event()
        callbacks = []
        on_event_loop = threading.get_ident()

        def poll(stop, readings):
            try:
                while not stop.is_set():
                    readings.append((time.monotonic(), 0.0))
                    stop.wait(0.03)
            finally:
                released.set()

        def report(status):
            callbacks.append((time.monotonic(), status, threading.get_ident()))
            if sum(item[1]["state"] == "idle" for item in callbacks) >= 2:
                seen.set()

        with patch.object(meter, "_poll_native", poll):
            task = asyncio.create_task(meter.run_meter(report))
            try:
                await asyncio.wait_for(seen.wait(), 2.5)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

        self.assertTrue(released.is_set())
        self.assertEqual(callbacks[0][1]["state"], "unavailable")
        idle_times = [when for when, state, _ in callbacks if state["state"] == "idle"]
        self.assertLessEqual(idle_times[1] - idle_times[0], 1.0)
        self.assertTrue(all(thread == on_event_loop for _, _, thread in callbacks))

    async def test_active_reports_are_rate_limited(self):
        seen = asyncio.Event()
        active_times = []

        def poll(stop, readings):
            peak = 0.1
            while not stop.is_set():
                readings.append((time.monotonic(), peak))
                peak += 0.02
                stop.wait(0.04)

        def report(status):
            if status["active"]:
                active_times.append(time.monotonic())
                if len(active_times) >= 4:
                    seen.set()

        with patch.object(meter, "_poll_native", poll):
            task = asyncio.create_task(meter.run_meter(report))
            try:
                await asyncio.wait_for(seen.wait(), 2.5)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

        intervals = [later - earlier for earlier, later in zip(active_times, active_times[1:])]
        self.assertTrue(all(interval >= 0.125 for interval in intervals))
