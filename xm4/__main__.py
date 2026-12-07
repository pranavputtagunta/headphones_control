# SPDX-License-Identifier: AGPL-3.0-or-later
"""Run with: python -m xm4"""

import argparse
import ctypes
import json
import logging
import os
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from pathlib import Path

from .server import Controller, make_server


DEFAULT_PORT = 8767     # 8765 belongs to another app on this PC


def open_window(url):
    """Open the UI as a standalone Edge window, else in the default browser."""
    candidates = [shutil.which("msedge")] + [
        str(Path(os.environ[var]) / "Microsoft/Edge/Application/msedge.exe")
        for var in ("ProgramFiles(x86)", "ProgramFiles") if var in os.environ]
    for exe in candidates:
        if exe and Path(exe).is_file():
            subprocess.Popen([exe, f"--app={url}", "--window-size=1060,820"])
            return
    webbrowser.open(url)


def already_running(url):
    try:
        with urllib.request.urlopen(url + "api/state", timeout=3) as response:
            return json.load(response).get("app") == "headphones"
    except (OSError, ValueError, AttributeError):
        return False


def fail(message):
    if sys.stderr is None and sys.platform == "win32":  # started from the shortcut
        ctypes.windll.user32.MessageBoxW(None, message, "Headphones", 0x10)
    raise SystemExit(message)


def setup_logging(verbose):
    options = {"level": logging.DEBUG if verbose else logging.INFO,
               "format": "%(asctime)s %(levelname)s %(message)s"}
    if sys.stderr is None:  # no console, so log to a file
        folder = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "xm4"
        folder.mkdir(parents=True, exist_ok=True)
        options.update(filename=folder / "app.log", filemode="w")
    logging.basicConfig(**options)


def main():
    parser = argparse.ArgumentParser(prog="xm4", description="Control a Sony WH-1000XM4.")
    parser.add_argument("--demo", action="store_true", help="use pretend headphones")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-window", action="store_true",
                        help="do not open the UI")
    parser.add_argument("--verbose", action="store_true", help="log every message")
    args = parser.parse_args()
    setup_logging(args.verbose)

    controller = Controller(use_demo=args.demo)
    try:
        server = make_server(controller, args.port)
    except OSError as error:
        url = f"http://127.0.0.1:{args.port}/"
        if not args.no_window and already_running(url):
            open_window(url)  # show another window on the running app
            return
        fail(f"Cannot use port {args.port} ({error}).")
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Headphones running at {url}  (use Quit app or Ctrl+C to stop)")
    if not args.no_window:
        open_window(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.disconnect()
        server.server_close()


if __name__ == "__main__":
    main()
