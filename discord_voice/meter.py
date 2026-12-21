"""Read the Windows Discord audio activity signal without opening a stream."""

from __future__ import annotations

import asyncio
import ctypes as C
import math
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass
from enum import Enum
from pathlib import PureWindowsPath
from uuid import UUID

_POLL_PERIOD = 0.15
_HEARTBEAT = 0.75
_REFRESH_PERIOD = 0.9
_STALE_AFTER = 0.6
_SILENCE_HOLD = 0.45
_START_PEAK = 0.015
_KEEP_PEAK = 0.007

_DISCORD_IMAGES = {
    "discord": "discord.exe",
    "discordcanary": "discordcanary.exe",
    "discordptb": "discordptb.exe",
}
_APP_VERSION = re.compile(r"app-[0-9]+(?:\.[0-9]+){2,3}")

# GUIDs use Windows native byte order. The byte array supplies the SDK's 16 bytes.
_Guid = C.c_ubyte * 16
_LOCAL_APP_DATA = _Guid.from_buffer_copy(UUID("f1b32785-6fba-4fcf-9d55-7b8e7f157091").bytes_le)
_MM_DEVICE_ENUMERATOR = _Guid.from_buffer_copy(UUID("bcde0395-e52f-467c-8e3d-c4579291692e").bytes_le)
_DEVICE_ENUMERATOR = _Guid.from_buffer_copy(UUID("a95664d2-9614-4f35-a746-de8db63617e6").bytes_le)
_SESSION_MANAGER = _Guid.from_buffer_copy(UUID("77aa99a0-1bd6-484f-8bc7-2c654c9a9b6f").bytes_le)
_SESSION_CONTROL = _Guid.from_buffer_copy(UUID("bfb7ff88-7239-4fc9-8fa2-07c950be9c6d").bytes_le)
_AUDIO_METER = _Guid.from_buffer_copy(UUID("c02216f6-8c67-4b5b-9d00-d008e73e0064").bytes_le)
_SESSION_VOLUME = _Guid.from_buffer_copy(UUID("87ce5498-68d6-44e5-9215-6da47ef883d8").bytes_le)

_Pointer = C.c_void_p
_PointerOut = C.POINTER(_Pointer)
_HRESULT = C.c_int32
_DWORD = C.c_uint32
_BOOL = C.c_int32
_CLSCTX_ALL = 23
_RENDER = 0
_DEVICE_STATE_ACTIVE = 1
_SESSION_INACTIVE = 0
_SESSION_ACTIVE = 1
_PROCESS_IMAGE_ACCESS = 0x1000 | 0x100000  # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
_WAIT_TIMEOUT = 258


def _is_discord_image(image: str, local_app_data: str) -> bool:
    path = PureWindowsPath(image)
    root = PureWindowsPath(local_app_data)
    if not path.is_absolute() or not root.is_absolute():
        return False
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    if len(parts) != 3:
        return False
    channel, version, executable = (part.casefold() for part in parts)
    return (
        _DISCORD_IMAGES.get(channel) == executable
        and _APP_VERSION.fullmatch(version) is not None
    )


def _bind(dll, name, result_type, *argument_types):
    method = getattr(dll, name)
    method.argtypes = argument_types
    method.restype = result_type
    return method


def _invoke(interface, slot, result_type, argument_types, *arguments):
    vtable = C.cast(interface, C.POINTER(C.POINTER(_Pointer))).contents
    method = C.WINFUNCTYPE(result_type, _Pointer, *argument_types)(vtable[slot])
    return method(interface, *arguments)


def _release(interface):
    _invoke(interface, 2, _DWORD, ())  # IUnknown::Release


def _read(interface, slot, value_type):
    value = value_type()
    result = _invoke(interface, slot, _HRESULT, (C.POINTER(value_type),), C.byref(value))
    if result != 0:
        return None
    return value.value


def _get_interface(scope, interface, slot, argument_types, *arguments):
    result = _Pointer()
    status = _invoke(
        interface, slot, _HRESULT, (*argument_types, _PointerOut), *arguments, C.byref(result)
    )
    # Each successful out pointer carries one reference, even if a later step fails.
    if status != 0 or not result:
        return None
    scope.callback(_release, result)
    return result


