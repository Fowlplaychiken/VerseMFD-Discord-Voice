import asyncio
import base64
import hashlib
import json
import secrets
import struct
import sys
import unittest
from pathlib import PureWindowsPath
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs

from discord_voice import oauth, rpc


APP = "101"
ACCOUNT = "102"
PARTICIPANT = "103"
CHANNEL = "104"
SCOPES = [oauth.VOICE_READ, oauth.VOICE_WRITE]
HEADER = struct.Struct("<II")


class FakeDesktop:
    def __init__(self):
        self.reader = asyncio.StreamReader()
        self.requests = []
        self.writes = []
        self.channel = self.joined_channel()
        self.scopes = list(SCOPES)
        self.account = ACCOUNT
        self.settings = {"mute": False, "deaf": False}
        self.reject_writes = False
        self.fail_during_write = False
        self.closed = False
        self.pong = None
        self.alive = True
        self.exit_on_authorize = False
        self.silent = set()

    @staticmethod
    def joined_channel(id=CHANNEL, name="Test call"):
        return {"id": id, "name": name, "voice_states": [
            {"user": {"id": PARTICIPANT, "username": "Fallback"}, "nick": "Alpha\nFlight"},
        ]}

    def send(self, value, opcode=1):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.reader.feed_data(HEADER.pack(opcode, len(body)))
        self.reader.feed_data(body)

    def dispatch(self, event, data):
        self.send({"cmd": "DISPATCH", "evt": event, "data": data, "nonce": None})

    async def drain(self):
        pass

    async def wait_closed(self):
        pass

    def close(self):
        self.closed = True

    def check(self):
        if not self.alive:
            raise rpc._Unavailable

    def write(self, wire):
        opcode, size = HEADER.unpack_from(wire)
        body = wire[HEADER.size:]
        assert size == len(body)
        if opcode == 4:
            self.pong = body
            return
        request = json.loads(body)
        self.requests.append(request)
        if opcode == 0:
            self.send(b"heartbeat", opcode=3)
            self.dispatch("READY", {"v": 1, "user": {"id": ACCOUNT, "username": "Private label"}})
            return
        assert opcode == 1
        command, args = request["cmd"], request["args"]
        if command in self.silent:
            return
        reply = {"cmd": command, "nonce": request["nonce"]}
        if command == "AUTHORIZE":
            reply["data"] = {"code": "fake-code"}
            if self.exit_on_authorize:
                self.alive = False
        elif command == "AUTHENTICATE":
            reply["data"] = {"application": {"id": APP}, "user": {"id": self.account}, "scopes": self.scopes}
        elif command in ("SUBSCRIBE", "UNSUBSCRIBE"):
            reply["data"] = {"evt": request["evt"]}
        elif command == "GET_SELECTED_VOICE_CHANNEL":
            reply["data"] = self.channel
        elif command == "GET_VOICE_SETTINGS":
            reply["data"] = self.settings
        elif command == "SET_VOICE_SETTINGS":
            self.writes.append(dict(args))
            if self.fail_during_write:
                self.reader.feed_eof()
                return
            if self.reject_writes:
                reply.update(evt="ERROR", data={"code": 4000, "message": "private diagnostic"})
            else:
                self.dispatch("VOICE_SETTINGS_UPDATE", dict(self.settings))
                self.settings.update(args)
                reply["data"] = self.settings
        else:
            raise AssertionError(f"Unexpected simulated command {command}")
        self.send(reply)


class RPCTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.desktop = FakeDesktop()
        self.commands = asyncio.Queue()
        self.reports = []
        self.received = asyncio.Queue()
        self.start = patch.object(rpc, "_open_pipe", AsyncMock(return_value=(self.desktop.reader, self.desktop, self.desktop)))
        self.exchange = patch.object(oauth, "_exchange_code", return_value=("test-token", frozenset(SCOPES), 120))
        self.start.start()
        self.exchange_mock = self.exchange.start()
        self.addCleanup(self.start.stop)
        self.addCleanup(self.exchange.stop)
        for name, value in [("_HEARTBEAT_INTERVAL", 0.04), ("_HEARTBEAT_TIMEOUT", 0.10)]:
            setting = patch.object(rpc, name, value)
            setting.start()
            self.addCleanup(setting.stop)

    def report(self, value):
        self.reports.append(value)
        self.received.put_nowait(value)

    async def state(self, state, **values):
        async with asyncio.timeout(1):
            while True:
                value = await self.received.get()
                if value["state"] == state and all(value.get(key) == item for key, item in values.items()):
                    return value

    async def start_adapter(self, *, controls=True):
        task = asyncio.create_task(rpc.run_rpc(APP, self.report, self.commands, login=True, controls=controls))

        async def clean():
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        self.addAsyncCleanup(clean)
        await self.state("connected")
        return task

    async def action(self, value):
        self.commands.put_nowait(value)
        await asyncio.wait_for(self.commands.join(), 1)

    async def test_probe_never_authorizes(self):
        self.commands.put_nowait("unmute")
        await rpc.run_rpc(APP, self.report, self.commands)
        self.assertEqual([item["state"] for item in self.reports], ["starting", "needs_login"])
        self.assertEqual(self.desktop.requests, [{"v": 1, "client_id": APP}])
        self.assertEqual(self.desktop.pong, b"heartbeat")
        self.assertTrue(self.desktop.closed)
        self.exchange_mock.assert_not_called()
        await asyncio.wait_for(self.commands.join(), 1)

    async def test_view_only_session_stays_read_only_even_if_granted_more(self):
        await self.start_adapter(controls=False)
        request = next(item for item in self.desktop.requests if item.get("cmd") == "AUTHORIZE")
        self.assertEqual([oauth.VOICE_READ], request["args"]["scopes"])
        self.assertFalse(self.reports[-1]["can_control"])
        await self.action("mute")
        self.assertEqual([], self.desktop.writes)

    async def test_speakers_and_explicit_controls_with_stale_settings_event(self):
        self.commands.put_nowait("deafen")
        task = await self.start_adapter()
        self.assertTrue(self.reports[-1]["can_control"])
        self.assertEqual(self.desktop.writes, [])

        self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT, "channel_id": "999"})
        self.desktop.dispatch("SPEAKING_START", {"user_id": "555"})
        self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
        report = await self.state("connected", speakers=["Alpha Flight"])
        self.assertEqual(set(report), {"state", "speakers", "muted", "deafened", "can_control", "channel"})
        self.assertNotIn("Private", str(self.reports))
        self.desktop.dispatch("SPEAKING_STOP", {"user_id": PARTICIPANT})
        await self.state("connected", speakers=[])

        await self.action("invalid")
        await self.action("mute")
        await self.action("deafen")
        await self.action("unmute")
        await self.action("undeafen")
        await self.state("connected", muted=True, deafened=False)
        await self.action("unmute")
        self.assertEqual(self.desktop.writes, [{"mute": True}, {"deaf": True},
                                               {"deaf": False, "mute": True}, {"mute": False}])
        self.assertFalse(self.reports[-1]["muted"])
        authorization = next(request for request in self.desktop.requests if request.get("cmd") == "AUTHORIZE")
        args = authorization["args"]
        self.assertEqual(args["state"], authorization["nonce"])
        self.assertEqual(SCOPES, args["scopes"])
        _, _, verifier = self.exchange_mock.call_args.args
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        self.assertEqual(args["code_challenge"], challenge)
        self.assertEqual(args["code_challenge_method"], "S256")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.desktop.closed)
        self.assertEqual(self.reports[-1], rpc._status("unavailable"))

    async def test_switch_and_leave_discard_commands_and_old_speakers(self):
        await self.start_adapter()
        self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
        await self.state("connected", speakers=["Alpha Flight"])
        self.desktop.channel = FakeDesktop.joined_channel("105", "Second call")
        self.desktop.dispatch("VOICE_CHANNEL_SELECT", {"channel_id": "105"})
        self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
        self.commands.put_nowait("mute")
        await self.state("connected", channel="Second call", speakers=[])
        await asyncio.wait_for(self.commands.join(), 1)
        self.assertEqual(self.desktop.writes, [])
        self.assertEqual(self.reports[-1]["speakers"], [])

        self.desktop.channel = None
        self.desktop.dispatch("VOICE_CHANNEL_SELECT", {"channel_id": None})
        await self.state("not_in_call", muted=None, speakers=[], can_control=False)
        await self.action("unmute")
        self.assertEqual(self.desktop.writes, [])

    async def test_read_only_when_write_is_ungranted(self):
        self.desktop.scopes = [oauth.VOICE_READ]
        await self.start_adapter()
        self.assertFalse(self.reports[-1]["can_control"])
        await self.action("mute")
        self.assertEqual(self.desktop.writes, [])

    async def test_write_rejection_disables_controls_without_losing_read_access(self):
        self.desktop.reject_writes = True
        await self.start_adapter()
        await self.action("mute")
        await self.state("connected", can_control=False, muted=None)
        self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
        await self.state("connected", can_control=False, speakers=["Alpha Flight"])
        await self.action("deafen")
        self.assertEqual(self.desktop.writes, [{"mute": True}])

    async def test_disconnect_after_send_does_not_replay(self):
        self.desktop.fail_during_write = True
        task = await self.start_adapter()
        self.commands.put_nowait("mute")
        self.commands.put_nowait("unmute")
        await asyncio.wait_for(task, 1)
        await asyncio.wait_for(self.commands.join(), 1)
        self.assertEqual(self.desktop.writes, [{"mute": True}])
        self.assertEqual(self.reports[-1], rpc._status("unavailable"))

    async def test_authentication_denies_different_desktop_account(self):
        self.desktop.account = "345"
        await rpc.run_rpc(APP, self.report, self.commands, login=True)
        self.assertEqual(self.reports[-1], rpc._status("denied"))
        self.assertNotIn("SUBSCRIBE", [request.get("cmd") for request in self.desktop.requests])

    async def test_lost_peer_is_never_probed(self):
        self.desktop.alive = False
        await rpc.run_rpc(APP, self.report, self.commands, login=True)
        self.assertEqual(self.desktop.requests, [])
        self.assertEqual(self.reports[-1], rpc._status("unavailable"))
        self.exchange_mock.assert_not_called()

    async def test_replaced_peer_cannot_complete_authorize(self):
        self.desktop.exit_on_authorize = True
        await rpc.run_rpc(APP, self.report, self.commands, login=True)
        self.assertEqual(self.desktop.requests[-1]["cmd"], "AUTHORIZE")
        self.assertEqual(self.reports[-1], rpc._status("unavailable"))
        self.exchange_mock.assert_not_called()

    async def test_losing_peer_during_code_exchange_does_not_deliver_access_token(self):
        def complete_exchange(*_):
            self.desktop.alive = False
            return "test-token", frozenset(SCOPES), 120

        self.exchange_mock.side_effect = complete_exchange
        await rpc.run_rpc(APP, self.report, self.commands, login=True)
        self.assertEqual(self.desktop.requests[-1]["cmd"], "AUTHORIZE")
        self.assertEqual(self.reports[-1], rpc._status("unavailable"))

    async def test_idle_heartbeat_refreshes_settings_and_expires_a_lost_speaking_stop(self):
        with patch.object(rpc, "_SPEAKER_LEASE", 0.08):
            await self.start_adapter()
            self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
            await self.state("connected", speakers=["Alpha Flight"])
            self.desktop.settings["mute"] = True
            await self.state("connected", speakers=[], muted=True)
            self.assertEqual(self.desktop.writes, [])

    async def test_ten_second_utterance_stays_visible_and_clears_on_stop_or_departure(self):
        ipc = rpc._IPC(self.desktop.reader, self.desktop, self.desktop)
        reader = asyncio.create_task(ipc.read_events())
        session = rpc._VoiceSession(ipc, self.report, self.commands, True)
        now = asyncio.get_running_loop().time()
        session.clock = lambda: now
        try:
            await session.subscribe()
            await session.bind_channel()
            self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
            await session.on_event(*(await asyncio.wait_for(ipc.events.get(), 1)))
            for _ in range(10):
                now += 1
                await session.heartbeat()
                self.assertEqual(self.reports[-1]["speakers"], ["Alpha Flight"])
            self.desktop.dispatch("SPEAKING_STOP", {"user_id": PARTICIPANT})
            await session.on_event(*(await asyncio.wait_for(ipc.events.get(), 1)))
            self.assertEqual(self.reports[-1]["speakers"], [])
            self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
            await session.on_event(*(await asyncio.wait_for(ipc.events.get(), 1)))
            self.assertEqual(self.reports[-1]["speakers"], ["Alpha Flight"])
            self.desktop.channel["voice_states"] = []
            await session.heartbeat()
            self.assertEqual(self.reports[-1]["speakers"], [])
        finally:
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)

    async def test_missing_channel_event_is_reconciled_by_heartbeat(self):
        await self.start_adapter()
        self.desktop.dispatch("SPEAKING_START", {"user_id": PARTICIPANT})
        await self.state("connected", speakers=["Alpha Flight"])
        self.desktop.channel = FakeDesktop.joined_channel("105", "Another call")
        await self.state("connected", channel="Another call", speakers=[])
        self.desktop.channel = None
        await self.state("not_in_call", speakers=[], can_control=False)

    async def test_silent_ipc_closes_and_clears_status(self):
        task = await self.start_adapter()
        self.desktop.silent.add("GET_SELECTED_VOICE_CHANNEL")
        start = asyncio.get_running_loop().time()
        await self.state("unavailable", channel=None, speakers=[], can_control=False)
        self.assertLess(asyncio.get_running_loop().time() - start, 0.5)
        await asyncio.wait_for(task, 1)
        self.assertTrue(self.desktop.closed)

    async def test_control_that_cannot_confirm_settings_does_not_write(self):
        task = await self.start_adapter()
        self.desktop.silent.add("GET_VOICE_SETTINGS")
        await self.action("unmute")
        await asyncio.wait_for(task, 1)
        self.assertEqual(self.desktop.writes, [])
        self.assertEqual(self.reports[-1], rpc._status("unavailable"))


