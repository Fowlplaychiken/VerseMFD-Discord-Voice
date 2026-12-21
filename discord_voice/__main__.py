# SPDX-License-Identifier: GPL-3.0-only
"""Run one Voice Comms companion while VerseMFD is open."""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import re
import sys
from contextlib import suppress

from websockets.exceptions import ConnectionClosed, WebSocketException

from . import bridge, link
from .signal_bus import AlreadyRunning, LocalSignals, stop_running


def _notice(message, *, warning=False):
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    elif warning:
        # The portable launcher uses pythonw. Never put exceptions, names,
        # tokens or connection details in a dialog or file.
        with suppress(OSError, AttributeError):
            ctypes.WinDLL("user32").MessageBoxW(None, message, "Voice Comms", 0x30)


async def _run(args):
    if args.check:
        link.read_link()
        _notice("The Voice Comms link is configured. Start it to verify the running app.")
        return 0
    with LocalSignals() as signals:
        async with link.open_link() as ws:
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
    modes.add_argument("--voice", metavar="CLIENT_ID", help="Use Discord's approved desktop voice interface.")
    parser.add_argument("--login", action="store_true", help="Request a new Discord consent dialog.")
    parser.add_argument("--controls", action="store_true", help="Also request mic and deafen controls for trusted displays.")
    args = parser.parse_args(argv)
    if args.controls and not (args.voice and args.login):
        parser.error("--controls needs --voice and --login.")
    if args.login and not args.voice:
        parser.error("--login needs --voice and an approved application ID.")
    if args.voice is not None and not re.fullmatch(r"[1-9][0-9]{0,19}", args.voice):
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
        _notice("Voice Comms is already running. Stop it first to change sources.")
        return 1
    except link.NotReady as exc:
        _notice(str(exc), warning=True)
    except (OSError, ValueError, link._Invalid, RecursionError, WebSocketException):
        _notice("Open VerseMFD, allow Voice Comms under Add-ons, then start the companion again.", warning=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
