"""Optional Discord desktop voice adapter over the local Windows named pipe."""

import asyncio
import contextlib
import ctypes
import json
import os
import re
import secrets
import struct
import subprocess
import sys
import uuid
from collections.abc import Callable
from ctypes import wintypes as win
from pathlib import Path, PureWindowsPath

from . import valid_app_id
from .oauth import AuthorizationAttempt, AuthorizationDenied, AuthorizationUnavailable, VOICE_READ, VOICE_WRITE


_HEADER = struct.Struct("<II")
_HANDSHAKE, _FRAME, _CLOSE, _PING, _PONG = range(5)
_MAX_FRAME_SIZE = 1_048_576
_REQUEST_TIMEOUT = 5.0
_PIPE_VERIFICATION_TIMEOUT = 6.0
_HEARTBEAT_INTERVAL = 1.0
_HEARTBEAT_TIMEOUT = 1.0
_SPEAKER_LEASE = 30.0
_CHANNEL_EVENTS = (
    "VOICE_STATE_CREATE", "VOICE_STATE_UPDATE", "VOICE_STATE_DELETE", "SPEAKING_START", "SPEAKING_STOP",
)
_VOICE_EVENTS = (*_CHANNEL_EVENTS, "VOICE_CHANNEL_SELECT", "VOICE_SETTINGS_UPDATE")
_ACTIONS = {
    "mute": {"mute": True},
    "unmute": {"mute": False},
    "deafen": {"deaf": True},
    "undeafen": {"deaf": False, "mute": True},
}


class _Unavailable(Exception):
    pass


class _Rejected(Exception):
    pass


def _win_api(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


def _guid(value: str):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(value).bytes_le)


def _local_app_data() -> PureWindowsPath:
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    ole = ctypes.WinDLL("ole32", use_last_error=True)
    folder = _guid("f1b32785-6fba-4fcf-9d55-7b8e7f157091")  # FOLDERID_LocalAppData
    path = win.LPWSTR()
    get_folder = _win_api(shell, "SHGetKnownFolderPath", win.LONG,
                          win.LPVOID, win.DWORD, win.HANDLE, ctypes.POINTER(win.LPWSTR))
    free = _win_api(ole, "CoTaskMemFree", None, win.LPVOID)
    try:
        if get_folder(ctypes.byref(folder), 0x4000, None, ctypes.byref(path)) != 0 or not path.value:
            raise _Unavailable
        return PureWindowsPath(path.value)
    finally:
        free(path)


def _package_path(path: PureWindowsPath, local_app_data: PureWindowsPath) -> bool:
    if not path.is_absolute() or not re.fullmatch(r"[a-zA-Z]:", path.drive):
        return False
    try:
        branch, version, executable = (part.lower() for part in path.relative_to(local_app_data).parts)
    except ValueError:
        return False
    return (branch in {"discord", "discordcanary", "discordptb"} and executable == f"{branch}.exe"
            and re.fullmatch(r"app-[0-9]+(?:\.[0-9]+){2,3}", version) is not None)


