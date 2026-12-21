# SPDX-License-Identifier: GPL-3.0-only
"""Short-lived Windows events. No audio, usernames, messages or stored settings."""

import ctypes
import os
from ctypes import wintypes as w


_STOP = "Local\\VerseMFD.VoiceComms.Stop.v1"
_FOCUS = "Local\\VerseMFD.RadioFocus.v1."
_ALREADY_EXISTS = 183
_MODIFY_STATE = 0x0002


class AlreadyRunning(Exception):
    pass


def _kernel():
    if os.name != "nt":
        raise OSError("Voice Comms needs Windows.")
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.argtypes = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR]
    k.CreateEventW.restype = w.HANDLE
    k.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    k.OpenEventW.restype = w.HANDLE
    k.SetEvent.argtypes = [w.HANDLE]
    k.SetEvent.restype = w.BOOL
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.WaitForSingleObject.restype = w.DWORD
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    return k


def stop_running() -> bool:
    """Ask the companion in this Windows session to exit normally."""
    k = _kernel()
    event = k.OpenEventW(_MODIFY_STATE, False, _STOP)
    if not event:
        if ctypes.get_last_error() == 2:
            return False
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not k.SetEvent(event):
            raise ctypes.WinError(ctypes.get_last_error())
        return True
    finally:
        k.CloseHandle(event)


class LocalSignals:
    """Hold one event per app session and at most one radio event while active."""

    def __init__(self):
        self.kernel = _kernel()
        self.stop_handle = None
        self.focus_handle = None
        self.mode = "off"

    def _new(self, name, *, manual):
        ctypes.set_last_error(0)
        handle = self.kernel.CreateEventW(None, manual, False, name)
        error = ctypes.get_last_error()
        if not handle:
            raise ctypes.WinError(error)
        if error == _ALREADY_EXISTS:
            self.kernel.CloseHandle(handle)
            raise AlreadyRunning
        return handle

    def __enter__(self):
        self.stop_handle = self._new(_STOP, manual=True)
        return self

    def stopping(self):
        return self.kernel.WaitForSingleObject(self.stop_handle, 0) != 258  # WAIT_TIMEOUT

    def pulse(self, mode):
        if mode not in ("off", "lower", "silence"):
            raise ValueError("Unknown radio setting.")
        if mode != self.mode:
            if self.focus_handle:
                self.kernel.CloseHandle(self.focus_handle)
                self.focus_handle = None
            self.mode = "off"
            if mode != "off":
                self.focus_handle = self._new(_FOCUS + mode, manual=False)
                self.mode = mode
        if self.focus_handle and not self.kernel.SetEvent(self.focus_handle):
            raise ctypes.WinError(ctypes.get_last_error())

    def __exit__(self, *_):
        self.pulse("off")
        self.kernel.CloseHandle(self.stop_handle)
        self.stop_handle = None
