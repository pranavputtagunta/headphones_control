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

from . import audio
from .media import Media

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

    def bud(battery, charging_bit, ear_bit):
        charging = bool(flags & charging_bit)
        # a charging bud can claim to be in an ear, so ignore that
        return {"battery": percent(battery), "charging": charging,
                "in_ear": bool(status & ear_bit) and not charging}

    left = pods >> 4 if flipped else pods & 0x0F
    right = pods & 0x0F if flipped else pods >> 4
    return {
        "model": model,
        "left": bud(left, 0x02 if flipped else 0x01, 0x08 if swap else 0x02),
        "right": bud(right, 0x01 if flipped else 0x02, 0x02 if swap else 0x08),
        "case": {"battery": percent(power & 0x0F), "charging": bool(flags & 0x04)},
        "activity": ACTIVITY.get(data[10]),
    }


class EarDetection:
    """Pause when a bud leaves an ear; resume once both are back.

    Behaves like AirPodsDesktop (SpriteOvO, GPL-3.0): only what was paused here
    is resumed, and the first reading just sets the starting point.
    """

    def __init__(self, media):
        self._media = media
        self.reset()

    def reset(self):
        self._both = None
        self.paused = []

    async def update(self, reading):
        both = reading["left"]["in_ear"] and reading["right"]["in_ear"]
        before, self._both = self._both, both
        if before is None or before == both:
            return
        if not both:
            self.paused = await self._media.pause()
        elif self.paused:
            apps, self.paused = self.paused, []
            await self._media.play(apps)


def airpods_are_output():
    return "AirPods" in audio.default_output_name()


class Monitor:
    """Scans only while ear detection is on or someone keeps asking."""

    def __init__(self, idle_stop=8.0, is_output=airpods_are_output, media=Media):
        self._is_output = is_output
        self._media = media
        self._ear = None         # an EarDetection while switched on
        self._idle_stop = idle_stop
        self._lock = threading.Lock()
        self._thread = None
        self._asked = 0.0
        self._best = None        # (time, signal, reading)
        self.error = None

    def snapshot(self):
        with self._lock:
            self._asked = time.monotonic()
            self._ensure_scanning()
            reading, ear = self._reading(), self._ear
        return {"reading": reading, "error": self.error,
                "ear_detection": ear is not None, "paused": bool(ear and ear.paused)}

    def set_ear_detection(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("ear_detection must be true or false")
        with self._lock:
            if not enabled:
                self._ear = None
            elif not self._ear:
                try:
                    self._ear = EarDetection(self._media())
                except ImportError:
                    raise OSError("Install the media package first: "
                                  "python -m pip install -r requirements.txt") from None
                self._ensure_scanning()

    def _ensure_scanning(self):
        if not (self._thread and self._thread.is_alive()):
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def _reading(self):
        best = self._best
        return best[2] if best and time.monotonic() - best[0] < FRESH else None

    async def tick(self):
        """Act on the latest reading if ear detection applies right now."""
        ear = self._ear
        if not ear:
            return
        # Never touch media that is playing somewhere other than the AirPods.
        if not self._is_output():
            ear.reset()
            return
        reading = self._reading()
        if reading:
            await ear.update(reading)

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
            while self._ear or time.monotonic() - self._asked < self._idle_stop:
                try:
                    await self.tick()
                except OSError as error:
                    log.warning("ear detection: %s", error)
                await asyncio.sleep(0.4)
