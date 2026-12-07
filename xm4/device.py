# SPDX-License-Identifier: AGPL-3.0-or-later
"""A session with the headphones: send commands, track their state."""

import copy
import logging
import threading

from . import protocol as p

log = logging.getLogger(__name__)

# setting name -> (build the command from a value, query that reads it back)
SETTINGS = {
    "ambient": (lambda v: p.set_ambient(v["mode"], v["level"], v["voice"]), "ambient"),
    "eq_preset": (p.set_eq_preset, "equalizer"),
    "eq_bands": (lambda v: p.set_eq_bands(v["clear_bass"], v["bands"]), "equalizer"),
    "dsee": (p.set_dsee, "dsee"),
    "touch": (p.set_touch, "touch"),
    "pause_on_removal": (p.set_pause_on_removal, "pause_on_removal"),
    "auto_power_off": (p.set_auto_power_off, "auto_power_off"),
    "speak_to_chat": (p.set_speak_to_chat, "speak_to_chat"),
    "speak_to_chat_config": (
        lambda v: p.set_speak_to_chat_config(v["sensitivity"], v["voice"], v["timeout"]),
        "speak_to_chat_config"),
    "voice_prompts": (p.set_voice_prompts, "voice_prompts"),
    "optimizer": (p.set_optimizer, None),
}


class Headphones:
    """Talks over any socket-like object with recv, sendall and close."""

    def __init__(self, sock, ack_timeout=1.5):
        self._sock = sock
        self._ack_timeout = ack_timeout
        self._seq = 0
        self._state = {}
        self._state_lock = threading.Lock()
        self._write_lock = threading.Lock()     # reader ACKs vs. our commands
        self._request_lock = threading.Lock()   # one command in flight
        self._acked = threading.Event()
        self._initialised = threading.Event()
        self._init_reply = b""
        self.closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    # -- public --------------------------------------------------------------

    def start(self):
        """Handshake, then read every setting once."""
        for _ in range(3):  # the headphones sometimes ignore the first init
            self._send(p.INIT, required=False)
            if self._initialised.wait(self._ack_timeout):
                break
        else:
            raise OSError("The headphones did not answer the handshake.")
        if len(self._init_reply) != 4:
            raise OSError("This device speaks a newer protocol that this app does not support.")
        self.refresh()

    def refresh(self, *names):
        for name in names or p.QUERIES:
            self._send(p.QUERIES[name], required=False)

    def apply(self, setting, value):
        """Change one setting. Raises ValueError for a bad setting or value."""
        if setting not in SETTINGS:
            raise ValueError(f"unknown setting: {setting}")
        build, query = SETTINGS[setting]
        try:
            request = build(value)
        except (KeyError, TypeError) as error:
            raise ValueError(f"bad value for {setting}") from error
        self._send(request)
        if query:
            self.refresh(query)  # show what the headphones really did

    def power_off(self):
        self._send(p.power_off(), required=False)

    def state(self):
        with self._state_lock:
            return copy.deepcopy(self._state)

    def close(self):
        self.closed = True
        try:
            self._sock.close()
        except OSError:
            pass
        self._acked.set()

    # -- internals -----------------------------------------------------------

    def _write(self, frame):
        with self._write_lock:
            self._sock.sendall(frame)

    def _send(self, request, required=True):
        msg_type, payload = request
        with self._request_lock:
            if self.closed:
                raise OSError("Disconnected from the headphones.")
            self._acked.clear()
            log.debug("send %02x %s", msg_type, payload.hex(" "))
            try:
                self._write(p.encode_frame(msg_type, self._seq, payload))
            except OSError:
                self.close()
                raise
            acked = self._acked.wait(self._ack_timeout)
            if self.closed:
                raise OSError("Disconnected from the headphones.")
            if not acked and required:
                raise OSError("The headphones did not confirm the change.")

    def _read_loop(self):
        splitter = p.FrameSplitter()
        try:
            while not self.closed:
                try:
                    data = self._sock.recv(1024)
                except TimeoutError:
                    continue
                if not data:
                    break
                for frame in splitter.feed(data):
                    self._handle(frame)
        except OSError as error:
            if not self.closed:
                log.warning("connection lost: %s", error)
        finally:
            self.close()

    def _handle(self, frame):
        try:
            msg_type, seq, payload = p.decode_frame(frame)
        except ValueError as error:
            log.warning("ignored frame (%s): %s", error, frame.hex(" "))
            return
        log.debug("recv %02x %s", msg_type, payload.hex(" "))
        if msg_type == p.ACK:
            self._seq = seq
            self._acked.set()
            return
        if msg_type not in (p.COMMAND_1, p.COMMAND_2):
            return
        self._write(p.encode_frame(p.ACK, (1 - seq) & 0xFF))
        if msg_type == p.COMMAND_1 and payload[:1] == b"\x01":
            self._init_reply = payload
            self._initialised.set()
            return
        update = p.parse(msg_type, payload)
        with self._state_lock:
            for key, value in update.items():
                if isinstance(value, dict):
                    self._state[key] = {**self._state.get(key, {}), **value}
                else:
                    self._state[key] = value
