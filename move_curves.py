# SPDX-License-Identifier: AGPL-3.0-or-later
"""One-time copy of saved curves from the app's old address (port 8765).

The browser keeps them per address. This serves one page on the old port that
hands them to the app on its new port. Close whatever else uses the old port,
start Headphones, then run: python move_curves.py
"""

import argparse
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from xm4.__main__ import already_running, open_window

PAGE = """<!doctype html><meta charset="utf-8"><title>Copying curves</title><script>
const data = { curves: localStorage.getItem("curves"), finish: localStorage.getItem("finish") };
location.replace("http://127.0.0.1:NEW/#import=" + encodeURIComponent(JSON.stringify(data)));
</script>"""


class Server(ThreadingHTTPServer):
    allow_reuse_address = False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--old-port", type=int, default=8765)
    parser.add_argument("--new-port", type=int, default=8767)
    args = parser.parse_args()
    if not already_running(f"http://127.0.0.1:{args.new_port}/"):
        raise SystemExit("Start the Headphones app first.")
    served = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = PAGE.replace("NEW", str(args.new_port)).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            served.set()

        def log_message(self, *_):
            pass

    try:
        server = Server(("127.0.0.1", args.old_port), Handler)
    except OSError:
        raise SystemExit(f"Port {args.old_port} is in use. Close the LED Controller and try again.")
    with server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        open_window(f"http://127.0.0.1:{args.old_port}/")
        ok = served.wait(60)
        threading.Event().wait(2)
        server.shutdown()
    print("Done. Check 'My curves' in the new window." if ok else "The page was never opened.")


if __name__ == "__main__":
    main()