class _WindowsPeer:
    def __init__(self, pipe_handle: int):
        self.pipe_handle = pipe_handle
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.close_handle = _win_api(self.kernel, "CloseHandle", win.BOOL, win.HANDLE)
        self.get_pipe_pid = _win_api(self.kernel, "GetNamedPipeServerProcessId", win.BOOL,
                                     win.HANDLE, ctypes.POINTER(win.DWORD))
        self.wait = _win_api(self.kernel, "WaitForSingleObject", win.DWORD, win.HANDLE, win.DWORD)
        self.process = None
        pid = win.DWORD()
        if not self.get_pipe_pid(pipe_handle, ctypes.byref(pid)) or not pid.value:
            raise _Unavailable
        self.pid = pid.value
        open_process = _win_api(self.kernel, "OpenProcess", win.HANDLE, win.DWORD, win.BOOL, win.DWORD)
        self.process = open_process(0x101000, False, self.pid)  # SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION
        if not self.process:
            raise _Unavailable

    def close(self) -> None:
        if self.process:
            self.close_handle(self.process)
            self.process = None

    def check(self) -> None:
        pid = win.DWORD()
        if (not self.process or self.wait(self.process, 0) != 0x102  # WAIT_TIMEOUT means still alive
                or not self.get_pipe_pid(self.pipe_handle, ctypes.byref(pid)) or pid.value != self.pid):
            raise _Unavailable

    def _check_user_and_session(self) -> None:
        get_session = _win_api(self.kernel, "ProcessIdToSessionId", win.BOOL, win.DWORD, ctypes.POINTER(win.DWORD))
        get_pipe_session = _win_api(self.kernel, "GetNamedPipeServerSessionId", win.BOOL,
                                         win.HANDLE, ctypes.POINTER(win.DWORD))
        self_session, peer_session = win.DWORD(), win.DWORD()
        if (not get_session(os.getpid(), ctypes.byref(self_session))
                or not get_pipe_session(self.pipe_handle, ctypes.byref(peer_session))
                or self_session.value != peer_session.value):
            raise _Unavailable

        security = ctypes.WinDLL("advapi32", use_last_error=True)
        open_token = _win_api(security, "OpenProcessToken", win.BOOL, win.HANDLE, win.DWORD,
                              ctypes.POINTER(win.HANDLE))
        token_info = _win_api(security, "GetTokenInformation", win.BOOL, win.HANDLE, ctypes.c_int,
                              win.LPVOID, win.DWORD, ctypes.POINTER(win.DWORD))
        equal_sid = _win_api(security, "EqualSid", win.BOOL, win.LPVOID, win.LPVOID)
        current_process = _win_api(self.kernel, "GetCurrentProcess", win.HANDLE)()

        def user_info(process):
            token = win.HANDLE()
            if not open_token(process, 0x08, ctypes.byref(token)):  # TOKEN_QUERY
                raise _Unavailable
            try:
                data = ctypes.create_string_buffer(1024)
                size = win.DWORD()
                if not token_info(token, 1, data, len(data), ctypes.byref(size)):  # TokenUser
                    raise _Unavailable
                return data
            finally:
                self.close_handle(token)

        mine, theirs = user_info(current_process), user_info(self.process)
        if not equal_sid(win.LPVOID.from_buffer(mine), win.LPVOID.from_buffer(theirs)):
            raise _Unavailable

    async def verify(self) -> None:
        self.check()
        self._check_user_and_session()
        query = _win_api(self.kernel, "QueryFullProcessImageNameW", win.BOOL, win.HANDLE, win.DWORD,
                         win.LPWSTR, ctypes.POINTER(win.DWORD))
        buffer = ctypes.create_unicode_buffer(32768)
        size = win.DWORD(len(buffer))
        if not query(self.process, 0, buffer, ctypes.byref(size)):
            raise _Unavailable
        path = PureWindowsPath(buffer.value)
        if not _package_path(path, _local_app_data()):
            raise _Unavailable
        drive_type = _win_api(self.kernel, "GetDriveTypeW", win.UINT, win.LPCWSTR)
        if drive_type(path.anchor) != 3:  # DRIVE_FIXED
            raise _Unavailable

        open_image = _win_api(self.kernel, "CreateFileW", win.HANDLE, win.LPCWSTR, win.DWORD, win.DWORD,
                              win.LPVOID, win.DWORD, win.DWORD, win.HANDLE)
        final_path = _win_api(self.kernel, "GetFinalPathNameByHandleW", win.DWORD, win.HANDLE, win.LPWSTR,
                              win.DWORD, win.DWORD)
        file_info = _win_api(self.kernel, "GetFileInformationByHandleEx", win.BOOL,
                             win.HANDLE, ctypes.c_int, win.LPVOID, win.DWORD)
        get_size = _win_api(self.kernel, "GetFileSizeEx", win.BOOL, win.HANDLE, ctypes.POINTER(ctypes.c_longlong))
        open_reparse_point, backup_semantics = 0x00200000, 0x02000000

        def lock_path(stack, entry, access, share, flags, expect_directory):
            handle = open_image(str(entry), access, share, None, 3, flags | open_reparse_point, None)
            if not handle or handle == win.HANDLE(-1).value:
                raise _Unavailable
            stack.callback(self.close_handle, handle)
            attributes = (win.DWORD * 2)()
            # FileAttributeTagInfo returns the attributes of this exact handle.
            if (not file_info(handle, 9, attributes, ctypes.sizeof(attributes)) or attributes[0] & 0x400
                    or bool(attributes[0] & 0x10) != expect_directory):
                raise _Unavailable
            return handle

        # Keep ancestors open without delete sharing until the image has been
        # checked. Never follow a reparse point to another drive or a share.
        with contextlib.ExitStack() as locks:
            for directory in reversed(path.parents):
                lock_path(locks, directory, 0x80, 3, backup_semantics, True)
            image = lock_path(locks, path, 0x80000000, 1, 0, False)
            length = final_path(image, buffer, len(buffer), 0)
            if not 0 < length < len(buffer) or PureWindowsPath(buffer.value.removeprefix("\\\\?\\")) != path:
                raise _Unavailable
            size = win.DWORD(len(buffer))
            if not query(self.process, 1, buffer, ctypes.byref(size)):  # PROCESS_NAME_NATIVE
                raise _Unavailable
            native_image = buffer.value.casefold()
            length = final_path(image, buffer, len(buffer), 2)  # VOLUME_NAME_NT
            if not 0 < length < len(buffer) or buffer.value.casefold() != native_image:
                raise _Unavailable
            image_size = ctypes.c_longlong()
            if not get_size(image, ctypes.byref(image_size)) or not 0 < image_size.value <= 536_870_912:
                raise _Unavailable
            if not await _verify_image(str(path), image):
                raise _Unavailable
            self.check()


