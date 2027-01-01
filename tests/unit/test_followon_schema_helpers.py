"""Unit lane for PRTA's follow-on schema/scan parsers (no router required)."""
from __future__ import annotations

from lib.followon_schema import (
    config_object,
    guest_ap_sections,
    has_tollgate_vendor_ie,
    parse_iw_scan_vendor_ies,
    parse_json_output,
    private_ap_sections,
    schema_fields,
)


def test_parse_cli_json_and_schema_fields():
    raw = '{"success":true,"data":{"config":[{"json_key":"transport_mode","enum":["failover","mptcp","fips","mptcp_fips"]},{"json_key":"guest_ssid"}],"identities":[]}}'
    fields = schema_fields(parse_json_output(raw))
    assert set(fields) == {"transport_mode", "guest_ssid"}
    assert fields["transport_mode"]["enum"][0] == "failover"


def test_config_object_wrapper_and_defaults():
    assert config_object({"data": {"config": {"transport_mode": "failover", "stealth_ssid_mode": "branded"}}})["transport_mode"] == "failover"
    assert config_object({"data": {"transport_mode": "mptcp"}})["transport_mode"] == "mptcp"
    assert config_object("bad") == {}


def test_uci_guest_and_private_split_and_hidden_vendor_ie():
    uci = "\n".join([
        "wireless.tollgate_2g_open='wifi-iface'",
        "wireless.tollgate_2g_open.mode='ap'",
        "wireless.tollgate_2g_open.network='tollgate'",
        "wireless.tollgate_2g_open.name='tollgate_2g_open'",
        "wireless.tollgate_2g_open.hidden='1'",
        "wireless.tollgate_2g_open.ifname='phy0-ap1'",
        "wireless.tollgate_2g_open.vendor_elements='dd0a0050f204104a00011040dd06212121010101'",
        "wireless.private_radio0='wifi-iface'",
        "wireless.private_radio0.mode='ap'",
        "wireless.private_radio0.network='private'",
        "wireless.private_radio0.ifname='phy0-ap0'",
    ])
    guests = guest_ap_sections(uci)
    privates = private_ap_sections(uci)
    assert [g["section"] for g in guests] == ["tollgate_2g_open"]
    assert guests[0]["hidden"] == "1"
    assert "21212101" in guests[0]["vendor_elements"]
    assert [p["section"] for p in privates] == ["private_radio0"]


def test_iw_scan_hidden_ssid_with_vendor_ie():
    scan = """BSS 94:83:c4:d1:57:59(on phy0-sta0)
\tfreq: 2412
\tSSID: 
\tVendor specific: 21:21:21:01:01:02:03:02:00:07
BSS 94:83:c4:d1:57:5a(on phy0-sta0)
\tSSID: HomeNet-4C2B
\tVendor specific: 00:50:f2:04:10:4a
"""
    recs = parse_iw_scan_vendor_ies(scan)
    assert len(recs) == 2
    hidden = recs[0]
    assert hidden["ssid"] == ""
    assert has_tollgate_vendor_ie(hidden)
    assert not has_tollgate_vendor_ie(recs[1])
