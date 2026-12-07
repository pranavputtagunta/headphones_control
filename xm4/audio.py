# SPDX-License-Identifier: AGPL-3.0-or-later
"""Hear what Windows is playing to the headphones (WASAPI loopback capture).

This is the output stream, not the microphone. Samples stay in memory.
All calls on a Loopback object must come from the thread that created it.
"""

import ctypes
import sys
import uuid
from array import array
from ctypes import wintypes

_CLSID_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IID_AUDIO_CLIENT = "1CB9AD4C-DBFA-4C32-B178-C2F568A703B2"
_IID_CAPTURE_CLIENT = "C8ADBD64-E71E-48A0-A4DE-185C395CD317"
_IID_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"
_PKEY_FRIENDLY_NAME = "A45C254E-DF1C-4EFD-8020-67D146A850E0"
_SUBTYPE_FLOAT = "00000003-0000-0010-8000-00AA00389B71"

_CLSCTX_ALL = 23
_LOOPBACK = 0x00020000
_SILENT = 0x2


class _Guid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    def __init__(self, text):
        super().__init__((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _Guid), ("pid", wintypes.DWORD)]


class _PropVariant(ctypes.Structure):
    _fields_ = [("vt", wintypes.WORD), ("reserved", wintypes.WORD * 3),
                ("pointer", ctypes.c_void_p), ("extra", ctypes.c_void_p)]


class _WaveFormat(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", wintypes.WORD), ("channels", wintypes.WORD),
                ("rate", wintypes.DWORD), ("bytes_per_second", wintypes.DWORD),
                ("block_align", wintypes.WORD), ("bits", wintypes.WORD),
                ("extra_size", wintypes.WORD)]


def _call(obj, index, argtypes, *args):
    """Call method number `index` of a COM object, raising OSError on failure."""
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    prototype = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
    result = prototype(table[index])(obj, *args)
    if result < 0:
        raise OSError(f"Windows audio error 0x{result & 0xFFFFFFFF:08X}")


def _release(obj):
    if obj:
        table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)


_OUT = ctypes.POINTER(ctypes.c_void_p)


def _friendly_name(device):
    ole32 = ctypes.WinDLL("ole32")
    store = ctypes.c_void_p()
    _call(device, 4, [wintypes.DWORD, _OUT], 0, ctypes.byref(store))
    try:
        key = _PropertyKey(_Guid(_PKEY_FRIENDLY_NAME), 14)
        value = _PropVariant()
        _call(store, 5, [ctypes.POINTER(_PropertyKey), ctypes.POINTER(_PropVariant)],
              ctypes.byref(key), ctypes.byref(value))
        name = ctypes.wstring_at(value.pointer) if value.vt == 31 else ""
        ole32.PropVariantClear(ctypes.byref(value))
        return name
    finally:
        _release(store)


def _output_devices():
    """Return [(name, IMMDevice)] for active outputs. The caller releases them."""
    ole32 = ctypes.WinDLL("ole32")
    enumerator = ctypes.c_void_p()
    result = ole32.CoCreateInstance(
        ctypes.byref(_Guid(_CLSID_ENUMERATOR)), None, _CLSCTX_ALL,
        ctypes.byref(_Guid(_IID_ENUMERATOR)), ctypes.byref(enumerator))
    if result < 0:
        raise OSError("Could not reach Windows audio.")
    collection = ctypes.c_void_p()
    try:
        _call(enumerator, 3, [ctypes.c_int, wintypes.DWORD, _OUT], 0, 1, ctypes.byref(collection))
        count = wintypes.UINT()
        _call(collection, 3, [ctypes.POINTER(wintypes.UINT)], ctypes.byref(count))
        devices = []
        for i in range(count.value):
            device = ctypes.c_void_p()
            _call(collection, 4, [wintypes.UINT, _OUT], i, ctypes.byref(device))
            devices.append((_friendly_name(device), device))
        return devices
    finally:
        _release(collection)
        _release(enumerator)


def default_output_name():
    """Name of the output Windows is currently playing to ("" if none)."""
    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitializeEx(None, 0)
    enumerator, device = ctypes.c_void_p(), ctypes.c_void_p()
    try:
        if ole32.CoCreateInstance(
                ctypes.byref(_Guid(_CLSID_ENUMERATOR)), None, _CLSCTX_ALL,
                ctypes.byref(_Guid(_IID_ENUMERATOR)), ctypes.byref(enumerator)) < 0:
            return ""
        _call(enumerator, 4, [ctypes.c_int, ctypes.c_int, _OUT], 0, 1, ctypes.byref(device))
        return _friendly_name(device)
    except OSError:
        return ""
    finally:
        _release(device)
        _release(enumerator)
        ole32.CoUninitialize()


