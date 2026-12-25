"""Pure helpers for the 2026-12-25 TollGate follow-on acceptance lane.

These parse device outputs (schema/config JSON, `uci show wireless`, `iw scan`)
so the router tests can assert real device state rather than reimplementing
product policy. No product semantics live here: thresholds/enums are read from
the Go schema/CLI responses.
"""
from __future__ import annotations

import json
import re
from typing import Any


def parse_json_output(raw: str) -> Any:
    """Parse a CLI/ubus JSON payload, tolerating a leading command echo line."""
    text = (raw or "").strip()
    if not text:
        raise ValueError("empty JSON output")
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start = min((i for i in (text.find("{"), text.find("[")) if i >= 0), default=-1)
        if start < 0:
            raise
        return json.loads(text[start:])


def schema_fields(schema_payload: Any) -> dict[str, dict]:
    """Return top-level fields keyed by json_key from config schema payload."""
    data = schema_payload
    if isinstance(data, dict):
        data = data.get("data", data)
        if isinstance(data, dict):
            data = data.get("config", data)
    if isinstance(data, dict) and "data" in data:
        data = data["data"]
    out: dict[str, dict] = {}
    if isinstance(data, list):
        for field in data:
            if isinstance(field, dict) and field.get("json_key"):
                out[field["json_key"]] = field
    elif isinstance(data, dict):
        for field in data.get("config", []) if isinstance(data.get("config"), list) else []:
            if isinstance(field, dict) and field.get("json_key"):
                out[field["json_key"]] = field
    return out


def config_object(payload: Any) -> dict:
    """Extract the redacted config object from `tollgate --json config get`."""
    if not isinstance(payload, dict):
        return {}
    data = payload.get("data", payload)
    if isinstance(data, dict):
        inner = data.get("config")
        if isinstance(inner, dict):
            return inner
        if "transport_mode" in data or "stealth_ssid_mode" in data:
            return data
    return {}


def parse_uci_show(raw: str) -> dict[str, dict[str, str]]:
    """Parse `uci show wireless` into section -> options."""
    sections: dict[str, dict[str, str]] = {}
    for line in (raw or "").splitlines():
        line = line.strip()
        if "=" not in line or not line.startswith("wireless."):
            continue
        key, val = line.split("=", 1)
        val = val.strip().strip("'\"")
        rest = key[len("wireless."):]
        if "." not in rest:
            if val == "wifi-iface":
                sections.setdefault(rest, {})
            continue
        section, option = rest.split(".", 1)
        sections.setdefault(section, {})[option] = val
    return sections


def guest_ap_sections(raw_uci_show: str) -> list[dict[str, str]]:
    """Guest AP sections only (same ownership split as the router applier)."""
    out = []
    for name, opts in parse_uci_show(raw_uci_show).items():
        if opts.get("mode") != "ap":
            continue
        network = opts.get("network", "")
        label = opts.get("name", "")
        if name.startswith("private_radio") or network == "private":
            continue
        if (
            name in {"tollgate", "tollgate_2g_open", "tollgate_5g_open"}
            or label in {"tollgate", "tollgate_2g_open", "tollgate_5g_open"}
            or network == "tollgate"
            or network.startswith("tollgate_")
        ):
            out.append({"section": name, **opts})
    return out


def private_ap_sections(raw_uci_show: str) -> list[dict[str, str]]:
    return [
        {"section": name, **opts}
        for name, opts in parse_uci_show(raw_uci_show).items()
        if opts.get("mode") == "ap" and (name.startswith("private_radio") or opts.get("network") == "private")
    ]


_BSS_RE = re.compile(r"^BSS ([0-9a-fA-F:]{17})")
_SSID_RE = re.compile(r"^\s*SSID:\s?(.*)$")
_VENDOR_RE = re.compile(r"^\s*Vendor specific:\s*([0-9a-fA-F:]+)")


def parse_iw_scan_vendor_ies(raw: str) -> list[dict[str, Any]]:
    """Extract BSS/SSID/vendor-IE records from `iw dev <if> scan` output."""
    records: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for line in (raw or "").splitlines():
        m = _BSS_RE.match(line.strip())
        if m:
            if current is not None:
                records.append(current)
            current = {"bssid": m.group(1).lower(), "ssid": "", "vendor_ies": []}
            continue
        if current is None:
            continue
        sm = _SSID_RE.match(line)
        if sm:
            current["ssid"] = sm.group(1).strip()
            continue
        vm = _VENDOR_RE.match(line)
        if vm:
            hex_ie = vm.group(1).replace(":", "").lower()
            current["vendor_ies"].append(hex_ie)
    if current is not None:
        records.append(current)
    return records


def has_tollgate_vendor_ie(record: dict[str, Any]) -> bool:
    """OUI 21:21:21 + type 0x01 is the TollGate discovery hint (see ADR)."""
    for ie in record.get("vendor_ies", []):
        # Element starts with dd <len> 21 21 21 01
        if "21212101" in ie:
            return True
    return False
