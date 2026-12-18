#!/usr/bin/env python3
"""The pure half of the 8-hour rail: keys, snapshot fields, parsers, the money line.

Runs on the controller (ai-legion, python3 only). Nothing here talks to a router: every subcommand
reads files or stdin and prints lines, so each one is testable offline against recorded evidence
(tests/unit/test_tg_v2_hw_rail.py). The shell half, tg-v2-hw-8h-lib.sh, is the one that touches nodes.

    pubkey SECRET                 the compressed public key of a secret key (secp256k1, as libsecp256k1)
    keygen NAME                   the rail's own key for NAME: sha256("tg-v2-8h-" NAME), hex
    tag PUBKEY                    the first 12 hex of a pubkey: the gateway names its counters so
    field [--peers FILE] SNAP NAME FIELD     one field of one peer; structured values as JSON
    peers [--peers FILE] SNAP      one line per peer
    parse-classes | parse-qdiscs | parse-counters | parse-filter | parse-chain     tc/nft output -> rows
    sampler [--peers FILE] FILE    the gateway's sampler log -> CSV (one column per series)
    nodesample FILE                the node's sampler log -> CSV
    lapse FILE T0 T1               bytes and rate between two timestamps of an rx log
    money --peers FILE BEGIN END [MAXRATIO]     the money line, per payer (MONEY-NOTE on a counter reset)
    splitmark CAPTURE PREFIX        one capture of the gateway (##HW8:NAME## sections) -> a mark's files
    payermark [--before] PREFIX.json NAME [RX] [WALLET]     one payer's side of a mark (holdings as JSON on stdin)
    nodecount                     the node sampler's one line on stdin -> key=value
    meshping FILE                  the portal's mesh ping log -> one line per block of echoes
    meshpeers                      `iw dev IF station dump` on stdin -> one line per station
    wallet FILE [MINT]             a wallet database (a copy) -> balance per mint and state
    holdings                       merchantd's snapshot on stdin -> what is held

A payer is named in the session's peers file (`<name> <pubkey> <ip> <wire|radio>`, one per line);
everywhere a NAME is asked for, a pubkey is accepted too.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import sys
import tarfile
from pathlib import Path

MB = 1_000_000


class RailError(RuntimeError):
    pass


# ---------------------------------------------------------------- keys

P = 2**256 - 2**32 - 977
N = 0xFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFEBAAEDCE6AF48A03BBFD25E8CD0364141
GX = 0x79BE667EF9DCBBAC55A06295CE870B07029BFCDB2DCE28D959F2815B16F81798
GY = 0x483ADA7726A3C4655DA4FBFC0E1108A8FD17B448A68554199C47D08FFB10D4B8


def _add(pt1: tuple[int, int], pt2: tuple[int, int]) -> tuple[int, int]:
    if pt1 is None:
        return pt2
    if pt2 is None:
        return pt1
    x1, y1 = pt1
    x2, y2 = pt2
    if x1 == x2 and (y1 + y2) % P == 0:
        return None
    if pt1 == pt2:
        lam = (3 * x1 * x1) * pow(2 * y1, -1, P) % P
    else:
        lam = (y2 - y1) * pow(x2 - x1, -1, P) % P
    x3 = (lam * lam - x1 - x2) % P
    return (x3, (lam * (x1 - x3) - y1) % P)


def _mul(k: int, pt: tuple[int, int]) -> tuple[int, int]:
    result = None
    addend = pt
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _add(addend, addend)
        k >>= 1
    return result


def pubkey(secret: str) -> str:
    """The compressed pubkey of a 32-byte secret key, as libsecp256k1's SecretKey::public_key."""
    try:
        k = int(secret, 16)
    except ValueError as exc:
        raise RailError(f"not a hex secret key: {secret[:8]}…") from exc
    if not 0 < k < N:
        raise RailError("secret key is out of range")
    x, y = _mul(k, (GX, GY))
    return f"{'03' if y & 1 else '02'}{x:064x}"


def keygen(name: str) -> str:
    return hashlib.sha256(f"tg-v2-8h-{name}".encode()).hexdigest()


def tag(pub: str) -> str:
    return pub[2:14]


# ---------------------------------------------------------------- peers and snapshots

Peer = dict
Snapshot = dict


def load_json(path: str | Path) -> dict:
    """A JSON file, or {} when it is empty or unparsable (a snapshot that did not arrive is an empty
    answer: the caller decides whether that is an anomaly)."""
    try:
        text = Path(path).read_text()
    except OSError:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _loads(text: str, kind: type = dict) -> dict | list:
    """JSON from text, an empty object (or list) when there is none or it does not parse: a missing
    answer is empty, never a traceback."""
    try:
        data = json.loads(text or "{}")
    except ValueError:
        return kind()
    return data if isinstance(data, kind) else kind()


def peer_table(path: str | Path | None) -> list[tuple[str, str, str, str]]:
    """The peers file as rows (name, pubkey, ip, mode), in file order."""
    rows: list[tuple[str, str, str, str]] = []
    if path is None or not Path(path).exists():
        return rows
    for raw in Path(path).read_text().splitlines():
        cols = raw.split()
        if len(cols) >= 2 and not raw.startswith("#"):
            rows.append((cols[0], cols[1], cols[2] if len(cols) > 2 else "", cols[3] if len(cols) > 3 else ""))
    return rows


