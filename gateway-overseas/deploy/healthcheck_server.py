#!/usr/bin/env python3
"""Serve the temporary shop tunnel health probe using only the standard library."""

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import signal
import socket


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.partition("?")[0] in ("/", "/healthz"):
            code = 200
            result = {"status": "ok", "ts": datetime.now(timezone.utc).isoformat()}
        else:
            code = 404
            result = {"status": "not_found"}
        body = (json.dumps(result) + "\n").encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class IPv6HTTPServer(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def stop_server(_signum, _frame):
    raise KeyboardInterrupt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    signal.signal(signal.SIGTERM, stop_server)
    server_type = IPv6HTTPServer if ":" in args.host else ThreadingHTTPServer
    try:
        with server_type((args.host, args.port), HealthHandler) as server:
            server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
