#!/usr/bin/env python3
"""Fail closed on lab address-plan drift.

The collision class this prevents: a DUT management network or a labgrid
NetworkService on the same /24 as the house/EnterSSID or MT6000/hermes-lan
gateway. The DUT cannot see that network on its WAN, so only the lab plan and
the test host's own address table can catch it.

Usage:
    python3 scripts/check_lab_addresses.py
    python3 scripts/check_lab_addresses.py --json
    python3 scripts/check_lab_addresses.py --root /path/to/checkout

Exit 0 when the plan and configs agree; exit 1 with one line per violation.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import sys
from pathlib import Path
from typing import Any, Iterator

import yaml

ROOT = Path(__file__).resolve().parents[1]
PLAN_REL = Path("configs/labgrid/address-plan.yaml")
SERIAL_FLEET_REL = Path("configs/labgrid/x280-serial-fleet.yaml")
MESHLINK_DOCS = (
    Path("docs/meshlink-tollgate-interop.md"),
    Path("docs/meshlink-tollgate-pr-plan.md"),
    Path("docs/meshlink-tollgate-interop-plan.md"),
)


def load_plan(root: Path = ROOT) -> dict[str, Any]:
    return yaml.safe_load((root / PLAN_REL).read_text()) or {}


def _network(value: str) -> ipaddress._BaseNetwork:
    return ipaddress.ip_network(value, strict=False)


def _ip(value: Any) -> ipaddress._BaseAddress | None:
    try:
        return ipaddress.ip_address(str(value).strip())
    except ValueError:
        return None


def _find_network_service_addresses(node: Any) -> Iterator[str]:
    """Yield NetworkService.address from a labgrid target/resource tree."""
    if isinstance(node, dict):
        service = node.get("NetworkService")
        if isinstance(service, dict) and "address" in service:
            yield str(service["address"])
        for value in node.values():
            yield from _find_network_service_addresses(value)
    elif isinstance(node, list):
        for value in node:
            yield from _find_network_service_addresses(value)


def labgrid_files(root: Path) -> list[Path]:
    paths = sorted((root / "configs/labgrid").glob("*.yaml"))
    extra = root / "config/labgrid-env.yaml"
    if extra.is_file():
        paths.append(extra)
    return paths


def _target_addresses(path: Path) -> list[tuple[str, str]]:
    data = yaml.safe_load(path.read_text()) or {}
    targets = data.get("targets")
    if not isinstance(targets, dict):
        return []
    found: list[tuple[str, str]] = []
    for name, target in targets.items():
        for address in _find_network_service_addresses(target):
            found.append((str(name), address))
    return found


def check(root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    plan = load_plan(root)
    reserved = [(item["cidr"], item.get("owner", "")) for item in plan.get("reserved", [])]
    gateways = {
        ipaddress.ip_address(item["ip"]): item.get("owner", "")
        for item in plan.get("reserved_gateways", [])
    }
    management = {
        item["place"]: item for item in plan.get("bench_management", [])
    }
    devices = {item["place"]: item for item in plan.get("bench_devices", [])}

    # 1. Management subnets must not overlap a reserved network, and their
    #    address must be inside their own management network.
    for place, bench in management.items():
        net = _network(bench["cidr"])
        for cidr, owner in reserved:
            reserved_net = _network(cidr)
            if net.overlaps(reserved_net):
                errors.append(
                    f"{PLAN_REL}: {place} management {net} overlaps reserved "
                    f"{reserved_net} ({owner})"
                )
        address = _ip(bench["address"])
        if address is None or address not in net:
            errors.append(
                f"{PLAN_REL}: {place} management address {bench['address']!r} "
                f"is not inside {net}"
            )

    # 2. Every declared device is internally consistent and never a gateway.
    for place, device in devices.items():
        address = _ip(device.get("address"))
        if address is None:
            errors.append(f"{PLAN_REL}: {place} has an invalid address {device.get('address')!r}")
            continue
        if address in gateways:
            errors.append(
                f"{PLAN_REL}: {place} uses reserved gateway {address} "
                f"({gateways[address]})"
            )
        kind = device.get("kind", "")
        if kind == "management":
            plan_name = device.get("plan", place)
            if plan_name not in management:
                errors.append(
                    f"{PLAN_REL}: {place} is management but {plan_name!r} is not in bench_management"
                )
            elif address != _ip(management[plan_name]["address"]):
                errors.append(
                    f"{PLAN_REL}: {place} management address {address} does not match "
                    f"{plan_name} ({management[plan_name]['address']})"
                )
        elif kind in {"wan", "lan"}:
            in_reserved = [owner for cidr, owner in reserved if address in _network(cidr)]
            if in_reserved and kind != "wan":
                errors.append(
                    f"{PLAN_REL}: {place} {kind} address {address} is inside reserved "
                    f"{in_reserved[0]} and is not a WAN client"
                )
        else:
            errors.append(f"{PLAN_REL}: {place} has unknown kind {kind!r}")

    # 3. Labgrid NetworkService addresses must never be a reserved gateway, and
    #    the serial-fleet targets must be declared in bench_devices.
    for path in labgrid_files(root):
        rel = path.relative_to(root)
        for target, raw in _target_addresses(path):
            address = _ip(raw)
            if address is None:
                continue  # templated (${...}) entries are not concrete addresses
            if address in gateways:
                errors.append(
                    f"{rel}: target {target} uses reserved gateway {address} "
                    f"({gateways[address]})"
                )
            if path.relative_to(root) == SERIAL_FLEET_REL and target not in devices:
                errors.append(
                    f"{rel}: target {target} has no bench_devices entry in {PLAN_REL}"
                )
            if target in devices and address != _ip(devices[target]["address"]):
                errors.append(
                    f"{rel}: target {target} address {address} disagrees with "
                    f"bench_devices ({devices[target]['address']})"
                )

    # 4. The MeshLink docs must use the planned management address and must not
    #    teach the old house/MT6000 gateway again.
    for rel in MESHLINK_DOCS:
        path = root / rel
        if not path.is_file():
            continue
        text = path.read_text()
        for forbidden in ("192.168.2.1", "192.168.50.1"):
            if forbidden in text:
                errors.append(
                    f"{rel}: still references reserved gateway {forbidden}; "
                    f"use 192.168.98.1 (see {PLAN_REL})"
                )
        if "192.168.98.1" not in text:
            errors.append(f"{rel}: does not mention the planned management address 192.168.98.1")

    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--json", action="store_true", help="emit JSON")
    args = parser.parse_args(argv)
    errors = check(args.root.resolve())
    if args.json:
        print(json.dumps({"ok": not errors, "errors": errors}, indent=2))
    elif errors:
        for error in errors:
            print(f"FAIL: {error}", file=sys.stderr)
    else:
        print(
            f"lab address check: ok ({len(labgrid_files(args.root))} labgrid files, "
            f"{len(load_plan(args.root).get('bench_devices', []))} devices)"
        )
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