def read_peers(path: str | Path | None) -> dict[str, str]:
    """name -> pubkey; a pubkey given as a name resolves to itself."""
    peers: dict[str, str] = {}
    for name, pub, _ip, _mode in peer_table(path):
        peers[name] = pub
        peers.setdefault(pub, pub)
    return peers


def snap_peer(snap: Snapshot, pubkey_hex: str) -> Peer | None:
    for peer in snap.get("peers") or []:
        if peer.get("pubkey") == pubkey_hex:
            return peer
    return None


def paid_of(peer: Peer) -> int:
    """What the payer has paid in: the signed total of its incoming channels (cumulative)."""
    return sum(int(c.get("signed") or 0) for c in peer.get("incoming_channels") or [])


def budget_of(peer: Peer) -> int:
    b = peer.get("budget")
    if b is not None:
        return int(b)
    return int(peer.get("authorized") or 0) - int(peer.get("consumed") or 0)


def peer_row(name: str, peer: Peer | None) -> str:
    if peer is None:
        return f"{name} - - - - - - - -"
    chans = ",".join(str(c.get("id")) for c in peer.get("incoming_channels") or []) or "-"
    return (
        f"{name} {tag(peer.get('pubkey', ''))} {peer.get('access')} {peer.get('phase')} "
        f"shaped={peer.get('shaped_rate')} reserved={peer.get('reserved_rate')} budget_ms={peer.get('budget_expires_in_ms')} "
        f"budget={budget_of(peer)} to_payer={peer.get('to_payer')} from_payer={peer.get('from_payer')} "
        f"authorized={peer.get('authorized')} consumed={peer.get('consumed')} paid={paid_of(peer)} channels={chans}"
    )


def fmt(value: object) -> str:
    if value is None:
        return ""
    return json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else str(value)


# ---------------------------------------------------------------- tc and nft output

_CLASS = re.compile(r"^class htb (\S+) root")
_OTHER = re.compile(r"^class ")
_SENT = re.compile(r"^\s*Sent (\d+) bytes (\d+) pkt \(dropped (\d+)")
_BACKLOG = re.compile(r"^\s*backlog (\d+)b (\d+)p")
_QDISC = re.compile(r"^qdisc (\S+) (\S+)(?: parent (\S+))?")
_FILTER = re.compile(r"handle (0x[0-9a-f]+) classid (\S+)")
_CHAIN = re.compile(r"ip daddr (\S+) meta mark set (0x[0-9a-f]+)")
_COUNTER = re.compile(r"^\s*counter (\S+)")
_PACKETS = re.compile(r"packets (\d+) bytes (\d+)")


def _bits(text: str) -> int:
    """tc prints rates as 32768bit, 100Mbit, 1000Kbit: SI units."""
    m = re.match(r"([0-9.]+)([KMG]?)bit$", text)
    if not m:
        return 0
    scale = {"": 1, "K": 1_000, "M": 1_000_000, "G": 1_000_000_000}[m.group(2)]
    return int(float(m.group(1)) * scale)


def parse_classes(text: str) -> list[tuple]:
    """`tc -s class show dev br-lan` -> (classid, rate_bps, ceil_bps, bytes, packets, dropped, backlog_bytes)."""
    rows, cur = [], None
    for line in text.splitlines():
        m = _CLASS.match(line)
        if m:
            parts = line.split()
            rate = _bits(parts[parts.index("rate") + 1]) if "rate" in parts else 0
            ceil = _bits(parts[parts.index("ceil") + 1]) if "ceil" in parts else 0
            cur = [m.group(1), rate, ceil, 0, 0, 0, 0]
            rows.append(cur)
            continue
        if _OTHER.match(line):  # a flow class of a child qdisc (fq_codel): its backlog is the leaf's
            cur = None
            continue
        if cur is None:
            continue
        m = _SENT.match(line)
        if m:
            cur[3], cur[4], cur[5] = int(m.group(1)), int(m.group(2)), int(m.group(3))
            continue
        m = _BACKLOG.match(line)
        if m:
            cur[6] = int(m.group(1))
    return [tuple(r) for r in rows]


def parse_qdiscs(text: str) -> list[tuple]:
    """`tc -s qdisc show dev br-lan` -> (parent, kind, handle, bytes, dropped, backlog_bytes); the leaves only."""
    rows, cur = [], None
    for line in text.splitlines():
        m = _QDISC.match(line)
        if m:
            cur = None
            if m.group(3) and m.group(3) != "root":
                cur = [m.group(3), m.group(1), m.group(2), 0, 0, 0]
                rows.append(cur)
            continue
        if _OTHER.match(line):  # the class section of a combined capture
            cur = None
            continue
        if cur is None:
            continue
        m = _SENT.match(line)
        if m:
            cur[3], cur[4] = int(m.group(1)), int(m.group(3))
            continue
        m = _BACKLOG.match(line)
        if m:
            cur[5] = int(m.group(1))
    return [tuple(r) for r in rows]


