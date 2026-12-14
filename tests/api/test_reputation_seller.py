"""Seller-side reputation surfaces: TIP-11 token keys, certificate, advert.

The seller is a pilot behind ``TOLLGATE_REPUTATION_SELLER=1``. On firmware
without it (or with the pilot off) the CLI answers
``success:false, "reputation seller is not enabled"``; those tests skip rather
than fail, so the suite still runs on the installed base.

The certificate is the period's kind-30078 event naming the five blinded-token
RSA keys; the advert is the kind-10021 event that must carry ``tips … 11`` and
``tokens <period> <key set id>`` once the keys are ready.
"""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request

import pytest

from lib.constants import BACKEND_PORT

pytestmark = [
    pytest.mark.story("R6"),
    pytest.mark.api,
    pytest.mark.extended,
    pytest.mark.go_only,
]

_HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _cli(router, args: str, timeout: int = 60) -> dict:
    """Run a tollgate CLI command and parse its --json answer."""
    raw = router.ssh(f"tollgate {args} --json 2>/dev/null", timeout=timeout).strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        pytest.skip(f"`tollgate {args}` is not on this firmware: {raw[:120]}")


def _seller_keys(router) -> dict:
    data = _cli(router, "reputation keys")
    if not data.get("success"):
        if "not enabled" in str(data.get("error", "")):
            pytest.skip("reputation seller is not enabled (TOLLGATE_REPUTATION_SELLER=1)")
        pytest.fail(f"reputation keys failed: {data}")
    return data["data"]


def test_reputation_keys_json(router):
    """The period's token keys: five RSA keys, one 64-hex key set id, 0600 DB."""
    keys = _seller_keys(router)
    assert keys.get("keys") == 5, keys
    assert _HEX64.match(keys.get("key_set", "")), keys.get("key_set")
    assert keys.get("period", 0) > 0, keys

    # BusyBox stat has no -c; the ls mode string is the portable check.
    mode = router.ssh(
        "ls -l /etc/tollgate/reputation-seller.db 2>/dev/null | awk '{print $1}'"
    ).strip()
    assert mode == "-rw-------", f"reputation-seller.db mode is {mode!r}, want 0600"


def test_reputation_certificate_json(router):
    """The period certificate is a signed kind-30078 naming the key set."""
    keys = _seller_keys(router)
    data = _cli(router, "reputation certificate")
    assert data.get("success") is True, data

    event = data["data"]["event"]
    assert event["kind"] == 30078
    tags = event["tags"]
    want_d = f"fips-exit-tokens:{keys['period']}:{keys['key_set']}"
    got_d = [tag[1] for tag in tags if tag[0] == "d"]
    assert got_d == [want_d], got_d
    assert len([tag for tag in tags if tag[0] == "key"]) == 5, tags
    assert event.get("sig"), "certificate is not signed"


def test_advert_advertises_seller(router):
    """GET / must advertise TIP 11 and the current key set once keys are ready."""
    keys = _seller_keys(router)
    base = f"http://{router.host}:{BACKEND_PORT}"
    deadline = time.time() + 60
    last: dict = {}
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"{base}/", timeout=10) as resp:
                last = json.loads(resp.read().decode())
        except (urllib.error.URLError, json.JSONDecodeError) as exc:
            last = {"error": str(exc)}
        if last.get("kind") == 10021:
            tags = last.get("tags", [])
            tips = [tag for tag in tags if tag[0] == "tips"]
            tokens = [tag for tag in tags if tag[0] == "tokens"]
            if (
                tips
                and "11" in tips[0][1:]
                and tokens
                and tokens[0][1:] == [str(keys["period"]), keys["key_set"]]
            ):
                return
        time.sleep(2)
    pytest.fail(f"advert did not advertise the seller within 60s: {last}")
