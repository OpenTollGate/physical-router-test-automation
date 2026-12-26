"""Router acceptance lane for the 2026-12-25 follow-ons.

Covers the router-visible contracts introduced by the follow-on PR:
- schema/config defaults (`transport_mode=failover`, stealth naming fields,
  `cvm_read_policy`), with failover still the no-optional-layers baseline;
- offline blend-in SSID suggestions are suggestion-only (never write config);
- an explicit `guest_ssid` selection applies to guest APs only, updates the
  portal gateway name, and brand/private names are refused;
- the hidden guest AP still advertises the TollGate vendor IE (OUI 21:21:21,
  type 0x01) in `iw scan` when a scanning station interface is available.

Feature-detected: older router artifacts skip cleanly. This lane changes the
guest SSID only inside one explicitly-restoring test and never touches the
private AP. Evidence is physical/virtual-router only; a skipped hardware scan
is reported as skipped, never as PASS.
"""
from __future__ import annotations

import json
import os
import subprocess

import pytest

from lib.followon_schema import (
    config_object,
    guest_ap_sections,
    has_tollgate_vendor_ie,
    parse_iw_scan_vendor_ies,
    private_ap_sections,
    schema_fields,
)

pytestmark = [pytest.mark.api, pytest.mark.go_only]

_FOLLOWON_FIELDS = {
    "transport_mode",
    "stealth_ssid_mode",
    "guest_ssid",
    "fips_underlay",
    "fips_scope",
    "mesh_underlay",
    "cvm_read_policy",
    "brag_enabled",
    "brag_geohash",
    "brag_relays",
    "wifistr_relays",
    "udp_carrier_enabled",
    "udp_carrier_mode",
    "udp_carrier_listen",
    "udp_carrier_server",
    "udp_carrier_target",
}


def _schema(router):
    result = router.cli_command("config", args=["schema"], timeout=15)
    if not result.get("success"):
        pytest.skip(f"config schema command unavailable: {result.get('error') or result.get('raw', '')[:120]}")
    return schema_fields(result)


def _schema_or_skip(router):
    fields = _schema(router)
    if "transport_mode" not in fields:
        pytest.skip("follow-on schema fields not present on this artifact")
    missing = _FOLLOWON_FIELDS - set(fields)
    assert not missing, f"follow-on schema incomplete; missing {sorted(missing)}"
    return fields


def _config(router):
    result = router.cli_command("config", args=["get"], timeout=15)
    if not result.get("success"):
        pytest.skip(f"config get unavailable: {result.get('error') or result.get('raw', '')[:120]}")
    return config_object(result)


def _guest_sections(router):
    return guest_ap_sections(router.ssh("uci -q show wireless 2>/dev/null || true"))


def _private_sections(router):
    return private_ap_sections(router.ssh("uci -q show wireless 2>/dev/null || true"))


def _first_scan_station(router):
    raw = router.ssh("iw dev 2>/dev/null || true")
    iface = None
    for line in raw.splitlines():
        line = line.strip()
        if line.startswith("Interface "):
            iface = line.split(None, 1)[1]
        elif line.startswith("type ") and iface and line.split(None, 1)[1] in {"station", "managed", "monitor"}:
            return iface
    return None


def test_followon_schema_fields_present(router):
    fields = _schema_or_skip(router)
    assert fields["transport_mode"]["enum"] == ["failover", "mptcp", "fips", "mptcp_fips"]
    assert fields["stealth_ssid_mode"]["enum"] == ["branded", "blend", "custom"]
    assert fields["cvm_read_policy"]["enum"] == ["public", "owner_only"]
    assert fields["fips_underlay"]["enum"] == ["routed", "mptcp_udp_carrier"]


def test_transport_defaults_are_baseline_failover(router):
    _schema_or_skip(router)
    cfg = _config(router)
    assert cfg.get("transport_mode", "failover") in ("", "failover"), cfg.get("transport_mode")
    assert cfg.get("fips_underlay", "routed") in ("", "routed")
    assert cfg.get("mesh_underlay", "none") in ("", "none")
    assert cfg.get("cvm_read_policy", "public") in ("", "public")
    assert cfg.get("stealth_ssid_mode", "branded") in ("", "branded")


