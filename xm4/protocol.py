# SPDX-License-Identifier: AGPL-3.0-or-later
"""Sony "v1" headphone protocol: framing, commands and reply parsing.

Pure functions only, no I/O. Ported from Gadgetbridge's Sony headphones
support (AGPL-3.0, Copyright (C) 2021-2024 Jose Rebelo and contributors).

Frame:  3E | type seq len(4, big endian) payload checksum | 3C
Bytes 3C, 3D and 3E inside a frame are escaped as 3D, (byte & 0xEF).
"""

HEADER, TRAILER, ESCAPE = 0x3E, 0x3C, 0x3D

ACK, COMMAND_1, COMMAND_2 = 0x01, 0x0C, 0x0E


# --- framing ----------------------------------------------------------------

def encode_frame(msg_type, seq, payload=b""):
    body = bytes([msg_type, seq]) + len(payload).to_bytes(4, "big") + bytes(payload)
    body += bytes([sum(body) & 0xFF])
    out = bytearray([HEADER])
    for b in body:
        if b in (HEADER, TRAILER, ESCAPE):
            out += bytes([ESCAPE, b & 0xEF])
        else:
            out.append(b)
    out.append(TRAILER)
    return bytes(out)


def decode_frame(frame):
    """Return (type, seq, payload). Raise ValueError if the frame is damaged."""
    if len(frame) < 2 or frame[0] != HEADER or frame[-1] != TRAILER:
        raise ValueError("bad frame markers")
    body = bytearray()
    escaped = False
    for b in frame[1:-1]:
        if escaped:
            body.append(b | 0x10)
            escaped = False
        elif b == ESCAPE:
            escaped = True
        else:
            body.append(b)
    if escaped or len(body) < 7:
        raise ValueError("truncated frame")
    if sum(body[:-1]) & 0xFF != body[-1]:
        raise ValueError("bad checksum")
    payload = bytes(body[6:-1])
    if int.from_bytes(body[2:6], "big") != len(payload):
        raise ValueError("bad length")
    return body[0], body[1], payload


class FrameSplitter:
    """Cut a byte stream into whole frames."""

    def __init__(self):
        self._buf = None

    def feed(self, data):
        frames = []
        for b in data:
            if b == HEADER:
                self._buf = bytearray([b])
            elif self._buf is not None:
                self._buf.append(b)
                if b == TRAILER:
                    frames.append(bytes(self._buf))
                    self._buf = None
        return frames


# --- value tables -----------------------------------------------------------

CODECS = {0x00: "unknown", 0x01: "SBC", 0x02: "AAC", 0x10: "LDAC", 0x20: "aptX", 0x21: "aptX HD"}
NC_MODES = {"ambient": 0, "wind": 1, "noise_cancelling": 2}
EQ_PRESETS = {
    "off": 0x00, "bright": 0x10, "excited": 0x11, "mellow": 0x12, "relaxed": 0x13,
    "vocal": 0x14, "treble_boost": 0x15, "bass_boost": 0x16, "speech": 0x17,
    "manual": 0xA0, "custom_1": 0xA1, "custom_2": 0xA2,
}
POWER_OFF = {"off": (0x11, 0x00), "when_taken_off": (0x10, 0x00)}
SENSITIVITY = {"auto": 0, "high": 1, "low": 2}
TIMEOUT = {"short": 0, "standard": 1, "long": 2, "off": 3}
OPTIMIZER_STATUS = {
    0x00: "idle", 0x01: "checking fit", 0x02: "measuring pressure",
    0x10: "analyzing", 0x11: "finished",
}


def _name(table, code):
    return next((k for k, v in table.items() if v == code), None)


# --- requests ---------------------------------------------------------------
# Every request is a (message type, payload) pair.

def _c1(*payload):
    return COMMAND_1, bytes(payload)


def _c2(*payload):
    return COMMAND_2, bytes(payload)


INIT = _c1(0x00, 0x00)

QUERIES = {
    "firmware": _c1(0x04, 0x02),
    "battery": _c1(0x10, 0x00),
    "codec": _c1(0x18, 0x00),
    "ambient": _c1(0x66, 0x02),
    "equalizer": _c1(0x56, 0x01),
    "dsee": _c1(0xE6, 0x02),
    "touch": _c1(0xD6, 0xD2),
    "pause_on_removal": _c1(0xF6, 0x03),
    "auto_power_off": _c1(0xF6, 0x04),
    "speak_to_chat": _c1(0xF6, 0x05),
    "speak_to_chat_config": _c1(0xFA, 0x05),
    "voice_prompts": _c2(0x46, 0x01, 0x01),
}


def set_ambient(mode, level, voice):
    """mode: off | noise_cancelling | wind | ambient. level: 1..20."""
    if mode != "off" and mode not in NC_MODES:
        raise ValueError(f"unknown mode: {mode}")
    level = _int_in(level, 1, 20)
    if mode in ("noise_cancelling", "wind"):
        level = 0
    return _c1(0x68, 0x02, 0x00 if mode == "off" else 0x11, 0x02,
               NC_MODES.get(mode, 0), 0x01, _bool(voice), level)


