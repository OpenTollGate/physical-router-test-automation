#!/usr/bin/env python3
"""What the stand-in gateway shows and enforces (the dry run of the 8-hour rail, selftest/parts/8h.sh).

The real gateway answers its control socket with a snapshot of its peers and has its enforcer put each
payer's nftables counters, marks and HTB class on br-lan. The stand-in's tollgated answers with the file
this writes (FAKE_SNAPSHOT_FILE of selftest/faked.c), and its enforcer hook loads the rules this writes
(FAKE_ENFORCER_HOOK: selftest/nodefs/enforce.sh). Both are the real layout, read from the enforcer's
source (tollgate-net/src/enforcer/ip.rs): table inet tollgate with the counters d<tag>/r<tag>, the sets
known/allowed (v4, v6, by MAC), the maps to the counters, the forward chain (gates, six counting rules,
the IPv6 mark, one mark rule per payer: 0x7011000N), and on br-lan one HTB root with one class per payer
and a cls_fw filter per mark. The snapshot is STATIC: nothing moves unless `set` moves it.

  fakesnap.py make PEERS NODEDIR [NAME=DEMAND[,RESERVE]]...   the snapshot, fixture.nft and htb.txt in
                                   NODEDIR/run/st8h (the node's /run/st8h); every peer of PEERS with a
                                   demand is a payer (class 1:2, 1:3, ... in the order given), the others
                                   are not in the snapshot. DEMAND: bytes per second; shaped and reserved
                                   are demand x 1.25 (the enforcer's), unless RESERVE is given
  fakesnap.py set NODEDIR PUB FIELD VALUE                     one field of the snapshot: PUB is the start of
                                   a payer's pubkey (or - for the top level), FIELD a dotted path, VALUE
                                   an integer, or +N / -N for a change
  fakesnap.py wallet FILE [AMOUNT]                            a wallet database (proof table) beside FILE
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path

UNIT = "byte"
MINT = "http://198.51.100.61:3338"  # the gateway's own mint: what t1.sh's mint.yaml names
MARK_BASE = 0x70110000
PEER_MACS = {  # the source addresses the enforcer counts uplink by (up_rx): the station's MAC
    "198.51.100.250": "02:00:00:aa:bb:01",  # b1: tg-v2-hw-stations.sh
    "198.51.100.251": "02:00:00:aa:bb:03",  # b2: tg-v2-hw-buyers.sh
    "198.51.100.252": "02:00:00:aa:bb:04",  # b3
    "198.51.100.199": "02:00:00:aa:bb:99",  # the radio payer's br-lan (synthetic)
}
BOUGHT = 3_000_000  # bytes: what every payer has paid for and been authorized at the marks' start


def die(text: str) -> None:
    raise SystemExit(f"fakesnap: {text}")


def peers(path: str) -> list[tuple[str, str, str, str]]:
    table = []
    for line in Path(path).read_text().splitlines():
        parts = line.split()
        if len(parts) == 4:
            table.append(tuple(parts))  # type: ignore[return-value]
    return table


def snapshot(gw_pub: str, payers: list[tuple[str, str, str, int, int]], uptime_ms: int = 3_600_000) -> dict:
    out_peers = []
    for name, pub, ip, demand, reserve in payers:
        out_peers.append({
            "pubkey": pub,
            "ip": ip,
            "incoming_channels": [{"id": f"{name}-0", "signed": BOUGHT}],
            "budget": BOUGHT,
            "authorized": BOUGHT,
            "consumed": 0,
            "access": "active",  # the product's word (AccessLevel::Active); a payer with no session is left out
            "phase": "established",  # the product's word too (a session that carries)
            "shaped_rate": reserve,
            "reserved_rate": reserve,
            "budget_expires_in_ms": 25000,
            "to_payer": 0,
            "from_payer": 0,
        })
    return {
        "pubkey": gw_pub,
        "unit": UNIT,
        "mint_url": MINT,
        "uptime_ms": uptime_ms,
        "peers": out_peers,
        "holdings": [{"mint": MINT, "unit": UNIT, "amount": 123456, "kind": "proof"}],
    }


def rules(payers: list[tuple[str, str, str, int, int]]) -> tuple[str, str]:
    """(fixture.nft, htb.txt): the enforcer's table as nft -f takes it, and its tc commands with IFACE
    for the interface (enforce.sh names br-lan)."""
    tags = [pub[2:14] for _n, pub, _ip, _d, _r in payers]
    ips = [ip for _n, _pub, ip, _d, _r in payers]
    macs = [PEER_MACS.get(ip, "02:00:00:00:00:00") for _n, _pub, ip, _d, _r in payers]
    # The form is the real `nft list table inet tollgate` (nft 1.0.9 segfaults on a `type x,` line
    # with a trailing comma followed by elements; the kernel never lists one). A customer on the link
    # is counted by its address (down_tx: delivered, down_rx: received) and its MAC sits in down6_rx
    # for its IPv6; the up_* maps are for upstreams and stay empty here.
    nft = ["table inet tollgate {"]
    for t in tags:
        nft += [f"\tcounter d{t} {{", "\t\tpackets 0 bytes 0", "\t}", "",
                f"\tcounter r{t} {{", "\t\tpackets 0 bytes 0", "\t}", ""]
    for name, key, elements in (("known", "ipv4_addr", ips), ("allowed", "ipv4_addr", ips),
                                ("known_mac", "ether_addr", macs), ("allowed_mac", "ether_addr", macs),
                                ("known6", "ipv6_addr", []), ("allowed6", "ipv6_addr", [])):
        nft += [f"\tset {name} {{", f"\t\ttype {key}"]
        if elements:
            nft.append("\t\telements = { " + ", ".join(elements) + " }")
        nft += ["\t}", ""]
    for name, kind, elements in (
        ("down_tx", "ipv4_addr : counter", [f"{ip} : \"d{t}\"" for ip, t in zip(ips, tags, strict=True)]),
        ("down_rx", "ipv4_addr : counter", [f"{ip} : \"r{t}\"" for ip, t in zip(ips, tags, strict=True)]),
        ("up_tx", "ipv4_addr : counter", []),
        ("up_rx", "ether_addr : counter", []),
        ("down6_tx", "ipv6_addr : counter", []),
        ("down6_rx", "ether_addr : counter", [f"{mac} : \"r{t}\"" for mac, t in zip(macs, tags, strict=True)]),
        ("mark6", "ipv6_addr : mark", []),
    ):
        nft += [f"\tmap {name} {{", f"\t\ttype {kind}"]
        if elements:
            nft.append("\t\telements = { " + ", ".join(elements) + " }")
        nft += ["\t}", ""]
    nft += [
        "\tchain forward {", "\t\ttype filter hook forward priority filter; policy accept;",
        "\t\tip saddr @known ip saddr != @allowed drop",
        "\t\tip daddr @known ip daddr != @allowed drop",
        "\t\tmeta nfproto ipv6 ether saddr @known_mac ether saddr != @allowed_mac drop",
        "\t\tip6 daddr @known6 ip6 daddr != @allowed6 drop",
        "\t\tcounter name ip daddr map @down_tx",
        "\t\tcounter name ip saddr map @down_rx",
        "\t\tcounter name rt ip nexthop map @up_tx",
        "\t\tcounter name ether saddr map @up_rx",
        "\t\tcounter name ip6 daddr map @down6_tx",
        "\t\tmeta nfproto ipv6 counter name ether saddr map @down6_rx",
        "\t\tmeta mark set ip6 daddr map @mark6",
    ]
    tc = ["qdisc replace dev IFACE root handle 1: htb default 9999"]
    for i, (name, _pub, ip, demand, reserve) in enumerate(payers):
        classid = i + 2  # the enforcer's first class minor; a stand-in starts clean at every start
        mark = MARK_BASE | classid
        nft.append(f"\t\tip daddr {ip} meta mark set {mark:#x}")
        rate = reserve * 8  # set_shaping_rate: bits = rate x 8, burst = rate x BURST_MS / 1000, at least 1600
        burst = max(reserve * 10 // 1000, 1600)
        tc.append(f"class replace dev IFACE parent 1: classid 1:{classid} htb rate {rate}bit burst {burst}b")
        # the filter that selects the class by the mark: one per protocol, the IPv6 one at its own prio
        tc.append(f"filter replace dev IFACE protocol ip parent 1: prio 1 handle {mark:#x} fw flowid 1:{classid}")
        tc.append(f"filter replace dev IFACE protocol ipv6 parent 1: prio 2 handle {mark:#x} fw flowid 1:{classid}")
    nft += ["\t}", "}"]
    return "\n".join(nft) + "\n", "\n".join(tc) + "\n"


def cmd_make(args: list[str]) -> None:
    if len(args) < 2:
        die("make PEERS NODEDIR [NAME=DEMAND[,RESERVE]]...")
    table = peers(args[0])
    demands = {n: d for n, d in (a.split("=", 1) for a in args[2:])}
    payers = []
    for name, pub, ip, _mode in table:
        if name not in demands:
            continue
        bits = demands[name].split(",")
        try:
            demand = int(bits[0])
            reserve = int(bits[1]) if len(bits) > 1 else demand * 5 // 4
        except ValueError:
            die(f"{name}: demand and reserve are integers (got {demands[name]})")
        payers.append((name, pub, ip, demand, reserve))
    dest = Path(args[1]) / "run" / "st8h"
    dest.mkdir(parents=True, exist_ok=True)
    gw_pub = "02" + "11" * 32  # the gateway's own key is nobody's peer: a stand-in value
    (dest / "snapshot.json").write_text(json.dumps(snapshot(gw_pub, payers), separators=(",", ":")) + "\n")
    nft, tc = rules(payers)
    (dest / "fixture.nft").write_text(nft)
    (dest / "htb.txt").write_text(tc)
    print(f"fakesnap: {len(payers)} payer(s) in {dest}: " + " ".join(f"{n}={r}" for n, _p, _i, _d, r in payers))


def cmd_set(args: list[str]) -> None:
    if len(args) != 4:
        die("set NODEDIR PUB FIELD VALUE")
    node, pub, field, value = args
    path = Path(node) / "run" / "st8h" / "snapshot.json"
    try:
        snap = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        die(f"{path}: {exc}")
    if pub == "-":
        obj = snap
    else:
        found = [p for p in snap.get("peers", []) if str(p.get("pubkey", "")).startswith(pub)]
        if len(found) != 1:
            die(f"{len(found)} payers start with {pub}")
        obj = found[0]
    keys = field.split(".")
    for key in keys[:-1]:
        nxt = obj.get(key)
        if isinstance(nxt, dict):
            obj = nxt
        else:
            die(f"no table {key} on the way to {field}")
    old = obj.get(keys[-1])
    if not isinstance(old, int):
        die(f"{field} is not an integer field (it is {old!r})")
    text = value
    if text[:1] in "+-":
        new = old + int(text)
    else:
        new = int(text)
    obj[keys[-1]] = new
    path.write_text(json.dumps(snap, separators=(",", ":")) + "\n")
    print(f"fakesnap: {pub} {field}: {old} -> {new}")


def cmd_wallet(args: list[str]) -> None:
    if not args:
        die("wallet FILE [AMOUNT]")
    path = Path(args[0])
    path.parent.mkdir(parents=True, exist_ok=True)
    amount = int(args[1]) if len(args) > 1 else BOUGHT
    if path.exists():
        path.unlink()
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE proof (id TEXT PRIMARY KEY, mint_url TEXT NOT NULL, state TEXT NOT NULL, amount INTEGER NOT NULL)")
    con.execute("INSERT INTO proof VALUES ('proof-0', ?, 'UNSPENT', ?)", (MINT, amount))  # the wallet's spelling: lib.py counts upper-case states
    con.commit()
    con.close()
    print(f"fakesnap: wallet {path}: {amount} {UNIT} of {MINT}")


def main() -> int:
    commands = {"make": cmd_make, "set": cmd_set, "wallet": cmd_wallet}
    argv = sys.argv[1:]
    if not argv or argv[0] not in commands:
        print(__doc__)
        return 64
    commands[argv[0]](argv[1:])
    return 0


if __name__ == "__main__":
    sys.exit(main())