def parse_counters(text: str) -> dict[str, tuple[int, int]]:
    """`nft list counters table inet tollgate` -> tag -> (bytes, packets)."""
    out: dict[str, tuple[int, int]] = {}
    name = None
    for line in text.splitlines():
        m = _COUNTER.match(line)
        if m:
            name = m.group(1)
            same = _PACKETS.search(line)  # `counter x {` on its own line, or all on one
            if same:
                out[name] = (int(same.group(2)), int(same.group(1)))
                name = None
            continue
        m = _PACKETS.search(line)
        if m and name:
            out[name] = (int(m.group(2)), int(m.group(1)))
    return out


def parse_filter(text: str) -> dict[str, str]:
    """`tc filter show dev br-lan` -> mark (0x…) -> classid."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _FILTER.search(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def parse_chain(text: str) -> dict[str, str]:
    """`nft list chain inet tollgate forward` -> address -> mark: the LAST rule per address (a new
    registration appends its rule; the old one leaks and must not win)."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _CHAIN.search(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def class_of(ip: str, chain: dict[str, str], filt: dict[str, str]) -> str:
    """The class an address is marked into, or ''."""
    mark = chain.get(ip)
    return filt.get(mark, "") if mark else ""


# ---------------------------------------------------------------- the gateway's sampler

_SEC = re.compile(r"^(T|U|S|C|Q|N|K|L):(.*)$")
_CLASSROW = re.compile(r"^(\S+):(\d+):(\d+):(\d+):(\d+):(\d+):(\d+)$")
_QROW = re.compile(r"^(\S+):(\S+):(\d+):(\d+)$")
_NUMROW = re.compile(r"^(\S+)=(\d+):(\d+)$")


def parse_sample_line(line: str) -> dict | None:
    """One sampler line -> dict with t, uptime, snap, classes, leafs, counters, known/allowed/marks, load.
    None when the line is not a sample (a marker, noise)."""
    row: dict = {}
    for field in line.rstrip("\n").split("|"):
        m = _SEC.match(field)
        if not m:
            continue
        key, body = m.group(1), m.group(2)
        if key == "T":
            row["t"] = body.strip()
        elif key == "U":
            row["uptime"] = body.strip()
        elif key == "S":
            row["snap"] = body
        elif key in ("C", "Q", "N"):
            row[key] = body
        elif key == "K":
            row["K"] = body.split()
        elif key == "L":
            row["L"] = body.split()
    if "t" not in row:
        return None
    return row


def sample_series(row: dict, names: dict[str, str]) -> dict[str, object]:
    """The series of one sample: a flat name -> value mapping (strings/ints)."""
    out: dict[str, object] = {"t": row.get("t", ""), "uptime": row.get("uptime", "")}
    snap = {}
    if row.get("snap"):
        try:
            snap = json.loads(row["snap"])
        except ValueError:
            snap = {}
    peers = snap.get("peers") or []
    out["peers"] = len(peers)
    for peer in peers:
        pub = peer.get("pubkey") or ""
        name = names.get(pub, tag(pub) if pub else "?")
        for fld in (
            "to_payer",
            "from_payer",
            "budget",
            "authorized",
            "consumed",
            "shaped_rate",
            "reserved_rate",
            "access",
        ):
            out[f"{name}.{fld}"] = budget_of(peer) if fld == "budget" and peer.get("budget") is None else peer.get(fld)
        out[f"{name}.budget_ms"] = peer.get("budget_expires_in_ms")
        out[f"{name}.paid"] = paid_of(peer)
    for part in (row.get("C") or "").split(";"):
        m = _CLASSROW.match(part)
        if m:
            cid = m.group(1)
            out[f"class.{cid}.rate"], out[f"class.{cid}.bytes"] = m.group(2), m.group(4)
            out[f"class.{cid}.dropped"], out[f"class.{cid}.backlog"] = m.group(6), m.group(7)
    for part in (row.get("Q") or "").split(";"):
        m = _QROW.match(part)
        if m:
            out[f"leaf.{m.group(1)}.{m.group(2)}.dropped"] = m.group(3)
            out[f"leaf.{m.group(1)}.{m.group(2)}.backlog"] = m.group(4)
    for part in (row.get("N") or "").split(";"):
        m = _NUMROW.match(part)
        if m:
            out[f"counter.{m.group(1)}"], out[f"counter.{m.group(1)}.packets"] = m.group(2), m.group(3)
    k = row.get("K") or []
    for i, fld in enumerate(("known", "allowed", "marks")):
        if len(k) > i:
            out[fld] = k[i]
    load = row.get("L") or []
    for i, fld in enumerate(("load1", "load5", "memavail")):
        if len(load) > i:
            out[fld] = load[i]
    return out


def sampler_csv(lines, peers_file: str | None) -> tuple[list[str], list[list[str]]]:
    names = read_peers(peers_file) if peers_file else {}
    series: list[str] = ["t", "uptime"]
    rows: list[list[str]] = []
    for line in lines:
        row = parse_sample_line(line)
        if not row:
            continue
        s = sample_series(row, names)
        for key in s:
            if key not in series:
                series.append(key)
        rows.append(s)
    table = [[str(r.get(k, "")) for k in series] for r in rows]
    for i, r in enumerate(rows):
        table[i][0] = str(r.get("t", ""))
    return series, table


# ---------------------------------------------------------------- the node's sampler