async def _verify_image(path: str, image: int) -> bool:
    # The signer check runs in its own hidden process for a hard deadline. It
    # receives only the image path and the already-open, read-only image handle.
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from discord_voice.rpc import _trusted_signature; "
        "raise SystemExit(0 if _trusted_signature(sys.argv[2], int(sys.argv[3])) else 1)"
    )
    startup = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [image]})
    os.set_handle_inheritable(image, True)
    try:
        helper = await asyncio.create_subprocess_exec(
            sys.executable, "-I", "-S", "-B", "-c", script, str(Path(__file__).resolve().parents[1]), path, str(image),
            startupinfo=startup, creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    finally:
        os.set_handle_inheritable(image, False)
    try:
        return await asyncio.wait_for(helper.wait(), _PIPE_VERIFICATION_TIMEOUT) == 0
    finally:
        if helper.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                helper.kill()
            await helper.wait()


def _trusted_signature(path: str, image: int) -> bool:
    trust = ctypes.WinDLL("wintrust", use_last_error=True)
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)

    class FileInfo(ctypes.Structure):
        _fields_ = [("size", win.DWORD), ("path", win.LPCWSTR), ("file", win.HANDLE), ("subject", win.LPVOID)]

    class TrustData(ctypes.Structure):
        _fields_ = [
            ("size", win.DWORD), ("policy", win.LPVOID), ("sip", win.LPVOID), ("ui", win.DWORD),
            ("revocation", win.DWORD), ("choice", win.DWORD), ("file", ctypes.POINTER(FileInfo)),
            ("action", win.DWORD), ("state", win.HANDLE), ("url", win.LPCWSTR),
            ("flags", win.DWORD), ("context", win.DWORD), ("signature_settings", win.LPVOID),
        ]

    class ProviderCert(ctypes.Structure):
        # Size and certificate pointer are the first fields of CRYPT_PROVIDER_CERT.
        _fields_ = [("size", win.DWORD), ("certificate", win.LPVOID)]

    verify = _win_api(trust, "WinVerifyTrust", win.LONG, win.HWND, win.LPVOID, ctypes.POINTER(TrustData))
    provider = _win_api(trust, "WTHelperProvDataFromStateData", win.LPVOID, win.HANDLE)
    signer = _win_api(trust, "WTHelperGetProvSignerFromChain", win.LPVOID,
                      win.LPVOID, win.DWORD, win.BOOL, win.DWORD)
    certificate = _win_api(trust, "WTHelperGetProvCertFromChain", ctypes.POINTER(ProviderCert), win.LPVOID, win.DWORD)
    subject = _win_api(crypt, "CertGetNameStringW", win.DWORD,
                       win.LPVOID, win.DWORD, win.DWORD, ctypes.c_char_p, win.LPWSTR, win.DWORD)
    policy = _guid("00aac56b-cd44-11d0-8cc2-00c04fc295ee")  # WINTRUST_ACTION_GENERIC_VERIFY_V2
    info = FileInfo(ctypes.sizeof(FileInfo), path, image, None)
    data = TrustData(size=ctypes.sizeof(TrustData), ui=2, revocation=1, choice=1,
                     file=ctypes.pointer(info), action=1, flags=0x1000 | 0x80 | 0x2000)
    try:
        if verify(win.HWND(-1), ctypes.byref(policy), ctypes.byref(data)) != 0:
            return False
        trusted_provider = provider(data.state)
        trusted_signer = signer(trusted_provider, 0, False, 0) if trusted_provider else None
        leaf = certificate(trusted_signer, 0) if trusted_signer else None
        if not leaf or not leaf.contents.certificate:
            return False
        for oid, expected in ((b"2.5.4.3", "Discord Inc."), (b"2.5.4.10", "Discord Inc."), (b"2.5.4.6", "US")):
            value = ctypes.create_unicode_buffer(128)
            length = subject(leaf.contents.certificate, 3, 0, oid, value, len(value))  # CERT_NAME_ATTR_TYPE
            if not 1 < length <= len(value) or value.value != expected:
                return False
        return True
    finally:
        data.action = 2  # WTD_STATEACTION_CLOSE
        verify(win.HWND(-1), ctypes.byref(policy), ctypes.byref(data))