class PeerPathTests(unittest.TestCase):
    def test_only_expected_current_user_package_executables(self):
        local = PureWindowsPath(r"C:\Users\pilot\AppData\Local")
        for branch in ("Discord", "DiscordPTB", "DiscordCanary"):
            with self.subTest(branch=branch):
                self.assertTrue(rpc._package_path(local / branch / "app-1.0.123" / f"{branch}.exe", local))
        for candidate in (local / "Discord" / "app-1.0.123" / "Update.exe",
                          local / "Discord" / "app-1.0.123" / "DiscordCanary.exe",
                          local / "Discord" / "App" / "Discord.exe",
                          PureWindowsPath(r"C:\Users\other\AppData\Local\Discord\app-1.0.123\Discord.exe"),
                          PureWindowsPath(r"\\host\data\Discord\app-1.0.123\Discord.exe")):
            with self.subTest(candidate=candidate):
                self.assertFalse(rpc._package_path(candidate, local))


@unittest.skipUnless(sys.platform == "win32", "Windows named pipes are available only on Windows")
class WindowsPeerTests(unittest.IsolatedAsyncioTestCase):
    async def test_current_user_on_an_actual_unrelated_pipe_is_rejected(self):
        loop = asyncio.get_running_loop()
        address = rf"\\?\pipe\verse-mfd-offline-test-{secrets.token_hex(12)}"
        servers = await loop.start_serving_pipe(asyncio.Protocol, address)
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        writer = peer = None
        try:
            transport, _ = await loop.create_pipe_connection(lambda: protocol, address)
            writer = asyncio.StreamWriter(transport, protocol, reader, loop)
            peer = rpc._WindowsPeer(writer.get_extra_info("pipe").fileno())
            peer.check()
            peer._check_user_and_session()
            with self.assertRaises(rpc._Unavailable):
                await peer.verify()
        finally:
            if peer is not None:
                peer.close()
            if writer is not None:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), 1)
            for server in servers:
                server.close()


