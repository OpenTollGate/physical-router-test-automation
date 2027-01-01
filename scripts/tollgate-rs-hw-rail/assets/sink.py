#!/usr/bin/env python3
"""Upload sink for the rust-v2 T0 origin station: discards what is PUT/POSTed, answers 200 with
the number of bytes it got. Usage: sink.py BIND_ADDR PORT"""
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _drain(self):
        left = int(self.headers.get("Content-Length", 0))
        got = 0
        while got < left:
            chunk = self.rfile.read(min(1 << 20, left - got))
            if not chunk:
                break  # the client gave up (its --max-time): nothing to answer to
            got += len(chunk)
        body = str(got).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_PUT = _drain
    do_POST = _drain

    def log_message(self, *args):
        pass


ThreadingHTTPServer((sys.argv[1], int(sys.argv[2])), Handler).serve_forever()
