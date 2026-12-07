# SPDX-License-Identifier: AGPL-3.0-or-later
"""Windows Bluetooth: list paired devices and open the Sony control channel.

Python's socket module cannot connect by service UUID, so the connect call
goes to Winsock directly. Windows then looks up the RFCOMM channel itself.
The approach follows SonyHeadphonesClient (MIT, Plutoberth).
"""

import ctypes
import socket
import sys
import uuid
from ctypes import wintypes

SERVICE_UUID = uuid.UUID("96CC203E-5068-46AD-B32D-E316F5E069BA")


class _SystemTime(ctypes.Structure):
    _fields_ = [(name, wintypes.WORD) for name in (
        "year", "month", "weekday", "day", "hour", "minute", "second", "ms")]


class _DeviceInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("address", ctypes.c_ulonglong),
        ("device_class", wintypes.ULONG),
        ("connected", wintypes.BOOL),
        ("remembered", wintypes.BOOL),
        ("authenticated", wintypes.BOOL),
        ("last_seen", _SystemTime),
        ("last_used", _SystemTime),
        ("name", wintypes.WCHAR * 248),
    ]


class _SearchParams(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("return_authenticated", wintypes.BOOL),
        ("return_remembered", wintypes.BOOL),
        ("return_unknown", wintypes.BOOL),
        ("return_connected", wintypes.BOOL),
        ("issue_inquiry", wintypes.BOOL),
        ("timeout_multiplier", ctypes.c_ubyte),
        ("radio", wintypes.HANDLE),
    ]


class _SockAddrBth(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("family", wintypes.USHORT),
        ("address", ctypes.c_ulonglong),
        ("service", ctypes.c_ubyte * 16),
        ("port", wintypes.ULONG),
    ]


def paired_devices():
    """Return [(name, address, connected)] for devices paired with this PC."""
    if sys.platform != "win32":
        raise OSError("Only Windows is supported")
    api = ctypes.WinDLL("bthprops.cpl")
    api.BluetoothFindFirstDevice.restype = wintypes.HANDLE
    api.BluetoothFindFirstDevice.argtypes = [
        ctypes.POINTER(_SearchParams), ctypes.POINTER(_DeviceInfo)]
    api.BluetoothFindNextDevice.argtypes = [wintypes.HANDLE, ctypes.POINTER(_DeviceInfo)]
    api.BluetoothFindDeviceClose.argtypes = [wintypes.HANDLE]

    params = _SearchParams(size=ctypes.sizeof(_SearchParams), return_authenticated=True,
                           return_remembered=True, return_connected=True)
    info = _DeviceInfo(size=ctypes.sizeof(_DeviceInfo))
    handle = api.BluetoothFindFirstDevice(ctypes.byref(params), ctypes.byref(info))
    if not handle:
        return []
    found = []
    try:
        while True:
            found.append((info.name, info.address, bool(info.connected)))
            if not api.BluetoothFindNextDevice(handle, ctypes.byref(info)):
                return found
    finally:
        api.BluetoothFindDeviceClose(handle)


def find_headphones():
    """Return (name, address) of a paired XM4, preferring a connected one."""
    matches = [d for d in paired_devices() if "WH-1000XM4" in d[0]]
    if not matches:
        raise OSError("No paired WH-1000XM4 found. Pair it in Windows Bluetooth settings.")
    matches.sort(key=lambda d: not d[2])
    name, address, connected = matches[0]
    if not connected:
        raise OSError(f"{name} is paired but not connected. Turn it on and connect it.")
    return name, address


def open_control_channel(address, timeout=10.0):
    """Return a connected RFCOMM socket to the headphones' control service."""
    sock = socket.socket(socket.AF_BLUETOOTH, socket.SOCK_STREAM, socket.BTPROTO_RFCOMM)
    try:
        ws2 = ctypes.WinDLL("ws2_32", use_last_error=True)
        ws2.connect.argtypes = [ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int]
        target = _SockAddrBth(
            family=socket.AF_BLUETOOTH, address=address,
            service=(ctypes.c_ubyte * 16)(*SERVICE_UUID.bytes_le), port=0)
        if ws2.connect(sock.fileno(), ctypes.byref(target), ctypes.sizeof(target)):
            code = ctypes.get_last_error()
            raise OSError(
                f"Could not open the control channel (Windows error {code}). "
                "Close Sony Headphones Connect on your phone and try again.")
        sock.settimeout(timeout)
        return sock
    except BaseException:
        sock.close()
        raise
