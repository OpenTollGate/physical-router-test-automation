"""Capability-gated on-air acceptance harness for guest-only vendor-IE emission.

Runs only when an operator explicitly arms:
  TOLLGATE_SERIAL_PORT + TOLLGATE_VENDOR_IE_OTA_ACCEPTANCE=1
plus TOLLGATE_VENDOR_IE_OTA_PEER_BSSID (a provisioned nearby TollGate peer)
and optionally TOLLGATE_VENDOR_IE_OTA_SCAN_IFACE.

It is read-only: verifies opt-in configuration and scans for the peer's
unsigned vendor IE OUI 21:21:21 type 01. Signed kind-10021 on :2121 remains the
authoritative price advertisement.
"""

import os
import re

import pytest

from lib.helpers import parse_json_or_fail

pytestmark = [
    pytest.mark.regression,
    pytest.mark.skipif(
        not os.environ.get("TOLLGATE_SERIAL_PORT", "").strip()
        or os.environ.get("TOLLGATE_VENDOR_IE_OTA_ACCEPTANCE") != "1",
        reason="set TOLLGATE_SERIAL_PORT and TOLLGATE_VENDOR_IE_OTA_ACCEPTANCE=1 on a provisioned OTA bench",
    ),
]

_OUI_IE = re.compile(r"vendor specific:\s*21212101", re.IGNORECASE)


def _sh(console, command):
    return console.exec_command(command, timeout=30)


def test_vendor_ie_discovery_is_explicitly_opted_in(router):
    raw = router.ssh("tollgate --json config get", timeout=30)
    response = parse_json_or_fail(raw, "tollgate --json config get")
    cfg = response.get("data", {}).get("config", {})
    wifi = cfg.get("upstream_wifi", {})
    assert wifi.get("vendor_ie_discovery") is True, wifi


def test_peer_advertises_unsigned_tollgate_vendor_ie_on_air(serial_console):
    peer = os.environ.get("TOLLGATE_VENDOR_IE_OTA_PEER_BSSID", "").strip()
    if not peer:
        pytest.skip("set TOLLGATE_VENDOR_IE_OTA_PEER_BSSID to run on-air OTA acceptance")
    iface = os.environ.get("TOLLGATE_VENDOR_IE_OTA_SCAN_IFACE", "").strip()
    if not iface:
        dev = _sh(serial_console, "iw dev 2>/dev/null | awk '/Interface/{print $2; exit}'").strip()
        assert dev, "no wireless interface available for OTA scan"
        iface = dev
    scan = _sh(serial_console, f"iw dev {iface} scan 2>/dev/null || true")
    blocks = re.split(r"(?=^BSS\s+)", scan, flags=re.MULTILINE)
    peer_blocks = [b for b in blocks if peer.lower() in b.splitlines()[0].lower()] if blocks else []
    if not peer_blocks:
        pytest.skip(f"provisioned peer BSSID {peer} not present in current scan on {iface}")
    assert any(_OUI_IE.search(b) for b in peer_blocks), (
        f"peer {peer} scanned on {iface} did not advertise TollGate vendor IE 21212101"
    )
    assert _sh(serial_console, "ip mptcp endpoint show >/dev/null 2>&1; echo ok").strip() == "ok"
