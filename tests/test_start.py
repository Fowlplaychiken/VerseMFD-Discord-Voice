# SPDX-License-Identifier: GPL-3.0-only
"""Open the paired display at most once and only from the dedicated entry point."""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, Mock, patch

from discord_voice import __main__ as app, link


class StartTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = await self.enterAsyncContext(AsyncExitStack())
        self.signals = Mock()
        self.signals.stopping.return_value = False
        self.launch = self.enterContext(patch.object(app.os, "startfile", create=True))
        self.sleep = self.enterContext(patch.object(asyncio, "sleep", new_callable=AsyncMock))
        self.results = []
        self.closed = 0

        @asynccontextmanager
        async def attempt():
            item = self.results.pop(0)
            if isinstance(item, Exception):
                raise item
            try:
                yield item
            finally:
                self.closed += 1

        self.enterContext(patch.object(link, "open_link", attempt))

    async def connect(self, *outcomes, auto=True):
        self.results = list(outcomes)
        return await app._connect(self.stack, self.signals, start_mfd=auto)

    async def test_running_app_never_reactivated(self):
        self.assertEqual("existing", await self.connect("existing"))
        self.launch.assert_not_called()
        self.sleep.assert_not_awaited()
        await self.stack.aclose()
        self.assertEqual(1, self.closed)

    async def test_start_once_then_reconnect_with_the_current_descriptor(self):
        ws = await self.connect(link.Missing(), link.Missing(), "up")
        self.assertEqual("up", ws)
        self.launch.assert_called_once_with(
            r"shell:AppsFolder\VerseGuide.VerseMFD_3xejh9t981ba0!VerseMFD")
        self.assertEqual(2, self.sleep.await_count)
        self.assertEqual(0, self.closed)
        await self.stack.aclose()
        self.assertEqual(1, self.closed)

    async def test_standalone_never_opens_another_app(self):
        with self.assertRaises(link.Missing):
            await self.connect(link.Missing(), auto=False)
        self.launch.assert_not_called()

    async def test_no_launch_or_retry_after_denial_invalid_peer_or_protocol_failure(self):
        for error in (link.NotReady(), link._Invalid(), ConnectionRefusedError(), TimeoutError()):
            with self.subTest(error=type(error)), self.assertRaises(type(error)):
                await self.connect(error)
        self.launch.assert_not_called()
        self.sleep.assert_not_awaited()
        with self.assertRaises(link.NotReady):
            await self.connect(link.Missing(), link.NotReady())
        self.launch.assert_called_once()
        self.sleep.assert_awaited_once()

    async def test_stop_before_activation_and_while_waiting(self):
        self.signals.stopping.return_value = True
        self.assertIsNone(await self.connect(link.Missing()))
        self.launch.assert_not_called()
        self.signals.stopping.side_effect = [False, False, True]
        self.assertIsNone(await self.connect(link.Missing()))
        self.launch.assert_called_once()
        self.sleep.assert_awaited_once()

    async def test_missing_store_application_is_actionable(self):
        self.launch.side_effect = OSError("private error text")
        with self.assertRaises(link.NotReady) as err:
            await self.connect(link.Missing())
        self.assertIn("Microsoft Store", str(err.exception))
        self.assertNotIn("private", str(err.exception))
        self.launch.assert_called_once()

    async def test_startup_only_has_a_bounded_wait(self):
        real_timeout = asyncio.timeout

        async def blocked(_delay):
            await asyncio.get_running_loop().create_future()

        self.sleep.side_effect = blocked
        with patch.object(asyncio, "timeout", return_value=real_timeout(0)) as limit:
            with self.assertRaises(TimeoutError):
                await self.connect(link.Missing())
        limit.assert_called_once_with(15)
        self.assertEqual(0, self.closed)
        self.launch.assert_called_once()
        self.sleep.assert_awaited_once()