_NODE = re.compile(r"^D:(\d+) U:(\S+) IF:(\d+) (\d+) M:(\d+) T:(\d+) (\d+) L:(\S+)")
_NMARK = re.compile(r"^E:(\S+) (.*)$")


def nodesample_csv(lines) -> tuple[list[str], list[list[str]]]:
    """uptime date rx tx memavail outsegs retrans load1 mark drx dtx dretrans (deltas per second)."""
    series = ["uptime", "date", "rx", "tx", "memavail", "outsegs", "retrans", "load1", "mark", "drx", "dtx", "dretrans"]
    rows: list[list[str]] = []
    mark = ""
    prev = None
    for line in lines:
        line = line.rstrip("\n")
        m = _NMARK.match(line)
        if m:
            mark = f"{m.group(2)}@{m.group(1)}"
            continue
        m = _NODE.match(line)
        if not m:
            continue
        d, u, rx, tx, mem, out, retr, load = m.groups()
        if prev:
            dt = max(float(u) - float(prev[1]), 0.001)
            drx, dtx, dr = int(rx) - int(prev[2]), int(tx) - int(prev[3]), int(retr) - int(prev[6])
        else:
            dt, drx, dtx, dr = 0.0, 0, 0, 0
        rows.append([u, d, rx, tx, mem, out, retr, load, mark, str(drx), str(dtx), str(dr)])
        mark = ""
        prev = (d, u, rx, tx, mem, out, retr, load)
    return series, rows


# ---------------------------------------------------------------- client byte logs


def lapse(samples: list[tuple[float, int]], t0: float, t1: float) -> tuple[int, float, float, float]:
    """Bytes and mean rate of an rx log between t0 and t1: the last sample at or before t0 and the first
    at or after t1. Returns (bytes, rate_bytes_per_s, t_first, t_last)."""
    if not samples:
        return (0, 0.0, 0.0, 0.0)
    first = [s for s in samples if s[0] <= t0]
    last = [s for s in samples if s[0] >= t1]
    a = first[-1] if first else samples[0]
    b = last[0] if last else samples[-1]
    if b[0] <= a[0]:
        return (0, 0.0, a[0], a[0])
    return (b[1] - a[1], (b[1] - a[1]) / (b[0] - a[0]), a[0], b[0])


def read_rx(path: str | Path, column: int = 1) -> list[tuple[float, int]]:
    """Lines `<timestamp> <bytes> [<bytes>…]`: (time, bytes) of the given column."""
    out = []
    for raw in Path(path).read_text().splitlines():
        cols = raw.split()
        if len(cols) > column:
            try:
                out.append((float(cols[0]), int(cols[column])))
            except ValueError:
                continue
    return out


# ---------------------------------------------------------------- money


MARK_FILES = ("gw.json", "json", "counters.txt", "filter.txt", "chain.txt", "class.txt")


def mark_file(prefix: str | Path, ext: str) -> Path:
    """A mark's file: PREFIX + EXT, joined as text (a prefix is not a stem: `a.t0` must stay `a.t0.gw.json`)."""
    return Path(f"{prefix}{ext}")


def _read_text(path: Path) -> str:
    return path.read_text() if path.exists() else ""


def _read_marks(prefix: str | Path) -> dict:
    out: dict = {"gw": load_json(mark_file(prefix, ".gw.json")), "payer": load_json(mark_file(prefix, ".json"))}
    out["counters"] = parse_counters(_read_text(mark_file(prefix, ".counters.txt")))
    out["filter"] = parse_filter(_read_text(mark_file(prefix, ".filter.txt")))
    out["chain"] = parse_chain(_read_text(mark_file(prefix, ".chain.txt")))
    out["class"] = {r[0]: r for r in parse_classes(_read_text(mark_file(prefix, ".class.txt")))}
    return out


def _wallet_dir(path: Path) -> Path | None:
    """The directory holding the wallet copy: FILE's own, or what a fetched FILE.tgz holds (unpacked beside it,
    the WAL and its index with it, so the copy reads as one). None when there is no wallet to read."""
    if path.suffix != ".tgz":
        return path.parent if path.exists() else None
    dest = path.with_suffix("")
    try:
        if not (dest / "wallet.sqlite").exists():
            with tarfile.open(path) as tar:
                tar.extractall(dest, filter="data")
    except (OSError, tarfile.TarError):
        return None
    return dest if (dest / "wallet.sqlite").exists() else None


def _wallet_rows(path: Path) -> list | None:
    """(mint_url, state, amount) summed over the wallet's proofs, or None when it cannot be read."""
    d = _wallet_dir(path)
    if d is None:
        return None
    for uri in (f"file:{d / 'wallet.sqlite'}?mode=ro", f"file:{d / 'wallet.sqlite'}?immutable=1"):
        try:
            con = sqlite3.connect(uri, uri=True)
            rows = con.execute("SELECT mint_url, state, SUM(amount) FROM proof GROUP BY mint_url, state").fetchall()
            con.close()
            return rows
        except sqlite3.Error:
            rows = None
    return None


