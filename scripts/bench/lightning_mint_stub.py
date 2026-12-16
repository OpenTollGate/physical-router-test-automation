#!/usr/bin/env python3
"""Controlled Cashu mint stub for TollGate labgrid A/B tests.

Prefixes:
  /healthy     -> /v1/keysets, /v1/keys OK; POST /v1/mint/quote/bolt11 OK
  /fail400     -> keysets/keys OK; quote POST always 400
  /fail429     -> keysets/keys OK; quote POST always 429 with Retry-After
  /recover     -> keysets/keys OK; quote POST 400 while /tmp/mint_recover_mode says fail else OK
  /closing     -> keysets 200, /v1/info reports NUT-04/NUT-05 disabled, quote POST 400 "This mint is closing..."
  /closingquote -> keysets 200, /v1/info healthy, quote POST 400 "This mint is closing..." (late refusal)
  /closingmelt -> keysets 200, /v1/info healthy, quote POST 400 closing; NUT-05 melt quote POST 400 closing (withdrawals disabled refusal)
  /meltok      -> keysets/mint quote OK, NUT-05 melt quote OK (UNPAID), POST /v1/melt/{id} -> PAID, quote state GET -> PAID
  /meltpending -> like /meltok but melt leaves quote PENDING until POST /admin/melt sets state
Every request is logged to stdout for evidence.
"""
import hashlib, json, sys, time, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

PUBKEY = "0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798"

def keyset_id(prefix):
    """Unique per-prefix keyset id so the wallet can register healthy and
    closing* prefixes side by side (NUT-13 keyset collision guard rejects two
    mints advertising the same keyset id)."""
    return "00" + hashlib.sha256(("tollgate-lab-stub:" + prefix).encode()).hexdigest()[:14]
QUOTE_SEQ = {}
MELT_QUOTES = {}
MELT_QUOTE_SEQ = {}
LOCK = threading.Lock()
MODE_OVERRIDE = {}  # prefix -> mode
MODE_FILE = "/tmp/mint_stub_modes.json"