def test_transport_status_reports_safe_fallback(router):
    _schema_or_skip(router)
    result = router.cli_command("network", args=["transport", "status"], timeout=15)
    if not result.get("success"):
        pytest.skip(f"network transport status not available: {result.get('error') or result.get('raw', '')[:120]}")
    data = result.get("data") or {}
    assert data.get("mode") in {"failover", "mptcp", "fips", "mptcp_fips"}
    assert data.get("fallback_mode") == "failover"
    if data.get("feasible") is False:
        assert data.get("mode") == "failover", "infeasible optional mode must report baseline fallback"
        assert data.get("reason")


def test_brag_publish_status_is_opt_in_and_wifistr_refuses_while_disabled(router):
    _schema_or_skip(router)
    result = router.cli_command("publish", args=["status"], timeout=15)
    if not result.get("success"):
        pytest.skip(f"publish command not available: {result.get('error') or result.get('raw', '')[:120]}")
    data = result.get("data") or {}
    assert data.get("enabled") is False, "brag/wifistr publishing must be opt-in (disabled by default)"
    assert data.get("brag_relays", 0) == 0
    assert data.get("wifistr_relays", 0) == 0
    refused = router.cli_command("publish", args=["wifistr", "HomeNet-PRTA"], timeout=15)
    assert not refused.get("success"), f"publish wifistr succeeded while disabled: {refused}"
    # No config mutation from a refused publish.
    cfg = _config(router)
    assert cfg.get("brag_enabled", False) in (False, None)


def test_offline_stealth_suggestions_are_suggestion_only(router):
    _schema_or_skip(router)
    before = _config(router).get("guest_ssid", "")
    result = router.cli_command("network", args=["stealth", "suggest", "3"], timeout=15)
    if not result.get("success"):
        pytest.skip(f"network stealth suggest not available: {result.get('error') or result.get('raw', '')[:120]}")
    data = result.get("data") or {}
    assert data.get("selected") is False
    assert data.get("source") == "offline"
    suggestions = data.get("suggestions") or []
    assert 1 <= len(suggestions) <= 3
    for suggestion in suggestions:
        ssid = suggestion.get("ssid", "")
        assert ssid and not ssid.lower().startswith(("tollgate", "archipelago", "private-"))
        assert suggestion.get("source") == "offline"
    after = _config(router).get("guest_ssid", "")
    assert after == before, "suggestion-only command wrote guest_ssid"


def test_explicit_guest_ssid_applies_only_to_guest_aps_and_restores(router):
    _schema_or_skip(router)
    cfg = _config(router)
    old_guest = cfg.get("guest_ssid", "")
    guests = _guest_sections(router)
    privates = _private_sections(router)
    if not guests or not privates:
        pytest.skip("router has no guest/private AP pair to test")
    private_before = {p["section"]: p.get("ssid", "") for p in privates}

    # A brand name is refused before any UCI write.
    bad = router.cli_command("config", args=["set", "guest_ssid", "TollGate-BAD"], timeout=20)
    assert not bad.get("success"), f"brand guest_ssid was accepted: {bad}"
    assert _config(router).get("guest_ssid", "") == old_guest

    chosen = "WLAN-PRTA"
    try:
        applied = router.cli_command("network", args=["stealth", "apply", chosen], timeout=40)
        if not applied.get("success"):
            pytest.fail(f"explicit guest SSID apply failed: {applied}")
        for guest in _guest_sections(router):
            assert guest.get("ssid") == chosen, f"guest AP {guest['section']} ssid={guest.get('ssid')!r}"
        for private in _private_sections(router):
            assert private.get("ssid", "") == private_before.get(private["section"], ""), (
                f"private AP {private['section']} was modified"
            )
        # gatewayname follows the explicit guest SSID
        gw = router.ssh("uci -q get nodogsplash.@nodogsplash[0].gatewayname 2>/dev/null || true").strip()
        if gw:
            assert gw == f"{chosen} Portal", f"portal gatewayname not updated: {gw!r}"
    finally:
        # Restore the original explicit/empty value through the same config path.
        # cli_command joins args with spaces; an empty value needs shell quoting
        # so cobra still receives the second positional argument.
        restore_value = old_guest if old_guest else '""'
        restore = router.cli_command("config", args=["set", "guest_ssid", restore_value], timeout=40)
        if not restore.get("success"):
            # Leaving a test SSID on a shared router would be worse than a loud failure.
            raise AssertionError(f"failed to restore guest_ssid={old_guest!r}: {restore}")


