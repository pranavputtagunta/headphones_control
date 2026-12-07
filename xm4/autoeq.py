# SPDX-License-Identifier: AGPL-3.0-or-later
"""Nudge the equalizer around a base curve.

Two independent rules, both heuristics, added together and kept within a limit:

* song: where the music is weaker than a typical balance, boost a little;
  where it is stronger, cut a little. One step at a time.
* volume: at low volume the ear hears less bass and treble, so add some.
"""

import cmath
import logging
import math
import threading
import time

log = logging.getLogger(__name__)

# Clear Bass, 400 Hz, 1 kHz, 2.5 kHz, 6.3 kHz, 16 kHz
EDGES = [(40, 200), (250, 630), (630, 1600), (1600, 4000), (4000, 10000), (10000, 20000)]
# Assumed balance of typical music, in dB per octave. A starting point to tune.
REFERENCE = [6.0, 3.0, 0.0, -4.0, -8.0, -16.0]
BLOCK = 4096
STEPS_PER_DB = 0.25
LIMITS = (1, 2, 3)          # most a band may move from the base curve
# Volume rule: nothing at or above QUIET_FROM, the full boost at FULL_AT or below.
QUIET_FROM, FULL_AT = 0.60, 0.15
LOUDNESS_SHAPE = [1.0, 0.0, 0.0, 0.0, 0.5, 1.0]   # share of the limit per band

