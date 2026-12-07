# SPDX-License-Identifier: AGPL-3.0-or-later
"""AirPods battery and in-ear state from their Bluetooth LE broadcasts.

Decoding follows LibrePods' linux/ble/blemanager.cpp (GPL-3.0). The broadcast
does not include the noise control mode, and nothing is sent to the AirPods.
Needs the optional `bleak` package.
"""

import asyncio
import logging
import threading
import time

log = logging.getLogger(__name__)

APPLE = 0x004C
MODELS = {0x1420: "AirPods Pro 2 (Lightning)", 0x2420: "AirPods Pro 2 (USB-C)"}
# Values seen in LibrePods; anything else is not shown.
ACTIVITY = {0x04: "Idle", 0x05: "Playing audio", 0x06: "On a call",
            0x07: "Ringing", 0x09: "Hanging up"}
MIN_SIGNAL = -75     # ignore weak broadcasts, likely someone else's
FRESH = 15           # seconds a reading stays valid


def parse(data):
    """Decode Apple's proximity pairing message, or return None."""
    if len(data) < 11 or data[0] != 0x07 or data[2] == 0x00:
        return None
    model = MODELS.get(data[3] << 8 | data[4])
    if not model:
        return None
    status, pods, power = data[5], data[6], data[7]
    flipped = not status & 0x20            # which bud is reporting
    in_case = bool(status & 0x40)
    swap = flipped ^ in_case
    flags = power >> 4

    def percent(nibble):
        return nibble * 10 if nibble <= 10 else None

    left = pods >> 4 if flipped else pods & 0x0F
    right = pods & 0x0F if flipped else pods >> 4
    return {
        "model": model,
        "left": {"battery": percent(left),
                 "charging": bool(flags & (0x02 if flipped else 0x01)),
                 "in_ear": bool(status & (0x08 if swap else 0x02))},
        "right": {"battery": percent(right),
                  "charging": bool(flags & (0x01 if flipped else 0x02)),
                  "in_ear": bool(status & (0x02 if swap else 0x08))},
        "case": {"battery": percent(power & 0x0F), "charging": bool(flags & 0x04)},
        "activity": ACTIVITY.get(data[10]),
    }


class Monitor:
    """Scans only while someone keeps asking, to leave the radio alone."""

    def __init__(self, idle_stop=8.0):
        self._idle_stop = idle_stop
        self._lock = threading.Lock()
        self._thread = None
        self._asked = 0.0
        self._best = None        # (time, signal, reading)
        self.error = None

    def snapshot(self):
        with self._lock:
            self._asked = time.monotonic()
            if not (self._thread and self._thread.is_alive()):
                self._thread = threading.Thread(target=self._run, daemon=True)
                self._thread.start()
            best = self._best
        fresh = best and time.monotonic() - best[0] < FRESH
        return {"reading": best[2] if fresh else None, "error": self.error}

    def heard(self, data, signal):
        """Keep the strongest recent broadcast; others nearby are weaker."""
        reading = parse(data)
        if not reading or signal < MIN_SIGNAL:
            return
        now = time.monotonic()
        with self._lock:
            if not self._best or now - self._best[0] > 4 or signal >= self._best[1] - 8:
                self._best = (now, signal, reading)

    def _run(self):
        try:
            from bleak import BleakScanner
        except ImportError:
            self.error = "Install the scanning package first: python -m pip install bleak"
            return
        try:
            asyncio.run(self._scan(BleakScanner))
        except Exception as error:   # bleak raises its own and WinRT errors
            log.warning("AirPods scan failed: %s", error)
            self.error = f"Bluetooth scan failed: {error}"

    async def _scan(self, scanner):
        def found(_device, advert):
            data = advert.manufacturer_data.get(APPLE)
            if data:
                self.heard(data, advert.rssi)

        async with scanner(found, scanning_mode="passive"):
            self.error = None
            while time.monotonic() - self._asked < self._idle_stop:
                await asyncio.sleep(0.5)
