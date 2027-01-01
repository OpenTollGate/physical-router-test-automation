#!/usr/bin/env python3
"""Reproducible labgrid/netns harness for the FIPS-metrics bottleneck track.

Generates (and with --run, executes as root) small emulated topologies using
network namespaces, veth pairs and tc netem/tbf. This is an experiment harness,
not product code: it does not configure TollGate/FIPS/MPTCP itself. Operators
run the implementation inside the namespaces and compare baseline, disjoint
paths, shared bottleneck (control) and explicit UDP-over-bond carrier modes.

Examples:
    python3 scripts/followon_labgrid_matrix.py --dry-run --topology diamond4
    sudo python3 scripts/followon_labgrid_matrix.py --run --topology line3
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Link:
    name: str
    a: str
    b: str
    rate_mbit: int = 100
    delay_ms: int = 10
    loss_pct: float = 0.0

    @property
    def ns_a(self) -> str:
        return f"tg-{self.a}"

    @property
    def ns_b(self) -> str:
        return f"tg-{self.b}"


def topologies() -> dict[str, dict]:
    return {
        "line3": {
            "nodes": ["a", "b", "c"],
            "links": [Link("a-b", "a", "b", 80, 10, 0), Link("b-c", "b", "c", 20, 25, 1.0)],
        },
        "triangle3": {
            "nodes": ["a", "b", "c"],
            "links": [
                Link("a-b", "a", "b", 80, 10, 0),
                Link("b-c", "b", "c", 60, 15, 0.2),
                Link("a-c", "a", "c", 50, 20, 0.5),
            ],
        },
        "diamond4": {
            "nodes": ["a", "b", "c", "d"],
            "links": [
                Link("a-b", "a", "b", 80, 10, 0),
                Link("a-c", "a", "c", 80, 12, 0),
                Link("b-d", "b", "d", 70, 12, 0.2),
                Link("c-d", "c", "d", 70, 14, 0.2),
                Link("b-c", "b", "c", 40, 20, 0.5),
            ],
        },
    }


def build_commands(topology: str) -> list[list[str]]:
    """Pure command generation: deterministic and testable without root."""
    if topology not in topologies():
        raise ValueError(f"unknown topology {topology!r}")
    spec = topologies()[topology]
    cmds: list[list[str]] = []
    for node in spec["nodes"]:
        ns = f"tg-{node}"
        cmds.append(["ip", "netns", "add", ns])
        cmds.append(["ip", "-n", ns, "link", "set", "lo", "up"])
        # /proc write works in minimal containers where procps/sysctl is absent.
        cmds.append(["ip", "netns", "exec", ns, "sh", "-c", "echo 1 > /proc/sys/net/ipv4/ip_forward"])
    # Give each endpoint a stable /30 on the link; veth pairs are named from the link.
    for idx, link in enumerate(spec["links"]):
        va, vb = f"v{idx}a", f"v{idx}b"
        cmds.append(["ip", "link", "add", va, "type", "veth", "peer", "name", vb])
        cmds.append(["ip", "link", "set", va, "netns", link.ns_a])
        cmds.append(["ip", "link", "set", vb, "netns", link.ns_b])
        cmds.append(["ip", "-n", link.ns_a, "addr", "add", f"10.77.{idx}.1/30", "dev", va])
        cmds.append(["ip", "-n", link.ns_b, "addr", "add", f"10.77.{idx}.2/30", "dev", vb])
        cmds.append(["ip", "-n", link.ns_a, "link", "set", va, "up"])
        cmds.append(["ip", "-n", link.ns_b, "link", "set", vb, "up"])
        for ns, dev in ((link.ns_a, va), (link.ns_b, vb)):
            cmds.append([
                "ip", "netns", "exec", ns,
                "tc", "qdisc", "replace", "dev", dev, "root", "netem",
                "rate", f"{link.rate_mbit}mbit", "delay", f"{link.delay_ms}ms",
                "loss", f"{link.loss_pct}%",
            ])
    return cmds


def run_commands(commands: list[list[str]]) -> int:
    for cmd in commands:
        proc = subprocess.run(cmd, check=False)
        if proc.returncode != 0:
            print(f"command failed ({proc.returncode}): {' '.join(cmd)}", file=sys.stderr)
            return proc.returncode
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--topology", choices=sorted(topologies()), default="diamond4")
    ap.add_argument("--dry-run", action="store_true", help="print commands as JSON")
    ap.add_argument("--run", action="store_true", help="execute (requires root/netns)")
    args = ap.parse_args(argv)
    commands = build_commands(args.topology)
    if args.dry_run or not args.run:
        print(json.dumps({"topology": args.topology, "commands": commands}, indent=2))
        return 0
    return run_commands(commands)


if __name__ == "__main__":
    raise SystemExit(main())