_WINDOW = [0.5 - 0.5 * math.cos(2 * math.pi * i / BLOCK) for i in range(BLOCK)]
_TWIDDLE = [cmath.exp(-2j * math.pi * i / BLOCK) for i in range(BLOCK // 2)]


def _fft(x):
    n = len(x)
    if n == 1:
        return x
    even, odd = _fft(x[0::2]), _fft(x[1::2])
    step = BLOCK // n
    turned = [_TWIDDLE[k * step] * odd[k] for k in range(n // 2)]
    return ([e + t for e, t in zip(even, turned)]
            + [e - t for e, t in zip(even, turned)])


def band_powers(samples, rate):
    """Power per octave in each band, for one block of BLOCK samples."""
    spectrum = _fft([s * w for s, w in zip(samples, _WINDOW)])
    powers = []
    for low, high in EDGES:
        first = max(1, round(low * BLOCK / rate))
        last = min(BLOCK // 2, round(high * BLOCK / rate))
        total = sum(abs(v) ** 2 for v in spectrum[first:last])
        powers.append(total / math.log2(high / low))
    return powers


def wanted_offsets(powers, limit):
    """Unrounded change per band, from averaged band powers."""
    levels = [10 * math.log10(p + 1e-12) for p in powers]
    mean_level, mean_reference = sum(levels) / 6, sum(REFERENCE) / 6
    raw = [-((l - mean_level) - (r - mean_reference)) * STEPS_PER_DB
           for l, r in zip(levels, REFERENCE)]
    raw = [max(-limit, min(limit, v)) for v in raw]
    middle = sum(raw) / 6   # change the balance, not the overall level
    return [max(-limit, min(limit, v - middle)) for v in raw]


def step_towards(current, wanted):
    """Move each band at most one step, ignoring small differences."""
    return [c + (w - c > 0.6) - (c - w > 0.6) for c, w in zip(current, wanted)]


def loudness_offsets(volume, limit):
    """Unrounded boost per band for a Windows volume from 0 to 1."""
    amount = max(0.0, min(1.0, (QUIET_FROM - volume) / (QUIET_FROM - FULL_AT)))
    return [share * amount * limit for share in LOUDNESS_SHAPE]


def settle(current, wanted):
    """Go to the wanted value, ignoring changes too small to matter."""
    return [round(w) if abs(w - c) > 0.6 else c for c, w in zip(current, wanted)]


def check_curve(values):
    if (not isinstance(values, list) or len(values) != 6
            or any(type(v) is not int or not -10 <= v <= 10 for v in values)):
        raise ValueError("a curve is six whole numbers from -10 to 10")
    return list(values)


class AutoEq:
    """Runs the adjusting loop in a thread.

    `source_factory` returns an object with `rate`, `read()`, `volume()` and `close()`.
    It is created and used only on that thread.
    """

    def __init__(self, headphones, source_factory, interval=5.0):
        self._headphones = headphones
        self._source_factory = source_factory
        self._interval = interval
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._start_error = None
        self._lock = threading.Lock()    # base, limit, offsets and EQ writes
        self._thread = None
        self._before = None
        self.base = [0] * 6
        self.limit = 2
        self.song, self.volume = True, False
        self._song_offsets = [0] * 6
        self._loud_offsets = [0] * 6
        self.volume_level = None
        self.listening = False
        self.error = None

    @property
    def running(self):
        return bool(self._thread and self._thread.is_alive() and not self._stop.is_set())

    @property
    def offsets(self):
        """Total change from the base curve, within the limit."""
        return [max(-self.limit, min(self.limit, s + v))
                for s, v in zip(self._song_offsets, self._loud_offsets)]

    def start(self, base, limit=2, song=True, volume=False):
        self.configure(base, limit, song, volume)
        self._before = self._headphones.state().get("equalizer")
        if not self._before:
            raise OSError("The headphones have not reported their equalizer yet.")
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        if not self._ready.wait(10) or self._start_error:
            self._stop.set()
            raise OSError(self._start_error or "Windows audio did not respond.")
        try:
            with self._lock:
                # Only the Manual slot is written, so Custom 1 and 2 stay as they are.
                self._headphones.apply("eq_preset", "manual")
                self._write()
        except OSError:
            self.stop(restore=False)
            raise

    def configure(self, base, limit, song=True, volume=False):
        """Set the base curve, strength and rules; applies at once if running."""
        base = check_curve(base)
        if limit not in LIMITS:
            raise ValueError("strength must be 1, 2 or 3")
        if type(song) is not bool or type(volume) is not bool:
            raise ValueError("song and volume must be true or false")
        with self._lock:
            self.base, self.limit = base, limit
            self.song, self.volume = song, volume
            self._song_offsets = [max(-limit, min(limit, v)) for v in self._song_offsets] \
                if song else [0] * 6
            if not volume:
                self._loud_offsets = [0] * 6
            if self.running and self._ready.is_set():
                self._write()

    def stop(self, restore=True):
        """Stop adjusting. With restore, put back the equalizer found at start."""
        was_running = self.running
        self._stop.set()
        if self._thread:
            self._thread.join(5)
        if not (restore and was_running and self._before):
            return
        before = self._before
        try:
            with self._lock:
                if before["preset"] == "manual":
                    self._headphones.apply("eq_bands", {
                        "clear_bass": before["clear_bass"], "bands": before["bands"]})
                else:
                    self._headphones.apply("eq_preset", before["preset"])
        except (OSError, ValueError) as error:
            log.warning("could not restore the equalizer: %s", error)

    def status(self):
        return {"enabled": self.running, "listening": self.listening, "base": self.base,
                "song": self.song, "volume": self.volume, "volume_level": self.volume_level,
                "strength": self.limit, "offsets": self.offsets, "error": self.error}

    def _write(self):
        values = [max(-10, min(10, b + o)) for b, o in zip(self.base, self.offsets)]
        self._headphones.apply("eq_bands", {"clear_bass": values[0], "bands": values[1:]})

    def _run(self):
        try:
            source = self._source_factory()
        except OSError as error:
            self._start_error = str(error)
            self._ready.set()
            return
        self._ready.set()
        try:
            self._listen(source)
        except OSError as error:
            log.warning("auto equalizer stopped: %s", error)
            self.error = str(error)
        finally:
            self.listening = False
            source.close()
            self._stop.set()

    def _listen(self, source):
        samples, average = [], None
        heard = 0
        now = time.monotonic()
        last_sound, next_analysis, next_change = now, now, now + self._interval
        next_volume = now
        while not self._stop.wait(0.05):
            new = source.read()
            now = time.monotonic()
            if new:
                samples = (samples + new)[-BLOCK:]
            if now >= next_volume:
                next_volume = now + min(1.0, self._interval)
                self._follow_volume(source)
            if self.song and now >= next_analysis and new and len(samples) == BLOCK:
                next_analysis = now + 0.25
                if sum(s * s for s in samples) / BLOCK > 1e-6:   # skip near silence
                    last_sound = now
                    powers = band_powers(samples, source.rate)
                    # running average over roughly the last 8 seconds
                    average = powers if average is None else [
                        a + (p - a) * 0.03 for a, p in zip(average, powers)]
                    heard += 1
            self.listening = now - last_sound < 2 and heard > 0
            if now >= next_change and self.listening and average:
                next_change = now + self._interval
                with self._lock:
                    if self.song and not self._stop.is_set():
                        before = self.offsets
                        self._song_offsets = step_towards(
                            self._song_offsets, wanted_offsets(average, self.limit))
                        if self.offsets != before:
                            self._write()

    def _follow_volume(self, source):
        level = source.volume()
        self.volume_level = None if level is None else round(level * 100)
        with self._lock:
            if not self.volume or level is None or self._stop.is_set():
                return
            before = self.offsets
            self._loud_offsets = settle(self._loud_offsets, loudness_offsets(level, self.limit))
            if self.offsets != before:
                self._write()