class _WindowsAudio:
    def __init__(self):
        ole32 = C.WinDLL("ole32.dll")
        kernel32 = C.WinDLL("kernel32.dll")
        shell32 = C.WinDLL("shell32.dll")
        self.initialize = _bind(ole32, "CoInitializeEx", _HRESULT, _Pointer, _DWORD)
        self.uninitialize = _bind(ole32, "CoUninitialize", None)
        self.create = _bind(
            ole32, "CoCreateInstance", _HRESULT, C.POINTER(_Guid), _Pointer,
            _DWORD, C.POINTER(_Guid), _PointerOut,
        )
        self.free = _bind(ole32, "CoTaskMemFree", None, _Pointer)
        self.known_folder = _bind(
            shell32, "SHGetKnownFolderPath", _HRESULT, C.POINTER(_Guid), _DWORD,
            _Pointer, _PointerOut,
        )
        self.open_process = _bind(kernel32, "OpenProcess", _Pointer, _DWORD, _BOOL, _DWORD)
        self.close_handle = _bind(kernel32, "CloseHandle", _BOOL, _Pointer)
        self.wait = _bind(kernel32, "WaitForSingleObject", _DWORD, _Pointer, _DWORD)
        self.process_image = _bind(
            kernel32, "QueryFullProcessImageNameW", _BOOL, _Pointer, _DWORD,
            C.POINTER(C.c_wchar), C.POINTER(_DWORD),
        )

    @contextmanager
    def open(self, stop: threading.Event) -> Iterator[_RenderMeter]:
        if self.initialize(None, 0) < 0:  # COINIT_MULTITHREADED
            raise OSError("Windows audio initialization failed")
        try:
            with ExitStack() as scope:
                enumerator = _Pointer()
                status = self.create(
                    C.byref(_MM_DEVICE_ENUMERATOR), None, _CLSCTX_ALL,
                    C.byref(_DEVICE_ENUMERATOR), C.byref(enumerator),
                )
                if status != 0 or not enumerator:
                    raise OSError("Windows render endpoint enumeration unavailable")
                scope.callback(_release, enumerator)
                yield _RenderMeter(self, enumerator, self.local_app_data(), stop, scope)
        finally:
            self.uninitialize()

    def local_app_data(self):
        path = _Pointer()
        try:
            status = self.known_folder(C.byref(_LOCAL_APP_DATA), 0, None, C.byref(path))
            if status != 0 or not path:
                raise OSError("Windows Local AppData unavailable")
            return C.wstring_at(path)
        finally:
            self.free(path)

    def discord_process(self, pid, local_app_data, scope):
        handle = self.open_process(_PROCESS_IMAGE_ACCESS, False, pid)
        if not handle:
            return None
        with ExitStack() as candidate:
            candidate.callback(self.close_handle, handle)
            image = C.create_unicode_buffer(32768)
            length = _DWORD(len(image))
            if not self.process_image(handle, 0, image, C.byref(length)):
                return None
            if not _is_discord_image(image.value, local_app_data):
                return None
            if self.wait(handle, 0) != _WAIT_TIMEOUT:
                return None
            scope.callback(candidate.pop_all().close)
            return handle


@dataclass
class _RenderSession:
    process: int
    control: _Pointer
    volume: _Pointer | None
    meter: _Pointer | None

    def peak(self, api: _WindowsAudio) -> float | None:
        if api.wait(self.process, 0) != _WAIT_TIMEOUT:
            return None
        state = _read(self.control, 3, C.c_int)  # IAudioSessionControl::GetState
        if state == _SESSION_INACTIVE:
            return 0.0
        if state != _SESSION_ACTIVE:
            return None
        if self.volume and _read(self.volume, 6, _BOOL):  # ISimpleAudioVolume::GetMute
            return 0.0
        if self.meter:
            peak = _read(self.meter, 3, C.c_float)  # IAudioMeterInformation::GetPeakValue
            if peak is not None and math.isfinite(peak):
                return min(1.0, max(0.0, peak))
        return None


class _Observation(Enum):
    NO_SESSION = "waiting"