def _wallet_balance(path: Path, mint: str | None) -> tuple[int, int]:
    """(balance held of MINT, balance held in total) of a wallet copy: proofs not spent."""
    rows = _wallet_rows(path)
    if rows is None:
        return (-1, -1)
    totals: dict[str, int] = {}
    total = 0
    for mint_url, state, amount in rows:
        if state in ("UNSPENT", "RESERVED", "PENDING") and amount:
            totals[str(mint_url)] = totals.get(str(mint_url), 0) + int(amount)
            total += int(amount)
    return (totals.get(mint, 0) if mint else total, total)


def _int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _balance(mark: dict, view: str, base: Path) -> tuple[int, str] | None:
    """(balance held, source) of one view of a payer's mark, or None when that view has no wallet reading.
    `after` is the mark's own reading (`holdings`, `wallet`); `before` is the one taken before its rx
    sample (`holdings_before`, `wallet_before`): a mark taken twice brackets the instant."""
    if view == "after":
        held, name = mark.get("holdings"), mark.get("wallet")
    else:
        held, name = mark.get("holdings_before"), mark.get("wallet_before")
    if isinstance(held, list) and held:
        return sum(int(h.get("amount") or 0) for h in held if isinstance(h, dict)), "live"
    if not name:
        return None
    got = _wallet_balance(base / name, None)[0]
    return (got, "copy") if got >= 0 else None


def money(peers_file: str | Path, begin: str | Path, end: str | Path, maxratio: float) -> list[str]:
    table = peer_table(peers_file)
    names = {name: pub for name, pub, _ip, _mode in table}
    order = [name for name, _pub, _ip, _mode in table]
    b = _read_marks(begin)
    e = _read_marks(end)
    lines: list[str] = []
    n_anom = n_note = n_ok = 0
    if not b["gw"] or not e["gw"]:
        return [f"MONEY-ANOMALY a gateway snapshot is missing ({begin} or {end}): no money line"]
    up0, up1 = _int(b["gw"].get("uptime_ms")), _int(e["gw"].get("uptime_ms"))
    if up0 is not None and up1 is not None and up1 < up0:
        lines.append(
            f"MONEY-NOTE gateway: it restarted between the marks (uptime {up0} -> {up1} ms): its counters began again at zero"
        )
    for name in order:
        pub = names.get(name, "")
        p0, p1 = snap_peer(b["gw"], pub), snap_peer(e["gw"], pub)
        c0 = b["payer"].get(name) if isinstance(b["payer"], dict) else None
        c1 = e["payer"].get(name) if isinstance(e["payer"], dict) else None
        flags = []
        t = tag(pub)
        dt = f"d{t}"  # the gateway names a peer's delivered counter d<tag> (enforcer/ip.rs counter_names)
        parts = [f"{name}:"]
        # payer side (what the wallet paid) against the gateway side (what it drew and delivered)
        if p0 and p1:
            dpaid, ddrawn = paid_of(p1) - paid_of(p0), int(p1.get("authorized") or 0) - int(p0.get("authorized") or 0)
            dbudget = budget_of(p1) - budget_of(p0)
            gap = dpaid - ddrawn - dbudget
            rel = abs(gap) / max(dpaid, 1)
            parts.append(f"paid {dpaid:+d} drawn {ddrawn:+d} budget {dbudget:+d} identity_gap {100 * rel:.3f}%")
            if rel > maxratio and dpaid > 0:
                flags.append(
                    f"MONEY-ANOMALY {name}: ledger identity off by {100 * rel:.2f}% (paid − drawn − Δbudget = {gap} B) over {dpaid} B paid"
                )
            dtp = int(p1.get("to_payer") or 0) - int(p0.get("to_payer") or 0)
            parts.append(f"to_payer {dtp:+d}")
            if sorted(c.get("id") for c in p0.get("incoming_channels") or []) != sorted(
                c.get("id") for c in p1.get("incoming_channels") or []
            ):
                flags.append(f"MONEY-NOTE {name}: the channel set changed between the marks")
        else:
            dpaid = None
            parts.append("peer absent at one of the marks" if (p0 or p1) else "not a peer of the gateway")
        dcount = (
            (e["counters"].get(dt, (0, 0))[0] - b["counters"].get(dt, (0, 0))[0])
            if dt in e["counters"] and dt in b["counters"]
            else None
        )
        parts.append(f"counter {dcount:+d}" if dcount is not None else "counter -")
        cid = class_of(dict((n, ip) for n, _pub, ip, _mode in table).get(name, ""), e["chain"], e["filter"])
        dclass = None
        if cid and cid in e["class"] and cid in b["class"]:
            dclass = e["class"][cid][3] - b["class"][cid][3]
            parts.append(f"class {cid} {dclass:+d} dropped {e['class'][cid][5] - b['class'][cid][5]}")
        # a counter that went backwards is a gateway that restarted: the interval has no byte view, not a
        # negative amount of traffic
        reset = (dcount is not None and dcount < 0) or (dclass is not None and dclass < 0)
        if reset:
            seen = (
                f"{b['counters'][dt][0]} -> {e['counters'][dt][0]} B"
                if dcount is not None
                else f"class {cid} {dclass:+d}"
            )
            flags.append(
                f"MONEY-NOTE {name}: COUNTER RESET — the gateway's byte counter went backwards ({seen}): it restarted between the marks"
            )
        rx = None
        if c0 and c1 and c0.get("rx") is not None and c1.get("rx") is not None:
            rx = int(c1["rx"]) - int(c0["rx"])
            parts.append(f"rx {rx:+d}")
        if dcount is not None and rx is not None and rx > MB and not reset:
            ratio = dcount / rx
            parts.append(f"counter/rx {ratio:.4f}")
            if ratio < 0.98:
                flags.append(
                    f"MONEY-ANOMALY {name}: UNMETERED — the client received {rx} B, the gateway counted {dcount} B (counter/rx {ratio:.3f})"
                )
            elif ratio > 1.10:
                flags.append(
                    f"MONEY-NOTE {name}: the gateway counted {100 * (ratio - 1):.1f}% more than the client received (queue drops, retransmissions)"
                )
        if dpaid == 0 and rx is not None and rx > MB:
            flags.append(f"MONEY-ANOMALY {name}: UNPAID — {rx} B received, nothing paid in the interval")
        # the wallet's own view: a mark taken twice carries a reading before and after its rx sample; the
        # pair that meets the ledger best stands for the instant (and says so when it is not the plain one)
        pairs = []
        if c0 and c1:
            for vb in ("after", "before"):
                for va in ("after", "before"):
                    w0, w1 = _balance(c0, vb, Path(begin).parent), _balance(c1, va, Path(end).parent)
                    if w0 and w1:
                        pairs.append((abs(w1[0] - w0[0] + (dpaid or 0)), vb, va, w0, w1))
        if pairs:
            pairs.sort(key=lambda p: p[0])  # stable: the plain readings (after/after) win a tie
            _, vb, va, w0, w1 = pairs[0]
            dw = w1[0] - w0[0]
            view = "" if (vb, va) == ("after", "after") else f"; begin={vb}, end={va}"
            parts.append(f"wallet {dw:+d} ({w1[1]}{view})")
            if dpaid and abs(dw + dpaid) > maxratio * dpaid:
                flags.append(f"MONEY-NOTE {name}: the wallet holds {abs(dw + dpaid)} B more/less than it paid")
        lines.append("money " + " ".join(parts))
        for fl in flags:
            lines.append(fl)
        if any(f.startswith("MONEY-ANOMALY") for f in flags):
            n_anom += 1
        elif any(f.startswith("MONEY-NOTE") for f in flags):
            n_note += 1
        else:
            n_ok += 1
    lines.append(f"money summary: payers={len(order)} clean={n_ok} noted={n_note} anomaly={n_anom}")
    return lines


