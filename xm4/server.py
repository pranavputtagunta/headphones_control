# SPDX-License-Identifier: AGPL-3.0-or-later
"""Local web server that backs the UI. Listens on 127.0.0.1 only."""

import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import airpods, audio, bluetooth, demo
from .autoeq import AutoEq
from .device import Headphones

log = logging.getLogger(__name__)
PAGE = Path(__file__).with_name("index.html")
MODEL = Path(__file__).with_name("model.js")
ICON = Path(__file__).with_name("icon.ico")


class Controller:
    """Owns the one headphone session."""

    def __init__(self, use_demo=False):
        self._demo = use_demo
        self._lock = threading.Lock()
        self._session = None
        self._name = None
        self._auto = None

    def connect(self):
        with self._lock:
            if self._session and not self._session.closed:
                return
            if self._demo:
                name, sock = "WH-1000XM4 (demo)", demo.FakeSocket()
            else:
                name, address = bluetooth.find_headphones()
                sock = bluetooth.open_control_channel(address)
            session = Headphones(sock)
            try:
                session.start()
            except BaseException:
                session.close()
                raise
            self._session, self._name = session, name

    def set_auto(self, song, volume, base=None, strength=2):
        """Choose which adaptive rules run. With both off, restore and stop."""
        if type(song) is not bool or type(volume) is not bool:
            raise ValueError("song and volume must be true or false")
        with self._lock:
            if not (song or volume):
                self._stop_auto(restore=True)
            elif self._auto and self._auto.running:
                self._auto.configure(base, strength, song, volume)
            else:
                source = demo.FakeAudio if self._demo else audio.Loopback
                auto = AutoEq(self.session(), source)
                auto.start(base, strength, song, volume)
                self._auto = auto

    def set(self, setting, value):
        if str(setting).startswith("eq_"):
            with self._lock:   # a manual equalizer change wins over auto
                self._stop_auto(restore=False)
        self.session().apply(setting, value)

    def _stop_auto(self, restore):
        if self._auto:
            self._auto.stop(restore)
            self._auto = None

    def disconnect(self):
        with self._lock:
            self._stop_auto(restore=True)
            if self._session:
                self._session.close()
                self._session = None

    def session(self):
        session = self._session
        if not session or session.closed:
            raise OSError("Not connected.")
        return session

    def snapshot(self):
        session, auto = self._session, self._auto
        if not session or session.closed:
            return {"app": "headphones", "connected": False}
        return {"app": "headphones", "connected": True, "name": self._name, "state": session.state(),
                "auto": auto.status() if auto else {"enabled": False}}


def make_server(controller, port):
    monitor = airpods.Monitor()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if not self._local_request():
                return
            if self.path == "/":
                self._reply(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            elif self.path == "/model.js":
                self._reply(200, MODEL.read_bytes(), "text/javascript; charset=utf-8")
            elif self.path == "/favicon.ico":
                self._reply(200, ICON.read_bytes(), "image/x-icon")
            elif self.path == "/api/airpods":
                self._json(200, monitor.snapshot())
            elif self.path == "/api/state":
                self._json(200, controller.snapshot())
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):
            if not self._local_request():
                return
            # A JSON content type forces a CORS preflight, which we never
            # allow, so other web pages cannot send commands.
            if self.headers.get_content_type() != "application/json":
                self._json(415, {"error": "expected JSON"})
                return
            try:
                length = int(self.headers.get("Content-Length", 0))
                if not 0 <= length <= 4096:
                    raise ValueError("request too large")
                body = json.loads(self.rfile.read(length) or b"{}")
                if self.path == "/api/airpods":
                    monitor.set_ear_detection(body["ear_detection"])
                    self._json(200, monitor.snapshot())
                    return
                if self.path == "/api/connect":
                    controller.connect()
                elif self.path == "/api/disconnect":
                    controller.disconnect()
                elif self.path == "/api/refresh":
                    controller.session().refresh()
                elif self.path == "/api/set":
                    controller.set(body["setting"], body["value"])
                elif self.path == "/api/auto":
                    controller.set_auto(body["song"], body["volume"], body.get("base"),
                                        body.get("strength", 2))
                elif self.path == "/api/quit":
                    controller.disconnect()
                    self._json(200, controller.snapshot())
                    # shutdown() blocks until serve_forever ends, so use a thread
                    threading.Thread(target=self.server.shutdown).start()
                    return
                elif self.path == "/api/power-off":
                    controller.session().power_off()
                    controller.disconnect()
                else:
                    self._json(404, {"error": "not found"})
                    return
                self._json(200, controller.snapshot())
            except (ValueError, KeyError, TypeError) as error:
                self._json(400, {"error": str(error)})
            except OSError as error:
                self._json(503, {"error": str(error)})

        def _local_request(self):
            # Reject other host names (DNS rebinding).
            allowed = {f"127.0.0.1:{self.server.server_port}",
                       f"localhost:{self.server.server_port}"}
            if self.headers.get("Host") in allowed:
                return True
            self._json(403, {"error": "forbidden"})
            return False

        def _json(self, status, data):
            self._reply(status, json.dumps(data).encode(), "application/json")

        def _reply(self, status, body, content_type):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            log.debug(fmt, *args)

    class Server(ThreadingHTTPServer):
        # On Windows, address reuse would let a second copy share the port.
        allow_reuse_address = False

    return Server(("127.0.0.1", port), Handler)
