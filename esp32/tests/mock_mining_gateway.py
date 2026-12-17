"""A conformant (and deliberately broken) /mining/job + /mining/share stub.

Why this exists: the scenario suite skips when there is no gateway, and a suite
that only ever skips proves nothing. This stub implements the wire contract so
the suite can be *shown* to pass against a correct implementation and to *fail*
against the specific defects each scenario claims to catch. It is a test
double, never evidence that a real gateway works.

    python esp32/tests/mock_mining_gateway.py --port 2121 --mode conformant

Modes:
  conformant    full contract, including per-(job,nonce) replay refusal
  replay-blind  identical shares are credited twice (S5 must fail)
  stale-blind   shares for a job the gateway no longer holds are accepted (S2 must fail)
  no-observable no /mining/stats and no live session, so S5 must SKIP, not pass
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

JOB = {
    "job_id": 0x5EED_0001,
    "prevhash": "ab" * 32,
    "merkle_root": "cd" * 32,
    "version": 0x20000000,
    "nbits": 0x1D00FFFF,
    "ntime": 0x6700_1234,
    "hashprice": 21.5,
}

MAX_BODY = 512


class GatewayState:
    def __init__(self, mode: str, rotate_every: int = 0):
        self.mode = mode
        self.rotate_every = rotate_every
        self.lock = threading.Lock()
        self.accepted = 0
        self.seen: set[tuple[int, int]] = set()
        self.reads = 0
        self.job = dict(JOB)

    def next_job(self) -> dict:
        with self.lock:
            self.reads += 1
            if self.rotate_every and self.reads % self.rotate_every == 0:
                self.job["job_id"] = (self.job["job_id"] + 1) % (2**32)
                self.job["ntime"] = (self.job["ntime"] + 1) % (2**32)
            return dict(self.job)

    def rotate(self) -> dict:
        with self.lock:
            self.job["job_id"] = (self.job["job_id"] + 1) % (2**32)
            self.job["ntime"] = (self.job["ntime"] + 1) % (2**32)
            return dict(self.job)

    def submit(self, body: dict) -> tuple[int, dict]:
        with self.lock:
            key = (body["job_id"], body["nonce"])
            if self.mode != "stale-blind" and body["job_id"] != self.job["job_id"]:
                return 400, {"error": "stale job"}
            if self.mode == "replay-blind":
                self.accepted += 1
                return 200, {"accepted": True, "hashrate_ghs": 1.0}
            if key in self.seen:
                return 200, {"accepted": False, "hashrate_ghs": 1.0}
            self.seen.add(key)
            self.accepted += 1
            return 200, {"accepted": True, "hashrate_ghs": 1.0}


class Handler(BaseHTTPRequestHandler):
    state: GatewayState

    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        pass

    def _send(self, status: int, body: bytes, ctype="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj):
        self._send(status, json.dumps(obj).encode())

    def do_GET(self):
        s = self.state
        if self.path == "/mining/job":
            job = s.next_job()
            self._json(200, job)
        elif self.path == "/mock/rotate":
            # Lets the S2 rotation test make a block actually arrive, instead of
            # polling and hoping the pool produces one.
            self._json(200, s.rotate())
        elif self.path == "/mining/stats":
            if s.mode == "no-observable":
                self._json(404, {"error": "not found"})
                return
            with s.lock:
                accepted = s.accepted
            self._json(200, {"proxy": {"total_accepted": accepted, "hashrate_ghs": 1.0},
                             "upstream": {"connected": True}})
        elif self.path == "/usage":
            self._send(200, b"-1/-1", "text/plain")
        elif self.path == "/":
            self._json(200, {"kind": 10021})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        s = self.state
        if self.path != "/mining/share":
            self._json(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._json(400, {"error": "invalid body"})
            return
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            self._json(400, {"error": "invalid json"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "missing fields"})
            return
        if any(f not in body for f in ("job_id", "nonce", "ntime", "version")):
            self._json(400, {"error": "missing fields"})
            return
        status, resp = s.submit(body)
        self._json(status, resp)


def serve(port: int, mode: str, rotate_every: int = 0) -> ThreadingHTTPServer:
    state = GatewayState(mode, rotate_every)
    handler = type("BoundHandler", (Handler,), {"state": state})
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    server.gateway_state = state  # type: ignore[attr-defined]
    return server


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=2121)
    parser.add_argument("--mode", default="conformant",
                        choices=["conformant", "replay-blind", "stale-blind", "no-observable"])
    parser.add_argument("--rotate-every", type=int, default=0,
                        help="rotate the job every N GETs (0 = never)")
    args = parser.parse_args(argv)
    server = serve(args.port, args.mode, args.rotate_every)
    print(f"mock mining gateway on http://127.0.0.1:{args.port} mode={args.mode}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