# ---------------------------------------------------------------- marks

MARK_SECTION = re.compile(r"^##HW8:([A-Z0-9_]+)##\s*$")


def split_mark(text: str, prefix: str | Path) -> list[str]:
    """One capture of the gateway (`##HW8:NAME##` starts a section) -> the mark's files. SNAP is the
    gateway's snapshot: the first line that parses as a JSON object, written as PREFIX.gw.json (nothing
    is written when there is none: a missing file is the missing snapshot). Every other section goes to
    PREFIX.<name>.txt. Returns what was written; files of an earlier mark under this prefix go first."""
    for ext in MARK_FILES:
        mark_file(prefix, ext).unlink(missing_ok=True)
    sections: dict[str, list[str]] = {}
    cur = None
    for line in text.splitlines():
        m = MARK_SECTION.match(line)
        if m:
            cur = None if m.group(1) == "END" else m.group(1)  # END closes the last section
            sections.setdefault(cur or "", [])
        elif cur is not None:
            sections[cur].append(line)
    written: list[str] = []
    for name, lines in sections.items():
        if not name:  # what preceded the first marker
            continue
        if name == "SNAP":
            for line in lines:
                try:
                    snap = json.loads(line)
                except ValueError:
                    continue
                if isinstance(snap, dict):
                    mark_file(prefix, ".gw.json").write_text(json.dumps(snap) + "\n")
                    written.append("gw.json")
                    break
        else:
            mark_file(prefix, f".{name.lower()}.txt").write_text("\n".join(lines).strip("\n") + "\n")
            written.append(name.lower())
    return written


def payer_mark(
    path: str | Path, name: str, rx: int | None, wallet: str | None, held: list, before: bool = False
) -> list[str]:
    """One payer's side of a mark, merged into the payers file: NAME -> {rx, holdings, wallet}. `wallet` is
    a path relative to the marks directory (a copy of the payer's wallet database). With `before`, the
    reading is the one taken BEFORE the mark's rx sample and lands under `holdings_before`/`wallet_before`
    (money() picks the pair of readings that meets the ledger best). Returns the payers."""
    data = load_json(path)
    entry: dict = data.get(name) if isinstance(data.get(name), dict) else {}
    sfx = "_before" if before else ""
    if rx is not None:
        entry["rx"] = rx
    if wallet:
        entry["wallet" + sfx] = wallet
    held = [h for h in held if isinstance(h, dict)] if isinstance(held, list) else []
    if held:
        entry["holdings" + sfx] = held
    data[name] = entry
    mark_file(path, "").parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, sort_keys=True, indent=1) + "\n")
    return sorted(data)