def pick_output(names, wanted="WH-1000XM4"):
    """Index of the headphones' music output, preferring it over hands-free."""
    matches = [i for i, name in enumerate(names) if wanted in name]
    matches.sort(key=lambda i: "hands-free" in names[i].lower())
    return matches[0] if matches else None


class Loopback:
    """Mono samples of whatever is playing on the headphones."""

    def __init__(self):
        if sys.platform != "win32":
            raise OSError("Only Windows is supported")
        self._ole32 = ctypes.WinDLL("ole32")
        self._ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        self._ole32.CoInitializeEx(None, 0)
        self._client = ctypes.c_void_p()
        self._capture = ctypes.c_void_p()
        self._volume = ctypes.c_void_p()
        try:
            self._open()
        except BaseException:
            self.close()
            raise

    def _open(self):
        devices = _output_devices()
        try:
            index = pick_output([name for name, _ in devices])
            if index is None:
                raise OSError("Windows has no active WH-1000XM4 sound output.")
            self.name, device = devices[index]
            _call(device, 3, [ctypes.POINTER(_Guid), wintypes.DWORD, ctypes.c_void_p, _OUT],
                  ctypes.byref(_Guid(_IID_AUDIO_CLIENT)), _CLSCTX_ALL, None,
                  ctypes.byref(self._client))
            _call(device, 3, [ctypes.POINTER(_Guid), wintypes.DWORD, ctypes.c_void_p, _OUT],
                  ctypes.byref(_Guid(_IID_ENDPOINT_VOLUME)), _CLSCTX_ALL, None,
                  ctypes.byref(self._volume))
        finally:
            for _, device in devices:
                _release(device)

        pointer = ctypes.c_void_p()
        _call(self._client, 8, [_OUT], ctypes.byref(pointer))
        try:
            fmt = _WaveFormat.from_address(pointer.value)
            self.rate, self.channels = fmt.rate, fmt.channels
            is_float = fmt.tag == 3 or (
                fmt.tag == 0xFFFE
                and ctypes.string_at(pointer.value + 24, 16) == uuid.UUID(_SUBTYPE_FLOAT).bytes_le)
            if is_float and fmt.bits == 32:
                self._type, self._scale = "f", 1.0
            elif not is_float and fmt.bits == 16:
                self._type, self._scale = "h", 1 / 32768
            else:
                raise OSError("Unsupported Windows audio format.")
            self._frame_size = fmt.block_align
            _call(self._client, 3,
                  [ctypes.c_int, wintypes.DWORD, ctypes.c_longlong, ctypes.c_longlong,
                   ctypes.c_void_p, ctypes.c_void_p],
                  0, _LOOPBACK, 10_000_000, 0, pointer, None)
        finally:
            self._ole32.CoTaskMemFree(pointer)
        _call(self._client, 14, [ctypes.POINTER(_Guid), _OUT],
              ctypes.byref(_Guid(_IID_CAPTURE_CLIENT)), ctypes.byref(self._capture))
        _call(self._client, 10, [])

    def volume(self):
        """The headphones' Windows volume from 0 to 1, or None when muted."""
        muted = wintypes.BOOL()
        _call(self._volume, 15, [ctypes.POINTER(wintypes.BOOL)], ctypes.byref(muted))
        level = ctypes.c_float()
        _call(self._volume, 9, [ctypes.POINTER(ctypes.c_float)], ctypes.byref(level))
        return None if muted.value else level.value

    def read(self):
        """Return the samples captured since the last call (empty when idle)."""
        samples = []
        size = wintypes.UINT()
        while True:
            _call(self._capture, 5, [ctypes.POINTER(wintypes.UINT)], ctypes.byref(size))
            if not size.value:
                return samples
            data = ctypes.c_void_p()
            frames, flags = wintypes.UINT(), wintypes.DWORD()
            _call(self._capture, 3,
                  [_OUT, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.DWORD),
                   ctypes.c_void_p, ctypes.c_void_p],
                  ctypes.byref(data), ctypes.byref(frames), ctypes.byref(flags), None, None)
            if flags.value & _SILENT:
                samples.extend([0.0] * frames.value)
            else:
                block = array(self._type, ctypes.string_at(data, frames.value * self._frame_size))
                left = block[0::self.channels]
                right = block[1::self.channels] if self.channels > 1 else left
                half = self._scale / 2
                samples.extend((a + b) * half for a, b in zip(left, right))
            _call(self._capture, 4, [wintypes.UINT], frames.value)

    def close(self):
        if self._client:
            try:
                _call(self._client, 11, [])
            except OSError:
                pass
        _release(self._volume)
        _release(self._capture)
        _release(self._client)
        self._volume = self._capture = self._client = ctypes.c_void_p()
        self._ole32.CoUninitialize()
