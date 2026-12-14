"""Experiments for the lab address checker.

Each test builds a tiny checkout with the plan/labgrid/docs it needs, then
asserts the checker fails closed. The final test runs the checker against this
real checkout so the merged configs are guarded.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
CHECKER = ROOT / "scripts/check_lab_addresses.py"


def _load_checker():
    spec = importlib.util.spec_from_file_location("check_lab_addresses", CHECKER)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _write_root(tmp_path: Path, *, labgrid: str, docs: str, plan: dict | None = None) -> Path:
    root = tmp_path / "repo"
    (root / "configs/labgrid").mkdir(parents=True, exist_ok=True)
    (root / "docs").mkdir(exist_ok=True)
    if plan is None:
        plan = {
            "reserved": [
                {"cidr": "192.168.2.0/24", "owner": "house LAN"},
                {"cidr": "192.168.50.0/24", "owner": "MT6000 private"},
            ],
            "reserved_gateways": [
                {"ip": "192.168.2.1", "owner": "house LAN"},
                {"ip": "192.168.50.1", "owner": "MT6000"},
            ],
            "bench_management": [
                {
                    "place": "gl-mt3000",
                    "cidr": "192.168.98.0/24",
                    "address": "192.168.98.1",
                    "host_nic": "eth0",
                    "host_address": "192.168.98.201",
                }
            ],
            "bench_devices": [
                {
                    "place": "bench-mt3000",
                    "address": "192.168.98.1",
                    "kind": "management",
                    "plan": "gl-mt3000",
                },
                {
                    "place": "bench-comfast",
                    "address": "192.168.50.219",
                    "kind": "wan",
                    "network": "hermes-lan",
                },
            ],
        }
    (root / "configs/labgrid/address-plan.yaml").write_text(yaml.safe_dump(plan, sort_keys=False))
    (root / "configs/labgrid/x280-serial-fleet.yaml").write_text(labgrid)
    for name in (
        "meshlink-tollgate-interop.md",
        "meshlink-tollgate-pr-plan.md",
        "meshlink-tollgate-interop-plan.md",
    ):
        (root / "docs" / name).write_text(docs)
    return root


def _labgrid(mt3000: str = "192.168.98.1", comfast: str = "192.168.50.219", extra: str = "") -> str:
    return f"""targets:
  bench-mt3000:
    resources:
      NetworkService:
        address: "{mt3000}"
        username: "root"
  bench-comfast:
    resources:
      NetworkService:
        address: "{comfast}"
        username: "root"
{extra}"""


def test_real_checkout_is_clean():
    module = _load_checker()
    errors = module.check(ROOT)
    assert errors == [], "\n".join(errors)


def test_planned_management_address_passes(tmp_path):
    module = _load_checker()
    root = _write_root(tmp_path, labgrid=_labgrid(), docs="use http://192.168.98.1:2121\n")
    assert module.check(root) == []


def test_reserved_gateway_in_labgrid_fails(tmp_path):
    module = _load_checker()
    root = _write_root(
        tmp_path,
        labgrid=_labgrid(mt3000="192.168.2.1"),
        docs="use http://192.168.98.1:2121\n",
    )
    errors = module.check(root)
    assert any("reserved gateway 192.168.2.1" in e for e in errors), errors


def test_management_overlap_fails(tmp_path):
    module = _load_checker()
    plan = {
        "reserved": [{"cidr": "192.168.2.0/24", "owner": "house"}],
        "reserved_gateways": [{"ip": "192.168.2.1", "owner": "house"}],
        "bench_management": [
            {
                "place": "gl-mt3000",
                "cidr": "192.168.2.0/24",
                "address": "192.168.2.1",
                "host_nic": "eth0",
            }
        ],
        "bench_devices": [
            {"place": "bench-mt3000", "address": "192.168.2.1", "kind": "management"}
        ],
    }
    root = _write_root(
        tmp_path,
        plan=plan,
        labgrid=_labgrid(mt3000="192.168.2.1"),
        docs="use http://192.168.98.1:2121\n",
    )
    errors = module.check(root)
    assert any("overlaps reserved" in e for e in errors), errors


def test_stale_doc_gateway_fails(tmp_path):
    module = _load_checker()
    root = _write_root(
        tmp_path,
        labgrid=_labgrid(),
        docs="use http://192.168.2.1:2121\n",
    )
    errors = module.check(root)
    assert any("still references reserved gateway 192.168.2.1" in e for e in errors), errors


def test_undeclared_serial_fleet_target_fails(tmp_path):
    module = _load_checker()
    extra = """  bench-undeclared:
    resources:
      NetworkService:
        address: "192.168.98.2"
        username: "root"
"""
    root = _write_root(
        tmp_path,
        labgrid=_labgrid(extra=extra),
        docs="use http://192.168.98.1:2121\n",
    )
    errors = module.check(root)
    assert any("bench-undeclared" in e and "no bench_devices entry" in e for e in errors), errors


def test_cli_json_and_exit_codes(tmp_path):
    root = _write_root(
        tmp_path,
        labgrid=_labgrid(mt3000="192.168.2.1"),
        docs="use http://192.168.98.1:2121\n",
    )
    proc = subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(root), "--json"],
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 1
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    assert payload["errors"]

    good = _write_root(
        tmp_path,
        labgrid=_labgrid(),
        docs="use http://192.168.98.1:2121\n",
    )
    proc = subprocess.run(
        [sys.executable, str(CHECKER), "--root", str(good)],
        text=True,
        capture_output=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "lab address check: ok" in proc.stdout