def _ap_bssids(router):
    """BSSIDs of the router's own AP interfaces from `iw dev`."""
    raw = router.ssh("iw dev 2>/dev/null || true")
    out, cur, typ = set(), None, None
    for line in raw.splitlines():
        parts = line.strip().split()
        if line.strip().startswith("Interface "):
            cur, typ = None, None
        elif line.strip().startswith("addr ") and len(parts) >= 2:
            cur = parts[1].lower()
        elif line.strip().startswith("type ") and len(parts) >= 2:
            typ = parts[1]
            if typ == "AP" and cur:
                out.add(cur)
    return out


def _scan_records(router):
    """Scan via an independent host when configured, else the router itself.

    TOLLGATE_FOLLOWON_SCANNER_CMD can be e.g.
      ssh -o BatchMode=yes x280 'sudo -n iw dev wlp59s0 scan freq 5200'
    An external scanner hears the router's own hidden BSS (same-radio scans do
    not), so this is the real on-air path when one is available.
    """
    external = os.environ.get("TOLLGATE_FOLLOWON_SCANNER_CMD", "").strip()
    if external:
        proc = subprocess.run(external, shell=True, capture_output=True, text=True, timeout=45)
        return parse_iw_scan_vendor_ies(proc.stdout), external
    iface = _first_scan_station(router)
    if not iface:
        return [], ""
    raw = router.ssh(f"iw dev {iface} scan 2>/dev/null || true", timeout=30)
    return parse_iw_scan_vendor_ies(raw), f"router:{iface}"


def test_hidden_guest_ap_still_exposes_vendor_ie(router):
    _schema_or_skip(router)
    guests = _guest_sections(router)
    hidden = [g for g in guests if g.get("hidden") in {"1", "true", "yes"}]
    if not hidden:
        pytest.skip("no hidden guest AP configured; enable stealth_mode first")
    if not any("21212101" in g.get("vendor_elements", "").lower() for g in hidden):
        pytest.skip("no TollGate vendor_elements persisted on guest AP (emitter not deployed)")

    records, scanner = _scan_records(router)
    if not scanner:
        pytest.skip("no station/monitor interface available and TOLLGATE_FOLLOWON_SCANNER_CMD unset")
    if not records:
        pytest.skip(f"iw scan via {scanner} returned no BSS records (radio busy/unavailable)")
    guest_ssids = {g.get("ssid", "") for g in hidden}
    own_aps = _ap_bssids(router)
    heard_own = [r for r in records if r.get("bssid") in own_aps]
    if not heard_own:
        pytest.skip(
            f"scan via {scanner} did not hear the router's own AP BSS "
            "(same-radio router scan or out of range); an independent scanner is required"
        )
    matching = [
        r for r in heard_own
        if has_tollgate_vendor_ie(r) and (r.get("ssid", "") in guest_ssids or r.get("ssid", "") == "")
    ]
    assert matching, (
        "hidden guest AP did not expose the TollGate vendor IE (21:21:21 type 01) in iw scan:\n"
        + json.dumps(records[:5], indent=2)
    )
    assert any(r.get("ssid", "") == "" for r in matching), (
        "vendor IE was found only with a visible SSID; expected the hidden guest BSS to advertise it too"
    )
