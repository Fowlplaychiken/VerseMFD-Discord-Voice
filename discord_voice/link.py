# SPDX-License-Identifier: GPL-3.0-only
"""Local app link adapted from Wingman Navigation. See NOTICE.md."""

from __future__ import annotations

import asyncio
import ctypes
from contextlib import asynccontextmanager
from ctypes import wintypes
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
import socket
import stat
import struct

from websockets.asyncio.client import connect

from . import MARKETPLACE_ID, MODULE_ID

FAMILY = "VerseGuide.VerseMFD_3xejh9t981ba0"
ID = MODULE_ID
APP = "Voice Comms"
_IDS = (ID, MARKETPLACE_ID)
_MAX = 8192
_LOG = logging.Logger("voice_comms.private", level=logging.CRITICAL + 1)
_LOG.addHandler(logging.NullHandler())
_LOG.propagate = False


class NotReady(Exception):
    """Contains only a fixed message suitable for the installed user."""


class Missing(NotReady):
    """No descriptor or no listener. An application refusal is never missing."""


class _Invalid(Exception):
    pass


@dataclass(frozen=True)
class Link:
    port: int
    token: str = field(repr=False)
    module: str = ID


def _check(ok):
    if not ok:
        raise _Invalid()


def _unique(items):
    out = {}
    for k, v in items:
        _check(k not in out)
        out[k] = v
    return out


def _invalid_number(_):
    raise _Invalid()


def _object(text):
    _check(type(text) is str and 0 < len(text) <= _MAX)
    data = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_number)
    _check(type(data) is dict)
    return data


def read_link(module: str | None = None) -> Link:
    """A local link is an app-owned capability. Never log it or run its start field."""
    if module is None:
        available = []
        for name in _IDS:
            try:
                available.append(read_link(name))
            except Missing:
                continue
        if not available:
            raise Missing("Open VerseMFD and allow Voice Comms under Add-ons, then Modules.")
        if len(available) != 1:
            raise NotReady("Keep just one Voice Comms module running in VerseMFD, then try again.")
        return available[0]
    _check(module in _IDS)
    base = Path(os.environ["LOCALAPPDATA"])
    _check(base.is_absolute())
    path = base
    try:
        for part in ("Packages", FAMILY, "LocalState", "links", module + ".json"):
            path /= part
            info = path.lstat()
            _check(not stat.S_ISLNK(info.st_mode) and
                   not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        _check(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= _MAX)
        with path.open("rb") as f:
            desc = _object(f.read(_MAX + 1).decode("utf-8-sig"))
    except FileNotFoundError:
        raise Missing("Open VerseMFD and allow Voice Comms under Add-ons, then Modules.") from None
    _check(desc.get("app") == "VerseMFD" and desc.get("module") == module)
    port, token = desc.get("port"), desc.get("token")
    _check(type(port) is int and 29610 <= port <= 29629)
    _check(type(token) is str and re.fullmatch(r"[a-fA-F0-9]{32}", token))
    return Link(port, token, module)


def _owner_pid(server_port, client_port):
    # IPv4 TCP_TABLE_OWNER_PID_CONNECTIONS. Match the actual connected pair,
    # not an unrelated listener that previously held the same port.
    table = ctypes.WinDLL("iphlpapi").GetExtendedTcpTable
    table.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD), wintypes.BOOL,
                      wintypes.DWORD, ctypes.c_int, wintypes.DWORD]
    table.restype = wintypes.DWORD
    size = wintypes.DWORD()
    for _ in range(3):
        _check(size.value <= 8 * 1024 * 1024)
        buffer = ctypes.create_string_buffer(size.value) if size.value else None
        code = table(buffer, ctypes.byref(size), False, socket.AF_INET, 4, 0)
        if code == 122:  # The system-wide connection count can change between calls.
            continue
        _check(code == 0 and buffer is not None and len(buffer) >= 4)
        count, = struct.unpack_from("<I", buffer)
        _check(count * 24 + 4 <= len(buffer))
        for idx in range(count):
            state, local, lp, remote, rp, pid = struct.unpack_from("<I4sH2x4sH2xI", buffer, 4 + 24 * idx)
            if (state == 5 and local == remote == socket.inet_aton("127.0.0.1")
                    and socket.ntohs(lp) == server_port and socket.ntohs(rp) == client_port):
                return pid
        break
    raise _Invalid()


def verify_peer(server_port: int, client_port: int) -> None:
    """Only the Microsoft Store VerseMFD package may receive the saved token."""
    pid = _owner_pid(server_port, client_port)
    kernel = ctypes.WinDLL("kernel32")
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetPackageFamilyName.argtypes = [
        wintypes.HANDLE, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR
    ]
    kernel.GetPackageFamilyName.restype = wintypes.LONG
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    _check(handle)
    try:
        n = wintypes.UINT(128)
        buf = ctypes.create_unicode_buffer(n.value)
        _check(kernel.GetPackageFamilyName(handle, ctypes.byref(n), buf) == 0 and buf.value == FAMILY)
    finally:
        kernel.CloseHandle(handle)


@asynccontextmanager
async def open_link(module: str | None = None):
    """Check the Store peer before hello. Long-lived controls only time out setup."""
    _check(module is None or module in _IDS)
    sock = None
    try:
        async with asyncio.timeout(3.5) as startup:
            link = await asyncio.to_thread(read_link, module)
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setblocking(False)
            try:
                await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", link.port))
            except ConnectionRefusedError:
                raise Missing("Open VerseMFD, then start Voice Comms.") from None
            await asyncio.to_thread(verify_peer, link.port, sock.getsockname()[1])
            async with connect(
                f"ws://127.0.0.1:{link.port}/", sock=sock, proxy=None, compression=None,
                max_size=_MAX, max_queue=2, ping_interval=20, ping_timeout=5, open_timeout=1.2,
                close_timeout=0.2, logger=_LOG,
            ) as ws:
                sock = None  # The WebSocket transport owns it now.
                await ws.send(json.dumps({"t": "hello", "app": APP, "token": link.token}))
                first = _object(await ws.recv())
                if first.get("t") == "denied":
                    raise NotReady(f"Check {APP} under VerseMFD Add-ons.")
                _check(first.get("t") == "welcome" and first.get("app") == "VerseMFD"
                       and first.get("module") == link.module and first.get("port") == link.port)
                startup.reschedule(None)
                yield ws
    finally:
        if sock is not None:
            sock.close()