def modes():
    try:
        with open(MODE_FILE) as f:
            d = json.load(f)
            if isinstance(d, dict):
                return d
    except Exception:
        pass
    return {}

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, fmt, *args):
        sys.stdout.write("%s %s\n" % (time.strftime("%Y-%m-%dT%H:%M:%S"), fmt % args))
        sys.stdout.flush()

    def send_json(self, status, obj, headers=None):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def split_path(self):
        path = self.path.split("?", 1)[0]
        parts = path.strip("/").split("/", 1)
        if not parts:
            return "", ""
        if parts[0] in ("healthy", "fail400", "fail429", "recover", "closing", "closingquote", "closingmelt", "meltok", "meltpending"):
            return parts[0], "/" + (parts[1] if len(parts) > 1 else "")
        return "", path

    def mode_for(self, prefix):
        m = modes()
        if prefix in m:
            return m[prefix]
        if prefix == "fail400":
            return "fail400"
        if prefix == "fail429":
            return "fail429"
        if prefix in ("closing", "closingquote", "closingmelt"):
            return "closing"
        if prefix == "meltpending":
            return "meltpending"
        return "healthy"

    def do_GET(self):
        prefix, sub = self.split_path()
        if sub in ("/v1/keysets", "/v1/keys"):
            self.send_json(200, {"keysets": [{
                "id": keyset_id(prefix), "unit": "sat", "active": True,
                "input_fee_ppk": 0, "keys": {"1": PUBKEY},
            }]})
            return
        if sub == "/v1/info":
            if prefix == "closing":
                nuts = {"4": {"methods": [], "disabled": True}, "5": {"methods": [], "disabled": True}}
            else:
                nuts = {
                    "4": {"methods": [{"method": "bolt11", "unit": "sat"}], "disabled": False},
                    "5": {"methods": [{"method": "bolt11", "unit": "sat"}], "disabled": False},
                }
            self.send_json(200, {
                "name": "tollgate-lab-stub-" + prefix,
                "version": "0.1",
                "description": "controlled mint stub",
                "nuts": nuts,
            })
            return
        if sub.startswith("/v1/mint/quote/bolt11/"):
            qid = sub.rsplit("/", 1)[-1]
            self.send_json(200, {
                "quote": qid, "request": "lnbc1stub" + qid,
                "amount": 1, "unit": "sat", "state": "UNPAID",
                "expiry": int(time.time()) + 3600,
            })
            return
        if sub.startswith("/v1/melt/quote/bolt11/"):
            qid = sub.rsplit("/", 1)[-1]
            with LOCK:
                q = MELT_QUOTES.get(qid)
            if not q:
                self.send_json(404, {"detail": "melt quote not found"})
                return
            self.send_json(200, q)
            return
        self.send_json(404, {"detail": "not found"})

    def do_POST(self):
        prefix, sub = self.split_path()
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {}
        if sub == "/v1/mint/quote/bolt11":
            mode = self.mode_for(prefix)
            if mode == "closing":
                self.send_json(400, {"code": 10003, "detail": "This mint is closing. Deposits and Lightning withdrawals are off. To cash out, send your ecash token and a Lightning address to support@coinos.io before 2027-01-08."})
                return
            if mode == "fail400":
                self.send_json(400, {"code": 10001, "detail": "mint lightning backend unavailable"})
                return
            if mode == "fail429":
                self.send_json(429, {"code": 10002, "detail": "rate limited by mint"})
                return
            if mode == "fail503":
                self.send_json(503, {"detail": "mint unavailable"})
                return
            with LOCK:
                n = QUOTE_SEQ.get(prefix, 0) + 1
                QUOTE_SEQ[prefix] = n
            qid = f"stub-{prefix}-{n}"
            amount = body.get("amount", 1)
            self.send_json(200, {
                "quote": qid,
                "request": "lnbc1stub" + qid,
                "amount": amount,
                "unit": "sat",
                "state": "UNPAID",
                "expiry": int(time.time()) + 3600,
                "pubkey": body.get("pubkey", ""),
                "amount_paid": 0,
                "amount_issued": 0,
                "updated_at": int(time.time()),
            })
            return
        if sub == "/v1/melt/quote/bolt11":
            mode = self.mode_for(prefix)
            if mode == "closing":
                self.send_json(400, {"code": 10003, "detail": "This mint is closing. Deposits and Lightning withdrawals are off. To cash out, send your ecash token and a Lightning address to support@coinos.io before 2027-01-08."})
                return
            with LOCK:
                n = MELT_QUOTE_SEQ.get(prefix, 0) + 1
                MELT_QUOTE_SEQ[prefix] = n
                qid = f"melt-{prefix}-{n}"
                amount = body.get("amount", 440)
                q = {
                    "quote": qid,
                    "request": body.get("request", "lnbc1stubinvoice"),
                    "amount": amount,
                    "fee_reserve": body.get("fee_reserve", 1),
                    "unit": body.get("unit", "sat"),
                    "state": "UNPAID",
                    "expiry": int(time.time()) + 3600,
                    "payment_preimage": None,
                    "change": None,
                }
                MELT_QUOTES[qid] = q
            self.send_json(200, q)
            return
        if sub.startswith("/v1/melt/") and not sub.startswith("/v1/melt/quote/"):
            qid = sub.rsplit("/", 1)[-1]
            mode = self.mode_for(prefix) or "meltsuccess"
            new_state = "PENDING" if mode == "meltpending" else "PAID"
            updated = None
            with LOCK:
                q = MELT_QUOTES.get(qid)
                if q:
                    q["state"] = new_state
                    if new_state == "PAID":
                        q["payment_preimage"] = "00" * 32
                    updated = dict(q)
            if updated is None:
                self.send_json(404, {"detail": "melt quote not found"})
                return
            self.send_json(200, updated)
            return
        if sub == "/admin/melt":
            qid = body.get("quote_id", "")
            state = body.get("state", "PAID")
            updated = None
            with LOCK:
                q = MELT_QUOTES.get(qid)
                if q:
                    q["state"] = state
                    if state == "PAID" and not q.get("payment_preimage"):
                        q["payment_preimage"] = "00" * 32
                    updated = dict(q)
            if updated is None:
                self.send_json(404, {"detail": "melt quote not found"})
                return
            self.send_json(200, updated)
            return
        if sub == "/admin/mode":
            m = modes()
            m[prefix] = body.get("mode", "healthy")
            with open(MODE_FILE, "w") as f:
                json.dump(m, f)
            self.send_json(200, {"ok": True, "prefix": prefix, "mode": m[prefix]})
            return
        self.send_json(404, {"detail": "not found"})

if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18085
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