def node_count(text: str) -> dict[str, str]:
    """The node sampler's one-line answer (`tg-v2-hw-nclctl.sh cnt`) -> epoch uptime rx tx memavail_kB."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        m = _NODE.match(line)
        if m:
            out = {
                "uptime": m.group(2),
                "rx": m.group(3),
                "tx": m.group(4),
                "memavail_kB": m.group(5),
                "outsegs": m.group(6),
                "retrans": m.group(7),
                "load1": m.group(8),
            }
    for raw in text.splitlines():
        if raw.startswith("D:"):
            out["epoch"] = raw[2:].split()[0]
    return out


# ---------------------------------------------------------------- mesh

_PING_REPLY = re.compile(r"seq=(\d+).*time=([0-9.]+) ms")
# BusyBox (the portal): `20 packets transmitted, 20 packets received, 0% packet loss`; iputils (a station
# on the controller): `20 packets transmitted, 20 received, 0% packet loss, time 19496ms`
_PING_SUMMARY = re.compile(r"(\d+) packets transmitted, (\d+)(?: packets)? received(?:, ([0-9.]+)% packet loss)?")


def _quant(times: list[float], q: float) -> float:
    return times[min(len(times) - 1, int(q * len(times)))] if times else float("nan")


def meshping(text: str) -> list[tuple[str, int, int, float, float, float, float]]:
    """Blocks of echoes (each starts with a `B:` line): (block, sent, received, loss%, p50, p95, max) in ms."""
    blocks: list[tuple[str, int, int, float, float, float, float]] = []
    cur: str | None = None
    times: list[float] = []
    for line in text.splitlines():
        if line.startswith("B:"):
            cur = line[2:].strip()
            times = []
            continue
        m = _PING_REPLY.search(line)
        if m and cur is not None:
            times.append(float(m.group(2)))
            continue
        m = _PING_SUMMARY.search(line)
        if m and cur is not None:
            sent, recv = int(m.group(1)), int(m.group(2))
            loss = float(m.group(3)) if m.group(3) else 100.0 * (sent - recv) / max(sent, 1)
            st = sorted(times)
            blocks.append((cur, sent, recv, loss, _quant(st, 0.5), _quant(st, 0.95), st[-1] if st else float("nan")))
            cur = None
    return blocks


_STATION = re.compile(r"^Station (\S+)")
_FIELD = re.compile(r"^\s*(rx bytes|tx bytes|tx retries|tx failed|signal):\s*(-?[0-9]+)")


def meshpeers(text: str) -> list[tuple[str, int, int, int, int, int]]:
    """`iw dev IF station dump` -> (mac, rx_bytes, tx_bytes, tx_retries, tx_failed, signal_dbm)."""
    out: list[tuple[str, int, int, int, int, int]] = []
    cur: list | None = None
    for line in text.splitlines():
        m = _STATION.match(line)
        if m:
            cur = [m.group(1), 0, 0, 0, 0, 0]
            out.append(cur)
            continue
        m = _FIELD.match(line)
        if m and cur is not None:
            idx = {"rx bytes": 1, "tx bytes": 2, "tx retries": 3, "tx failed": 4, "signal": 5}[m.group(1)]
            cur[idx] = int(m.group(2))
    return [tuple(r) for r in out]


# ---------------------------------------------------------------- holdings, CLI


def holdings(snap: dict, mint: str | None = None) -> list[tuple[str, str, int, str]]:
    return [
        (str(h.get("mint")), str(h.get("unit")), int(h.get("amount") or 0), str(h.get("kind")))
        for h in (snap.get("holdings") or [])
        if mint is None or h.get("mint") == mint
    ]


def _table(series: list[str], rows: list[list[str]]) -> str:
    return "\n".join([",".join(series)] + [",".join(r) for r in rows])


STDIN_COMMANDS = {
    "parse-classes",
    "parse-qdiscs",
    "parse-counters",
    "parse-filter",
    "parse-chain",
    "meshpeers",
    "holdings",
    "holdingsjson",
    "payermark",
    "nodecount",
}


def _usage(msg: str) -> int:
    print(
        f"lib: {msg}\nusage: {Path(sys.argv[0]).name} [--peers FILE] [--last N] [--before] COMMAND [ARGS]\n{__doc__}",
        file=sys.stderr,
    )
    return 2


def _split(argv: list[str]) -> tuple[list[str], dict, bool] | int:
    """argv -> (the command and its arguments, options, flags). The options go anywhere on the line
    (`money BEGIN END --peers FILE` is as valid as `money --peers FILE BEGIN END`)."""
    pos: list[str] = []
    opts: dict = {"--peers": None, "--last": 0}
    flags: set[str] = set()
    i = 0
    while i < len(argv):
        arg = argv[i]
        name, eq, value = arg.partition("=")
        if name in opts:  # an option with one value: `--peers FILE` or `--peers=FILE`
            if not eq:
                i += 1
                if i >= len(argv):
                    return _usage(f"option {name} takes one value")
                value = argv[i]
            opts[name] = value
        elif arg == "--before":
            flags.add(arg)
        elif arg in ("-h", "--help"):
            print(__doc__)
            return 0
        elif arg.startswith("--"):
            return _usage(f"unrecognized option: {arg}")
        else:
            pos.append(arg)
        i += 1
    return pos, opts, "--before" in flags


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    split = _split(argv)
    if isinstance(split, int):
        return split
    pos, opts, before = split
    if not pos:
        return _usage("no command")
    cmd, args = pos[0], pos[1:]
    last = int(opts["--last"] or 0)
    peers = opts["--peers"]
    wants_stdin = (
        cmd in STDIN_COMMANDS
        or (cmd in ("field", "peers") and args and args[0] == "-")
        or (cmd == "meshping" and not args)
    )
    stdin = sys.stdin.read() if wants_stdin else ""
    if cmd == "pubkey":
        print(pubkey(args[0]))
    elif cmd == "keygen":
        print(keygen(args[0]))
    elif cmd == "tag":
        print(tag(args[0]))
    elif cmd in ("field", "peers"):
        snap = load_json(args[0]) if args[0] != "-" else _loads(stdin)
        names = read_peers(peers) if peers else {}
        if cmd == "peers":
            order = [name for name, _pub, _ip, _mode in peer_table(peers)]
            for name in order or sorted(names):
                print(peer_row(name, snap_peer(snap, names.get(name, name))))
            extra = [p for p in snap.get("peers") or [] if p.get("pubkey") not in names.values()]
            for p in extra:
                print(peer_row(tag(p.get("pubkey", "")), p))
        else:
            pub = names.get(args[1], args[1])
            p = snap_peer(snap, pub)
            if p is None or args[2] not in p:
                print("")
            else:
                print(fmt(p[args[2]]))
    elif cmd == "parse-classes":
        for r in parse_classes(stdin):
            print(*r)
    elif cmd == "parse-qdiscs":
        for r in parse_qdiscs(stdin):
            print(*r)
    elif cmd == "parse-counters":
        for name, (bytes_, packets) in parse_counters(stdin).items():
            print(name, bytes_, packets)
    elif cmd == "parse-filter":
        for mark, cid in parse_filter(stdin).items():
            print(mark, cid)
    elif cmd == "parse-chain":
        for addr, mark in parse_chain(stdin).items():
            print(addr, mark)
    elif cmd == "sampler":
        series, rows = sampler_csv(Path(args[0]).read_text().splitlines(), peers)
        print(_table(series, rows))
    elif cmd == "nodesample":
        series, rows = nodesample_csv(Path(args[0]).read_text().splitlines())
        print(_table(series, rows))
    elif cmd == "lapse":
        samples = read_rx(args[0], int(args[3]) if len(args) > 3 else 1)
        nbytes, rate, t_first, t_last = lapse(samples, float(args[1]), float(args[2]))
        print(f"bytes={nbytes} rate_Bps={rate:.0f} from={t_first:.3f} to={t_last:.3f}")
    elif cmd == "money":
        if len(args) < 3 or not peers:
            return _usage("money --peers FILE BEGIN END [MAXRATIO]")
        for line in money(peers, args[0], args[1], float(args[2]) if len(args) > 2 else 0.02):
            print(line)
    elif cmd == "meshping":
        blocks = meshping(Path(args[0]).read_text()) if args else meshping(stdin)
        for blk in blocks[-last:] if last else blocks:
            print(
                f"block {blk[0]} sent {blk[1]} received {blk[2]} loss {blk[3]:.0f}% p50 {blk[4]:.2f} p95 {blk[5]:.2f} max {blk[6]:.2f}"
            )
    elif cmd == "meshpeers":
        for r in meshpeers(stdin):
            print(*r)
    elif cmd == "wallet":
        path = Path(args[0])
        mint = args[1] if len(args) > 1 else None
        held, total = _wallet_balance(path, mint)
        per = _wallet_rows(path) or []
        print(f"held {held} total {total}")
        for mint_url, state, amount in per:
            print(f"{mint_url} {state} {amount}")
    elif cmd in ("holdings", "holdingsjson"):
        snap = _loads(stdin)
        if isinstance(snap.get("data"), dict) and "holdings" not in snap:
            snap = snap["data"]  # merchantd's control socket answers {"status": "ok", "data": <snapshot>}
        rows = holdings(snap, args[0] if args else None)
        if cmd == "holdingsjson":  # the list a payer's mark keeps
            print(json.dumps([dict(zip(("mint", "unit", "amount", "kind"), r, strict=True)) for r in rows]))
        else:
            for h in rows:
                print(*h)
    elif cmd == "splitmark":
        if len(args) != 2:
            return _usage("splitmark CAPTURE PREFIX")
        written = split_mark(Path(args[0]).read_text(), args[1])
        print(f"gw={'ok' if 'gw.json' in written else 'missing'} written={','.join(written) or '-'}")
    elif cmd == "payermark":
        if len(args) < 2 or len(args) > 4:
            return _usage("payermark PREFIX.json NAME [RX] [WALLET]")
        rx = int(args[2]) if len(args) > 2 and args[2].isdigit() else None
        wallet = args[3] if len(args) > 3 else None
        print(" ".join(payer_mark(args[0], args[1], rx, wallet, _loads(stdin, list), before)))
    elif cmd == "nodecount":
        for key, value in node_count(stdin).items():
            print(f"{key}={value}")
    else:
        return _usage(f"unknown command: {cmd}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except RailError as exc:
        print(f"lib: {exc}", file=sys.stderr)
        sys.exit(1)