async def _open_pipe() -> tuple[asyncio.StreamReader, asyncio.StreamWriter, _WindowsPeer]:
    if sys.platform != "win32":
        raise _Unavailable
    loop = asyncio.get_running_loop()
    connect = getattr(loop, "create_pipe_connection", None)
    if connect is None:
        raise _Unavailable
    for index in range(10):
        reader = asyncio.StreamReader()
        protocol = asyncio.StreamReaderProtocol(reader)
        try:
            transport, _ = await asyncio.wait_for(
                connect(lambda: protocol, rf"\\?\pipe\discord-ipc-{index}"), 0.5
            )
        except (OSError, TimeoutError):
            continue
        writer = asyncio.StreamWriter(transport, protocol, reader, loop)
        peer = None
        trusted = False
        try:
            peer = _WindowsPeer(writer.get_extra_info("pipe").fileno())
            await peer.verify()
            trusted = True
            return reader, writer, peer
        except (OSError, ValueError, AttributeError, _Unavailable):
            continue
        finally:
            if not trusted:
                if peer is not None:
                    peer.close()
                writer.close()
                with contextlib.suppress(OSError, TimeoutError):
                    await asyncio.wait_for(writer.wait_closed(), 0.5)
    raise _Unavailable


class _IPC:
    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, peer: _WindowsPeer):
        self.reader, self.writer = reader, writer
        self.peer = peer
        self.events: asyncio.Queue[tuple[int, dict] | None] = asyncio.Queue(maxsize=512)
        self.pending: dict[str, asyncio.Future] = {}
        self.channel_epoch = 0
        self.sequence = 0
        self.closed = False

    async def _send(self, opcode: int, data: bytes) -> None:
        self.peer.check()
        self.writer.write(_HEADER.pack(opcode, len(data)) + data)
        await self.writer.drain()

    async def _message(self) -> dict:
        while True:
            opcode, size = _HEADER.unpack(await self.reader.readexactly(_HEADER.size))
            if size > _MAX_FRAME_SIZE:
                raise _Unavailable
            data = await self.reader.readexactly(size)
            if opcode == _PING:
                await self._send(_PONG, data)
            elif opcode == _FRAME:
                message = json.loads(data)
                if not isinstance(message, dict):
                    raise _Unavailable
                return message
            elif opcode != _PONG:
                raise _Unavailable

    async def handshake(self, client_id: str) -> str:
        async with asyncio.timeout(_REQUEST_TIMEOUT):
            await self._send(_HANDSHAKE, json.dumps({"v": 1, "client_id": client_id}).encode())
            ready = await self._message()
        if ready.get("evt") == "ERROR":
            raise _Rejected
        data = _object(ready.get("data"))
        user_id = _snowflake(_object(data.get("user")).get("id"))
        if (ready.get("cmd") != "DISPATCH" or ready.get("evt") != "READY"
                or data.get("v") != 1 or not user_id):
            raise _Unavailable
        return user_id

    async def read_events(self) -> None:
        clock = asyncio.get_running_loop().time
        try:
            while True:
                frame = await self._message()
                self.sequence += 1
                frame["_sequence"] = self.sequence
                nonce = frame.get("nonce")
                if isinstance(nonce, str) and nonce in self.pending:
                    reply = self.pending.pop(nonce)
                    if not reply.done():
                        reply.set_result(frame)
                elif nonce is None and frame.get("cmd") == "DISPATCH":
                    event = frame.get("evt")
                    if event == "ERROR":
                        break
                    if event == "VOICE_CHANNEL_SELECT":
                        self.channel_epoch += 1
                    if event in _VOICE_EVENTS:
                        frame["_received_at"] = clock()
                        self.events.put_nowait((self.channel_epoch, frame))
        except (OSError, EOFError, ValueError, RecursionError, asyncio.QueueFull, _Unavailable):
            pass
        finally:
            self.closed = True
            for reply in self.pending.values():
                if not reply.done():
                    reply.set_result(None)
            self.pending.clear()
            if not self.events.full():
                self.events.put_nowait(None)

    async def request(self, command: str, args: dict | None = None, *, event: str | None = None,
                      nonce: str | None = None, timeout: float = _REQUEST_TIMEOUT) -> dict:
        if self.closed:
            raise _Unavailable
        nonce = nonce or secrets.token_urlsafe(24)
        future = asyncio.get_running_loop().create_future()
        self.pending[nonce] = future
        payload = {"cmd": command, "nonce": nonce, "args": args or {}}
        if event is not None:
            payload["evt"] = event
        try:
            async with asyncio.timeout(timeout):
                await self._send(_FRAME, json.dumps(payload, separators=(",", ":")).encode())
                reply = await future
        finally:
            self.pending.pop(nonce, None)
        if reply is None or reply.get("cmd") != command or "data" not in reply:
            raise _Unavailable
        if reply.get("evt") == "ERROR":
            raise _Rejected
        if event is not None and _object(reply.get("data")).get("evt", reply.get("evt")) != event:
            raise _Unavailable
        return reply


