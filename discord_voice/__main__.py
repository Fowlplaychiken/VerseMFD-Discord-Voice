# SPDX-License-Identifier: GPL-3.0-only
"""Run one Voice Comms companion while VerseMFD is open."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import os
import sys
from contextlib import AsyncExitStack, suppress

from websockets.exceptions import ConnectionClosed, WebSocketException

from . import bridge, link, valid_app_id
from .signal_bus import AlreadyRunning, LocalSignals, stop_running


def _notice(message, *, warning=False):
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    elif warning:
        # The portable launcher uses pythonw. Never put exceptions, names,
        # tokens or connection details in a dialog or file.
        with suppress(OSError, AttributeError):
            ctypes.WinDLL("user32").MessageBoxW(None, message, "Voice Comms", 0x30)


def _start_mfd():
    # The Store application identity is fixed. Never execute the link file's
    # "start" value or accept a path, URI or process arguments from the panel.
    try:
        os.startfile("shell:AppsFolder\\" + link.FAMILY + "!VerseMFD")
    except (OSError, AttributeError):
        raise link.NotReady("Open the Microsoft Store version of VerseMFD, then start Voice Comms.") from None


async def _connect(stack, signals, *, start_mfd):
    """Only wait for an absent listener during an explicit combined launch."""
    try:
        return await stack.enter_async_context(link.open_link())
    except link.Missing:
        if not start_mfd:
            raise
    if signals.stopping():
        return None
    await asyncio.to_thread(_start_mfd)
    # The module may publish a different port after startup. Read its link
    # afresh each time. A refusal from the module, invalid peer or protocol
    # error is final. Nothing below runs again after a successful handshake.
    async with asyncio.timeout(15):
        while not signals.stopping():
            await asyncio.sleep(0.25)
            if signals.stopping():
                break
            try:
                return await stack.enter_async_context(link.open_link())
            except link.Missing:
                continue
    return None


async def _run(args):
    if args.check:
        link.read_link()
        _notice("The Voice Comms link is configured. Start it to verify the running app.")
        return 0
    with LocalSignals() as signals:
        async with AsyncExitStack() as stack:
            ws = await _connect(stack, signals, start_mfd=args.with_versemfd)
            if ws is None or signals.stopping():
                return 0
            _notice("Connected to VerseMFD. Stop Voice Comms or quit VerseMFD to disconnect.")
            try:
                await bridge.serve(ws, signals, client_id=args.voice, login=args.login, controls=args.controls)
            except ConnectionClosed:
                pass
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--stop", action="store_true", help="Close the companion in this Windows session.")
    modes.add_argument("--check", action="store_true", help="Check the local setup without opening a session.")
    modes.add_argument("--with-versemfd", action="store_true", help="Open the Store version of VerseMFD if needed.")
    parser.add_argument("--voice", metavar="CLIENT_ID", help="Use Discord's approved desktop voice interface.")
    parser.add_argument("--login", action="store_true", help="Request a new Discord consent dialog.")
    parser.add_argument("--controls", action="store_true", help="Also request mic and deafen controls for trusted displays.")
    args = parser.parse_args(argv)
    if args.voice is not None and (args.stop or args.check):
        parser.error("--voice cannot be combined with --stop or --check.")
    if args.controls and not (args.voice and args.login):
        parser.error("--controls needs --voice and --login.")
    if args.login and not args.voice:
        parser.error("--login needs --voice and an approved application ID.")
    if args.voice is not None and not valid_app_id(args.voice):
        parser.error("Use a public numeric Discord application ID.")
    if sys.platform != "win32":
        _notice("Voice Comms requires Windows.", warning=True)
        return 2
    try:
        if args.stop:
            _notice("Stop requested." if stop_running() else "Voice Comms is already closed.")
            return 0
        return asyncio.run(_run(args))
    except KeyboardInterrupt:
        return 0
    except AlreadyRunning:
        _notice("Voice Comms is running. Open Stop Voice Comms.cmd before changing sources.",
                warning=args.login)
        return 1
    except link.NotReady as exc:
        _notice(str(exc), warning=True)
    except (OSError, ValueError, link._Invalid, RecursionError, WebSocketException):
        _notice("Open VerseMFD, allow Voice Comms under Add-ons, then start the companion again.", warning=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