def set_eq_preset(preset):
    return _c1(0x58, 0x01, _lookup(EQ_PRESETS, preset), 0x00)


def set_eq_bands(clear_bass, bands):
    """Clear Bass and the 400 / 1k / 2.5k / 6.3k / 16k Hz bands, each -10..10."""
    if len(bands) != 5:
        raise ValueError("equalizer needs exactly 5 bands")
    values = [_int_in(v, -10, 10) + 10 for v in [clear_bass, *bands]]
    return _c1(0x58, 0x01, 0xFF, 0x06, *values)


def set_dsee(on):
    return _c1(0xE8, 0x02, 0x00, _bool(on))


def set_touch(on):
    return _c1(0xD8, 0xD2, 0x01, _bool(on))


def set_pause_on_removal(on):
    return _c1(0xF8, 0x03, 0x00, _bool(on))


def set_auto_power_off(value):
    return _c1(0xF8, 0x04, 0x01, *_lookup(POWER_OFF, value))


def set_speak_to_chat(on):
    return _c1(0xF8, 0x05, 0x01, _bool(on))


def set_speak_to_chat_config(sensitivity, voice, timeout):
    return _c1(0xFC, 0x05, 0x00, _lookup(SENSITIVITY, sensitivity),
               _bool(voice), _lookup(TIMEOUT, timeout))


def set_voice_prompts(on):
    return _c2(0x48, 0x01, 0x01, _bool(on))


def set_optimizer(start):
    return _c1(0x84, 0x01, 0x00, _bool(start))


def power_off():
    return _c1(0x22, 0x00, 0x01)


def _bool(value):
    if value not in (True, False):
        raise ValueError(f"expected true or false, got {value!r}")
    return int(value)


def _int_in(value, low, high):
    if not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"expected a whole number from {low} to {high}, got {value!r}")
    return value


def _lookup(table, key):
    if not isinstance(key, str) or key not in table:
        raise ValueError(f"unknown value: {key!r}")
    return table[key]


# --- replies ----------------------------------------------------------------

def parse(msg_type, p):
    """Turn a reply or notification payload into a partial state dict.

    Unknown or unexpected payloads give an empty dict.
    """
    if not p:
        return {}
    op, n = p[0], len(p)

    if msg_type == COMMAND_2:
        if op in (0x47, 0x49) and n == 4 and p[1] == 0x01:
            return {"voice_prompts": bool(p[3])}
        return {}
    if msg_type != COMMAND_1:
        return {}

    if op == 0x05 and n > 3 and p[1] == 0x02:
        return {"firmware": p[3:3 + p[2]].decode("ascii", "replace")}
    if op in (0x11, 0x13) and n >= 4 and p[1] == 0x00:
        return {"battery": {"level": p[2], "charging": p[3] == 1}}
    if op in (0x19, 0x1B) and n == 3 and p[1] == 0x00:
        return {"codec": CODECS.get(p[2], "unknown")}
    if op in (0x67, 0x69) and n == 8:
        if p[2] == 0:
            mode = "off"
        else:
            mode = _name(NC_MODES, p[4])
        if mode is None or p[7] > 20:
            return {}
        ambient = {"mode": mode, "voice": bool(p[6])}
        if p[7]:  # noise cancelling reports level 0; keep the last real level
            ambient["level"] = p[7]
        return {"ambient": ambient}
    if op in (0x57, 0x59) and n == 10:
        preset = _name(EQ_PRESETS, p[2])
        if preset is None:
            return {}
        return {"equalizer": {"preset": preset, "clear_bass": p[4] - 10,
                              "bands": [b - 10 for b in p[5:10]]}}
    if op in (0xE7, 0xE9) and n == 4:
        return {"dsee": bool(p[3])}
    if op in (0xD7, 0xD9) and n == 4 and p[1] == 0xD2:
        return {"touch": bool(p[3])}
    if op in (0xF7, 0xF9) and n >= 4:
        if p[1] == 0x03 and n == 4:
            return {"pause_on_removal": bool(p[3])}
        if p[1] == 0x04 and n == 5:
            value = _name(POWER_OFF, (p[3], p[4]))
            return {"auto_power_off": value} if value else {}
        # A real XM4 (firmware 2.7.1) answers a query with 00 in the third
        # byte; Gadgetbridge only expects 01. Other values are not the switch.
        if p[1] == 0x05 and n == 4 and p[2] in (0x00, 0x01) and p[3] in (0x00, 0x01):
            return {"speak_to_chat": bool(p[3])}
        return {}
    if op in (0xFB, 0xFD) and n == 6 and p[1] == 0x05:
        sensitivity, timeout = _name(SENSITIVITY, p[3]), _name(TIMEOUT, p[5])
        if sensitivity is None or timeout is None:
            return {}
        return {"speak_to_chat_config": {
            "sensitivity": sensitivity, "voice": bool(p[4]), "timeout": timeout}}
    if op == 0x85 and n == 4:
        return {"optimizer": OPTIMIZER_STATUS.get(p[3], "unknown")}
    return {}
