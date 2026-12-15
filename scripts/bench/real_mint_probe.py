#!/usr/bin/env python3
"""Probe Yakiv's real default Cashu mints (or a supplied list).

For each mint this performs two read-mostly checks from the test host:
  1. GET  <mint>/v1/keysets            -- reachability / keyset availability
  2. POST <mint>/v1/mint/quote/bolt11  -- does the mint create a 1-sat quote?

The quote is never paid; this is the same NUT-04 request the TollGate backend
makes when a customer presses "Pay". Results are classified as:
  quote_ok         -> HTTP 200 with quote + bolt11 request
  rate_limited     -> HTTP 429 (mint is rate limiting this source IP)
  mint_http_error  -> other HTTP status (e.g. 400/500 => invoice creation fails)
  transport_error  -> DNS/TLS/timeout/connection failure

Usage:
  python3 scripts/bench/real_mint_probe.py --json-out /path/out.json
  python3 scripts/bench/real_mint_probe.py --mints https://mint.coinos.io,https://kashu.me
"""
from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

# The exact six defaults visible in Yakiv's v0.6.0 screenshots / config_manager
# defaults (order preserved from the UI screenshot).
YAKIV_MINTS = [
    "https://mint.coinos.io",
    "https://mint.minibits.cash/Bitcoin",
    "https://mint.macadamia.cash",
    "https://mint.westernbtc.com",
    "https://kashu.me",
    "https://mint.cubabitcoin.org",
]


def _request(url: str, method: str = "GET", body: dict | None = None, timeout: float = 15.0):
    data = None
    headers = {"Accept": "application/json", "User-Agent": "tollgate-real-mint-probe/1"}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    start = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(64 * 1024)
            elapsed = round(time.monotonic() - start, 3)
            try:
                parsed = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                parsed = None
            return resp.status, dict(resp.headers), parsed, raw.decode("utf-8", "replace"), elapsed, None
    except urllib.error.HTTPError as e:
        raw = e.read(64 * 1024) if hasattr(e, "read") else b""
        elapsed = round(time.monotonic() - start, 3)
        try:
            parsed = json.loads(raw.decode("utf-8", "replace"))
        except Exception:
            parsed = None
        return e.code, dict(e.headers or {}), parsed, raw.decode("utf-8", "replace"), elapsed, None
    except Exception as e:  # DNS, TLS, timeout, connection reset
        elapsed = round(time.monotonic() - start, 3)
        return None, {}, None, "", elapsed, f"{type(e).__name__}: {e}"


def _sanitize_body(body) -> dict | None:
    """Keep error/identification fields, never dump a full invoice or token."""
    if not isinstance(body, dict):
        return None
    out = {}
    for k in ("quote", "state", "unit", "amount", "expiry", "code", "detail", "error", "message"):
        if k in body:
            v = body[k]
            if isinstance(v, str) and len(v) > 240:
                v = v[:240] + "..."
            out[k] = v
    if "request" in body and isinstance(body["request"], str):
        out["request_prefix"] = body["request"][:16]
        out["request_len"] = len(body["request"])
    return out


def probe_mint(mint: str, timeout: float = 15.0) -> dict:
    base = mint.rstrip("/")
    result = {
        "mint": mint,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "keysets": {},
        "quote": {},
        "outcome": "unknown",
    }
    ks_status, ks_headers, ks_json, ks_raw, ks_elapsed, ks_err = _request(f"{base}/v1/keysets", timeout=timeout)
    ks_info = {
        "http_status": ks_status,
        "elapsed_s": ks_elapsed,
        "error": ks_err,
        "keyset_count": len(ks_json.get("keysets", [])) if isinstance(ks_json, dict) else 0,
        "keyset_ids": [k.get("id") for k in ks_json.get("keysets", []) if isinstance(k, dict)][:3]
        if isinstance(ks_json, dict)
        else [],
    }
    if isinstance(ks_json, dict):
        units = sorted({k.get("unit") for k in ks_json.get("keysets", []) if isinstance(k, dict) and k.get("unit")})
        ks_info["units"] = units
    elif ks_raw:
        ks_info["body_prefix"] = ks_raw[:160]
    result["keysets"] = ks_info

    if ks_status is None:
        result["outcome"] = "transport_error"
        result["quote"] = {"skipped": "keysets unreachable", "error": ks_err}
        return result

    # 1 sat quote, matching the UI's "1 SAT" / "Pay 1 sat" option.
    q_status, q_headers, q_json, q_raw, q_elapsed, q_err = _request(
        f"{base}/v1/mint/quote/bolt11",
        method="POST",
        body={"amount": 1, "unit": "sat"},
        timeout=timeout,
    )
    q_info = {
        "http_status": q_status,
        "elapsed_s": q_elapsed,
        "error": q_err,
        "retry_after": (q_headers or {}).get("Retry-After") or (q_headers or {}).get("retry-after"),
        "body": _sanitize_body(q_json),
    }
    if q_status is None:
        q_info["body_prefix"] = q_raw[:200]
        result["outcome"] = "transport_error"
    elif q_status == 200 and isinstance(q_json, dict) and q_json.get("quote") and str(q_json.get("request", "")).startswith("ln"):
        result["outcome"] = "quote_ok"
    elif q_status == 429:
        result["outcome"] = "rate_limited"
    else:
        if not q_info["body"] and q_raw:
            q_info["body_prefix"] = q_raw[:200]
        result["outcome"] = "mint_http_error"
    result["quote"] = q_info
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mints", default=",".join(YAKIV_MINTS), help="comma-separated mint URLs")
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--json-out", default="")
    args = ap.parse_args(argv)
    mints = [m.strip() for m in args.mints.split(",") if m.strip()]
    results = []
    for mint in mints:
        r = probe_mint(mint, timeout=args.timeout)
        results.append(r)
        q = r["quote"]
        print(
            f"{r['outcome']:16} {mint}  keysets={r['keysets'].get('http_status')} "
            f"quote={q.get('http_status')} err={q.get('error') or (q.get('body') or {}).get('detail') or ''}"
        )
    summary = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "counts": {k: sum(1 for r in results if r["outcome"] == k) for k in sorted({r["outcome"] for r in results})},
        "results": results,
    }
    if args.json_out:
        with open(args.json_out, "w") as f:
            json.dump(summary, f, indent=2)
            f.write("\n")
    print(json.dumps(summary["counts"], sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