class OAuthTests(unittest.IsolatedAsyncioTestCase):
    async def test_rejects_wrong_nonce_or_explicit_state_without_token_request(self):
        attempt = oauth.AuthorizationAttempt(APP)
        with patch.object(oauth, "_exchange_code") as exchange:
            base = {"nonce": attempt.state, "data": {"code": "x"}}
            for invalid in ({"nonce": "mismatch"}, {"state": "mismatch"}, {"data": {"code": "x", "state": "mismatch"}}):
                with self.assertRaises(oauth.AuthorizationDenied):
                    await attempt.exchange(base | invalid)
            exchange.assert_not_called()

    async def test_exchange_posts_only_standard_pkce_fields(self):
        with patch.object(oauth.http.client, "HTTPSConnection") as connect:
            connection = connect.return_value
            response = connection.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = json.dumps({"access_token": "opaque", "scope": oauth.VOICE_READ,
                                                     "token_type": "Bearer", "expires_in": 60}).encode()
            attempt = oauth.AuthorizationAttempt(APP)
            grant = await attempt.exchange({"nonce": attempt.state, "data": {"code": "one-time"}})
            self.assertEqual(grant.scopes, {oauth.VOICE_READ})
            self.assertNotIn("opaque", repr(grant))
            connect.assert_called_once_with("discord.com", timeout=10)
            method, url, request, headers = connection.request.call_args.args
            self.assertEqual((method, url), ("POST", "/api/oauth2/token"))
            self.assertEqual(headers["Content-Type"], "application/x-www-form-urlencoded")
            self.assertEqual(parse_qs(request), {"client_id": [APP], "grant_type": ["authorization_code"],
                                                 "code": ["one-time"], "code_verifier": [attempt.verifier]})
            connection.close.assert_called_once()
