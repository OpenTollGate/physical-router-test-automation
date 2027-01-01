"""Unit lane for the labgrid/netns FIPS-metrics experiment harness (no root)."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "followon_labgrid_matrix.py"


def _load():
    spec = importlib.util.spec_from_file_location("followon_labgrid_matrix", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_topologies_generate_netns_veth_and_tc_netem():
    mod = _load()
    for name in ("line3", "triangle3", "diamond4"):
        cmds = mod.build_commands(name)
        flat = [" ".join(c) for c in cmds]
        assert any("ip netns add tg-a" == c for c in flat)
        assert any("type veth peer name" in c for c in flat)
        assert any("tc qdisc replace dev" in c and "netem" in c for c in flat)
        assert any("/proc/sys/net/ipv4/ip_forward" in c and "echo 1" in c for c in flat)
        assert any("tc qdisc replace" in c and "ip netns exec tg-" in c for c in flat)


def test_unknown_topology_and_dry_run_json(capsys):
    mod = _load()
    try:
        mod.build_commands("nope")
    except ValueError as exc:
        assert "unknown topology" in str(exc)
    else:
        raise AssertionError("unknown topology accepted")
    assert mod.main(["--dry-run", "--topology", "line3"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["topology"] == "line3"
    assert len(payload["commands"]) > 5