class _RenderMeter:
    def __init__(self, api, enumerator, local_app_data, stop, scope):
        self.api = api
        self.enumerator = enumerator
        self.local_app_data = local_app_data
        self.stop = stop
        self.session_scope = scope.enter_context(ExitStack())
        self.sessions: list[_RenderSession] = []
        self.refresh_at = 0.0
        self.enumerated = False

    def refresh(self):
        self.enumerated = False
        self.sessions.clear()
        self.session_scope.close()
        processes = {}
        with ExitStack() as scope:
            devices = _get_interface(
                scope, self.enumerator, 3, (C.c_int, _DWORD), _RENDER, _DEVICE_STATE_ACTIVE,
            )  # IMMDeviceEnumerator::EnumAudioEndpoints
            if not devices:
                return
            # IMMDeviceCollection::GetCount and ::Item
            for index in range(_read(devices, 3, _DWORD) or 0):
                if self.stop.is_set():
                    break
                with ExitStack() as device_scope:
                    device = _get_interface(device_scope, devices, 4, (_DWORD,), index)
                    if device:
                        self._collect_device(device_scope, device, processes)

    def _collect_device(self, scope, device, processes):
        manager = _get_interface(
            scope, device, 3, (C.POINTER(_Guid), _DWORD, _Pointer),
            C.byref(_SESSION_MANAGER), _CLSCTX_ALL, None,
        )  # IMMDevice::Activate
        if not manager:
            return
        sessions = _get_interface(scope, manager, 5, ())  # IAudioSessionManager2::GetSessionEnumerator
        if not sessions:
            return
        # IAudioSessionEnumerator::GetCount and ::GetSession
        count = _read(sessions, 3, C.c_int)
        if count is None or count < 0:
            return
        self.enumerated = True
        for index in range(count):
            if self.stop.is_set():
                break
            with ExitStack() as session_scope:
                session = _get_interface(session_scope, sessions, 4, (C.c_int,), index)
                if session:
                    self._collect_session(session_scope, session, processes)

    def _collect_session(self, scope, session, processes):
        query = (C.POINTER(_Guid),)
        control = _get_interface(scope, session, 0, query, C.byref(_SESSION_CONTROL))
        if not control:
            return
        # GetProcessId must return S_OK. A multi-process session returns a different success code.
        pid = _read(control, 14, _DWORD)
        if not pid:
            return
        if pid not in processes:
            processes[pid] = self.api.discord_process(pid, self.local_app_data, self.session_scope)
        process = processes[pid]
        if not process:
            return
        volume = _get_interface(scope, session, 0, query, C.byref(_SESSION_VOLUME))
        meter = _get_interface(scope, session, 0, query, C.byref(_AUDIO_METER))
        self.session_scope.callback(scope.pop_all().close)
        self.sessions.append(_RenderSession(process, control, volume, meter))

    def peak(self) -> float | _Observation | None:
        if time.monotonic() >= self.refresh_at:
            self.refresh()
            self.refresh_at = time.monotonic() + _REFRESH_PERIOD
        if self.enumerated and not self.sessions:
            return _Observation.NO_SESSION
        peaks = (session.peak(self.api) for session in self.sessions if not self.stop.is_set())
        return max((peak for peak in peaks if peak is not None), default=None)


_Reading = tuple[float, float | _Observation | None]


def _poll_native(stop: threading.Event, readings: deque[_Reading]) -> None:
    if sys.platform != "win32":
        return
    while not stop.is_set():
        try:
            with _WindowsAudio().open(stop) as meter:
                while not stop.is_set():
                    started_at = time.monotonic()
                    peak = meter.peak()
                    readings.append((time.monotonic(), peak))
                    stop.wait(max(0.0, _POLL_PERIOD - (time.monotonic() - started_at)))
        except OSError:
            readings.append((time.monotonic(), None))
            stop.wait(_REFRESH_PERIOD)


class _Activity:
    def __init__(self):
        self.last_signal: float | None = None

    def update(self, reading: _Reading | None, now: float) -> dict:
        if reading is None or reading[1] is None or now - reading[0] > _STALE_AFTER:
            self.last_signal = None
            return {"state": "unavailable", "active": False, "level": None}
        sampled_at, peak = reading
        if peak is _Observation.NO_SESSION:
            self.last_signal = None
            return {"state": "waiting", "active": False, "level": None}
        active = self.last_signal is not None and now - self.last_signal <= _SILENCE_HOLD
        if peak >= (_KEEP_PEAK if active else _START_PEAK):
            self.last_signal = sampled_at
            active = now - sampled_at <= _SILENCE_HOLD
        elif not active:
            self.last_signal = None
        return {"state": "active" if active else "idle", "active": active, "level": round(peak * 100)}


async def run_meter(report: Callable[[dict], None]) -> None:
    """Report Discord audio activity on the caller's event loop until cancelled."""
    stop = threading.Event()
    readings: deque[_Reading] = deque(maxlen=1)
    worker = asyncio.create_task(asyncio.to_thread(_poll_native, stop, readings))
    activity = _Activity()
    last_report = None
    reported_at = -math.inf
    latest = None
    try:
        while True:
            if worker.done():
                worker.result()
            with suppress(IndexError):
                latest = readings.pop()
            now = time.monotonic()
            status = activity.update(latest, now)
            if (
                last_report is None
                or status["state"] != last_report["state"]
                or (status["active"] and status != last_report)
                or now - reported_at >= _HEARTBEAT
            ):
                last_report = status.copy()
                reported_at = now
                report(status)
            await asyncio.sleep(_POLL_PERIOD)
    finally:
        stop.set()
        await asyncio.shield(worker)
