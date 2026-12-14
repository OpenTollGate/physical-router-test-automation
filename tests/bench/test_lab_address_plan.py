"""Fail closed on lab address-plan drift.

The collision class this prevents: a DUT management network on the same /24 as
the house LAN (the product's LAN+1 default), which leaves the test host
dual-homed with two gateways at e.g. 192.168.2.1. The DUT cannot see that
network on its WAN, so only the lab plan + the test host's own address table
can catch it.

Runs on the bench host with the gitignored inventory; skips elsewhere.
"""

from __future__ import annotations

import ipaddress
import subprocess
from pathlib import Path

import pytest
import yaml

from lib.lab_inventory import inventory_exists, load_inventory

ROOT = Path(__file__).resolve().parents[2]
PLAN = ROOT / "configs" / "labgrid" / "address-plan.yaml"


def load_plan() -> dict:
    return yaml.safe_load(PLAN.read_text())


def test_bench_management_does_not_overlap_reserved_ranges():
    plan = load_plan()
    reserved = [
        (item["cidr"], item.get("owner", ""))
        for item in plan.get("reserved", [])
    ]
    for bench in plan.get("bench_management", []):
        net = ipaddress.ip_network(bench["cidr"])
        for cidr, owner in reserved:
            reserved_net = ipaddress.ip_network(cidr)
            assert not net.overlaps(reserved_net), (
                f"{bench['place']} management {net} overlaps reserved {reserved_net} ({owner})"
            )
        assert ipaddress.ip_address(bench["address"]) in net


def test_inventory_management_address_matches_the_plan():
    if not inventory_exists():
        pytest.skip("no lab inventory on this host")
    inventory = load_inventory()
    plan = load_plan()
    by_place = {b["place"]: b for b in plan.get("bench_management", [])}
    for name, router in inventory.routers.items():
        if not router.place or not router.address:
            continue
        bench = by_place.get(router.place)
        assert bench, (
            f"inventory router {name!r} (place {router.place!r}) has no "
            f"address-plan entry"
        )
        assert ipaddress.ip_address(router.address) in ipaddress.ip_network(bench["cidr"]), (
            f"{router.place} is {router.address}, outside its planned "
            f"{bench['cidr']} — a reinstall may have taken the product default"
        )


def test_management_subnet_is_on_the_dut_nic_only():
    if not inventory_exists():
        pytest.skip("no lab inventory on this host")
    plan = load_plan()
    result = subprocess.run(
        ["ip", "-o", "-4", "addr", "show"], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stderr

    host_addresses: list[tuple[str, ipaddress.IPv4Address]] = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if "inet" not in parts:
            continue
        iface = parts[1].rstrip(":")
        address = parts[parts.index("inet") + 1].split("/")[0]
        host_addresses.append((iface, ipaddress.ip_address(address)))

    for bench in plan.get("bench_management", []):
        net = ipaddress.ip_network(bench["cidr"])
        hits = sorted({iface for iface, address in host_addresses if address in net})
        if not hits:
            continue
        assert hits == [bench["host_nic"]], (
            f"{net} (management for {bench['place']}) is on {hits}; only "
            f"{bench['host_nic']} may carry it — a second interface is a "
            f"duplicate subnet/gateway and makes routing ambiguous"
        )
