# SPDX-License-Identifier: AGPL-3.0-or-later
"""Pretend headphones, for --demo and the tests. Not a faithful emulator."""

import queue
import random

from . import protocol as p


class FakeAudio:
    """Pretend system sound: plain noise."""

    rate = 48000

    def read(self):
        return [random.uniform(-0.2, 0.2) for _ in range(2400)]

    def volume(self):
        return 0.3

    def close(self):
        pass


class FakeSocket:
    def __init__(self):
        self._out = queue.Queue()
        self._splitter = p.FrameSplitter()
        self.eq = [0xA0, 12, 10, 10, 10, 11, 12]  # preset, clear bass, 5 bands
        self.nc = [0x01, 0x02, 0x02, 0x01, 0x00, 10]
        self.flags = {"dsee": 1, "touch": 1, "pause": 1, "stc": 0, "voice": 1}
        self.power = [0x10, 0x00]
        self.chat = [0, 0, 1]

    def sendall(self, data):
        for frame in self._splitter.feed(data):
            msg_type, seq, payload = p.decode_frame(frame)
            if msg_type == p.ACK:
                continue
            self._out.put(p.encode_frame(p.ACK, 1 - seq))
            reply = self._reply(msg_type, payload)
            if reply:
                self._out.put(p.encode_frame(msg_type, 0, bytes(reply)))

    def recv(self, _size):
        try:
            return self._out.get(timeout=0.1)
        except queue.Empty:
            raise TimeoutError from None

    def close(self):
        pass

    def _reply(self, msg_type, q):
        f = self.flags
        op = q[0]
        if msg_type == p.COMMAND_2:
            if op == 0x48:
                f["voice"] = q[3]
            return [0x47, 0x01, 0x01, f["voice"]] if op == 0x46 else None
        if op == 0x00:
            return [0x01, 0x00, 0x40, 0x10]
        if op == 0x04:
            return [0x05, 0x02, 4, *b"demo"]
        if op == 0x10:
            return [0x11, 0x00, 80, 0]
        if op == 0x18:
            return [0x19, 0x00, 0x10]
        if op == 0x68:
            self.nc = [int(q[2] != 0), q[3], q[4], q[5], q[6], q[7]]
        if op == 0x66:
            return [0x67, 0x02, *self.nc]
        if op == 0x58:
            if q[2] == 0xFF:
                self.eq = [0xA0, *q[4:10]]
            else:
                self.eq[0] = q[2]
        if op == 0x56:
            return [0x57, 0x01, self.eq[0], 0x06, *self.eq[1:]]
        if op == 0xE8:
            f["dsee"] = q[3]
        if op == 0xE6:
            return [0xE7, 0x02, 0x00, f["dsee"]]
        if op == 0xD8:
            f["touch"] = q[3]
        if op == 0xD6:
            return [0xD7, 0xD2, 0x01, f["touch"]]
        if op == 0xF8:
            if q[1] == 0x03:
                f["pause"] = q[3]
            elif q[1] == 0x04:
                self.power = list(q[3:5])
            elif q[1] == 0x05:
                f["stc"] = q[3]
        if op == 0xF6:
            return {0x03: [0xF7, 0x03, 0x00, f["pause"]],
                    0x04: [0xF7, 0x04, 0x01, *self.power],
                    0x05: [0xF7, 0x05, 0x00, f["stc"]]}.get(q[1])
        if op == 0xFC:
            self.chat = list(q[3:6])
        if op == 0xFA:
            return [0xFB, 0x05, 0x00, *self.chat]
        if op == 0x84:
            return [0x85, 0x01, 0x00, 0x11 if q[3] else 0x00]
        return None