def _object(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def _snowflake(value: object) -> str | None:
    return value if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value) else None


def _label(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    single_line = "".join(" " if char.isspace() else char for char in value if char.isprintable() or char.isspace())
    return " ".join(single_line.split())[:80] or None


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _status(state: str, *, speakers: list[str] | None = None, muted: bool | None = None,
            deafened: bool | None = None, can_control: bool = False, channel: str | None = None) -> dict:
    return {"state": state, "speakers": speakers or [], "muted": muted, "deafened": deafened,
            "can_control": can_control, "channel": channel}


def _discard_pending(commands: asyncio.Queue[str]) -> None:
    while not commands.empty():
        commands.get_nowait()
        commands.task_done()


class _VoiceSession:
    def __init__(self, ipc: _IPC, report: Callable[[dict], None], commands: asyncio.Queue[str], can_write: bool):
        self.ipc, self.report, self.can_write = ipc, report, can_write
        self.commands = commands
        self.channel_id: str | None = None
        self.channel_label: str | None = None
        self.channel_epoch = -1
        self.binding = 0
        self.subscribed_channel: str | None = None
        self.members: dict[str, str] = {}
        self.speaking: dict[str, float] = {}
        self.muted: bool | None = None
        self.deafened: bool | None = None
        self.settings_subscribed = False
        self.settings_sequence = 0
        self.scoped_after = 0
        self.roster_sequence = 0
        self.confirmed_at: float | None = None
        self.clock = asyncio.get_running_loop().time

    @property
    def can_control(self) -> bool:
        return (self.can_write and self.settings_subscribed and self.channel_id is not None
                and self.channel_epoch == self.ipc.channel_epoch and not self.ipc.closed
                and self._recent_confirmation()
                and self.muted is not None and self.deafened is not None)

    def _recent_confirmation(self) -> bool:
        return (self.confirmed_at is not None
                and self.clock() - self.confirmed_at < _HEARTBEAT_INTERVAL + _HEARTBEAT_TIMEOUT + 0.5)

    def publish(self) -> None:
        if (self.channel_epoch != self.ipc.channel_epoch or not self._recent_confirmation() or self.ipc.closed):
            return
        if self.channel_id is None:
            self.report(_status("not_in_call"))
            return
        now = self.clock()
        self.speaking = {user: deadline for user, deadline in self.speaking.items()
                         if deadline > now and user in self.members}
        labels = sorted({self.members[user] for user in self.speaking}, key=str.casefold)
        self.report(_status("connected", speakers=labels, muted=self.muted, deafened=self.deafened,
                            can_control=self.can_control, channel=self.channel_label))

    def settings(self, frame: dict) -> None:
        self.settings_sequence = frame["_sequence"]
        data = _object(frame.get("data"))
        self.muted, self.deafened = _bool(data.get("mute")), _bool(data.get("deaf"))

    def member(self, data: dict, event: str = "VOICE_STATE_CREATE") -> None:
        user = _object(data.get("user"))
        user_id = _snowflake(user.get("id"))
        if user_id is None:
            return
        if event == "VOICE_STATE_DELETE":
            self.members.pop(user_id, None)
            self.speaking.pop(user_id, None)
            return
        label = _label(data.get("nick")) or _label(user.get("global_name")) or _label(user.get("username"))
        if label:
            self.members[user_id] = label

    def _snapshot(self, frame: dict) -> None:
        self.confirmed_at = self.clock()
        self.roster_sequence = frame["_sequence"]
        selected = _object(frame.get("data"))
        self.channel_label = _label(selected.get("name"))
        self.members.clear()
        voice_states = selected.get("voice_states")
        if isinstance(voice_states, list):
            for member in voice_states:
                self.member(_object(member))

    async def subscribe(self) -> None:
        await self.ipc.request("SUBSCRIBE", event="VOICE_CHANNEL_SELECT")
        try:
            await self.ipc.request("SUBSCRIBE", event="VOICE_SETTINGS_UPDATE")
        except _Rejected:
            return
        self.settings_subscribed = True

    async def bind_channel(self) -> None:
        self.binding += 1
        self.channel_id = self.channel_label = None
        self.confirmed_at = None
        self.members.clear()
        self.speaking.clear()
        self.muted = self.deafened = None
        self.channel_epoch = self.ipc.channel_epoch
        self.report(_status("starting"))
        if self.subscribed_channel:
            for event in _CHANNEL_EVENTS:
                await self.ipc.request("UNSUBSCRIBE", {"channel_id": self.subscribed_channel}, event=event)
            self.subscribed_channel = None
        initial = await self.ipc.request("GET_SELECTED_VOICE_CHANNEL", timeout=_HEARTBEAT_TIMEOUT)
        selected = initial["data"]
        if selected is None:
            if self.channel_epoch == self.ipc.channel_epoch:
                _discard_pending(self.commands)
                self._snapshot(initial)
                self.publish()
            return
        channel_id = _snowflake(_object(selected).get("id"))
        if channel_id is None:
            raise _Unavailable
        for event in _CHANNEL_EVENTS:
            await self.ipc.request("SUBSCRIBE", {"channel_id": channel_id}, event=event, timeout=_HEARTBEAT_TIMEOUT)
        self.subscribed_channel = channel_id
        try:
            self.settings(await self.ipc.request("GET_VOICE_SETTINGS", timeout=_HEARTBEAT_TIMEOUT))
        except _Rejected:
            self.settings_sequence = self.ipc.sequence
        verified = await self.ipc.request("GET_SELECTED_VOICE_CHANNEL", timeout=_HEARTBEAT_TIMEOUT)
        if self.channel_epoch != self.ipc.channel_epoch or _object(verified["data"]).get("id") != channel_id:
            return
        self.channel_id = channel_id
        # A speaking dispatch need not name its channel. Ignore those received
        # before the new subscription and selection were both confirmed.
        self.scoped_after = verified["_sequence"]
        self._snapshot(verified)
        _discard_pending(self.commands)
        self.publish()

    async def heartbeat(self) -> None:
        async with asyncio.timeout(_HEARTBEAT_TIMEOUT):
            frame = await self.ipc.request("GET_SELECTED_VOICE_CHANNEL")
            selected = frame["data"]
            channel_id = _snowflake(_object(selected).get("id"))
            if selected is not None and channel_id is None:
                raise _Unavailable
            if channel_id is not None and channel_id == self.channel_id and self.channel_epoch == self.ipc.channel_epoch:
                try:
                    self.settings(await self.ipc.request("GET_VOICE_SETTINGS"))
                except _Rejected:
                    self.muted = self.deafened = None
                    self.settings_sequence = self.ipc.sequence
        if (channel_id != self.channel_id or self.channel_epoch != self.ipc.channel_epoch
                or self.confirmed_at is None):
            await self.bind_channel()
            return
        self._snapshot(frame)
        self.publish()

    async def on_event(self, epoch: int, frame: dict) -> None:
        if self.channel_epoch != self.ipc.channel_epoch:
            await self.bind_channel()
        if epoch != self.channel_epoch or not self.channel_id:
            return
        event, data = frame.get("evt"), _object(frame.get("data"))
        if event == "VOICE_SETTINGS_UPDATE" and self.settings_subscribed and frame["_sequence"] > self.settings_sequence:
            self.settings(frame)
        elif (event in _CHANNEL_EVENTS and frame["_sequence"] > self.scoped_after
              and data.get("channel_id", self.channel_id) == self.channel_id):
            if event in ("SPEAKING_START", "SPEAKING_STOP"):
                user = _snowflake(data.get("user_id"))
                if user is None:
                    return
                if event == "SPEAKING_START" and user in self.members:
                    self.speaking[user] = frame["_received_at"] + _SPEAKER_LEASE
                elif event == "SPEAKING_STOP":
                    self.speaking.pop(user, None)
            elif frame["_sequence"] > self.roster_sequence:
                self.member(data, event)
        else:
            return
        self.publish()

    async def control(self, action: str, binding: int) -> None:
        if not isinstance(action, str) or action not in _ACTIONS or not self.can_control or binding != self.binding:
            return
        try:
            async with asyncio.timeout(_HEARTBEAT_TIMEOUT):
                current = (await self.ipc.request("GET_SELECTED_VOICE_CHANNEL"))["data"]
                if _object(current).get("id") == self.channel_id:
                    self.settings(await self.ipc.request("GET_VOICE_SETTINGS"))
            if _object(current).get("id") != self.channel_id:
                await self.bind_channel()
                return
            if not self.can_control or (action == "unmute" and self.deafened):
                self.publish()
                return
            if action == "undeafen" and not self.deafened:
                self.publish()
                return
            desired = _ACTIONS[action]
            current_settings = {"mute": self.muted, "deaf": self.deafened}
            if all(current_settings[key] is value for key, value in desired.items()):
                self.publish()
                return
            updated = await self.ipc.request("SET_VOICE_SETTINGS", desired, timeout=_HEARTBEAT_TIMEOUT)
            self.settings(updated)
            result = _object(updated.get("data"))
            if not all(result.get(key) is value for key, value in desired.items()):
                self.can_write = False
        except _Rejected:
            self.can_write = False
            self.muted = self.deafened = None
            self.settings_sequence = self.ipc.sequence
        self.publish()

    async def run(self) -> None:
        await self.subscribe()
        await self.bind_channel()
        event_task = asyncio.create_task(self.ipc.events.get())
        command_task = asyncio.create_task(self.commands.get())
        next_heartbeat = self.clock() + _HEARTBEAT_INTERVAL
        try:
            while not self.ipc.closed:
                binding = self.binding
                done, _ = await asyncio.wait((event_task, command_task), return_when=asyncio.FIRST_COMPLETED,
                                             timeout=max(0, next_heartbeat - self.clock()))
                if self.ipc.closed:
                    break
                if event_task in done:
                    incoming = event_task.result()
                    if incoming is None:
                        break
                    await self.on_event(*incoming)
                    event_task = asyncio.create_task(self.ipc.events.get())
                if self.clock() >= next_heartbeat:
                    await self.heartbeat()
                    next_heartbeat = self.clock() + _HEARTBEAT_INTERVAL
                if command_task.done():
                    action = command_task.result()
                    command_task = None
                    try:
                        await self.control(action, binding)
                    finally:
                        self.commands.task_done()
                    command_task = asyncio.create_task(self.commands.get())
        finally:
            if command_task is not None and command_task.done() and not command_task.cancelled():
                self.commands.task_done()
            tasks = [task for task in (event_task, command_task) if task is not None]
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
        raise _Unavailable


async def _authenticate(ipc: _IPC, client_id: str, ready_user: str, *, controls: bool) -> tuple[bool, float]:
    attempt = AuthorizationAttempt(client_id)
    reply = await ipc.request("AUTHORIZE", attempt.arguments(controls=controls), nonce=attempt.state, timeout=120)
    ipc.peer.check()
    if ipc.closed:
        raise _Unavailable
    grant = await attempt.exchange(reply)
    data = _object((await ipc.request("AUTHENTICATE", {"access_token": grant.token}))["data"])
    scopes = data.get("scopes")
    ipc.peer.check()
    if (_object(data.get("application")).get("id") != client_id
            or _object(data.get("user")).get("id") != ready_user
            or not isinstance(scopes, list) or VOICE_READ not in scopes):
        raise AuthorizationDenied
    return controls and VOICE_WRITE in grant.scopes and VOICE_WRITE in scopes, grant.expires_at


async def run_rpc(client_id: str, report: Callable[[dict], None], commands: asyncio.Queue[str], *,
                  login: bool = False, controls: bool = False) -> None:
    """Observe one Discord session. Start with login=True only after a user action."""
    writer = reader_task = peer = None
    report(_status("starting"))
    _discard_pending(commands)
    try:
        if not valid_app_id(client_id):
            raise AuthorizationDenied
        async with asyncio.timeout(9):
            reader, writer, peer = await _open_pipe()
        ipc = _IPC(reader, writer, peer)
        ready_user = await ipc.handshake(client_id)
        if not login:
            report(_status("needs_login"))
            return
        reader_task = asyncio.create_task(ipc.read_events())
        can_write, expires_at = await _authenticate(ipc, client_id, ready_user, controls=controls)
        expiration = asyncio.timeout_at(expires_at)
        try:
            async with expiration:
                await _VoiceSession(ipc, report, commands, can_write).run()
        except TimeoutError:
            if not expiration.expired():
                raise
            report(_status("needs_login"))
    except (_Rejected, AuthorizationDenied):
        report(_status("denied"))
    except (_Unavailable, AuthorizationUnavailable, OSError, EOFError, ValueError, RecursionError):
        report(_status("unavailable"))
    except asyncio.CancelledError:
        report(_status("unavailable"))
        raise
    finally:
        _discard_pending(commands)
        if reader_task is not None:
            reader_task.cancel()
            await asyncio.gather(reader_task, return_exceptions=True)
        if peer is not None:
            peer.close()
        if writer is not None:
            writer.close()
            with contextlib.suppress(OSError, TimeoutError):
                await asyncio.wait_for(writer.wait_closed(), _REQUEST_TIMEOUT)
