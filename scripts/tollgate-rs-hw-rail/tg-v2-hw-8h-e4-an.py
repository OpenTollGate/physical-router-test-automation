#!/usr/bin/env python3
"""A gateway crash as its payers saw it (E4): the bytes they got past the enforcer, and when it was back.

  tg-v2-hw-8h-e4-an.py RX_LOG GW_LOG T0 ID:CLASS:IP … [log=PATH]
    RX_LOG        what hw8_rxlog_start wrote: a column per payer, its receive counter in bytes (~5 Hz);
                  several logs, comma-separated, are read as one — the radio payer's, every reading of
                  it a lease contact, has a cadence of its own
    GW_LOG        what hw8_gwsample_start wrote: the gateway's snapshot, its classes, its counters
    T0            the controller's clock at the crash, seconds.nanoseconds
    ID:CLASS:IP   a payer: its column in RX_LOG, its class in B/s, its address in the snapshot
    log=PATH      the gateway's log around the crash: what a payer came back to is read from its
                  "a payer came back to its budget" lines, by the payer's key

  Prints `<payer>_<name>=<value>` and `gw_<name>=<value>` lines, every time counted in seconds from T0.
  A payer's traffic is `fast` while it moves more than 1.5 times its class (the enforcer does not
  hold it), `slow` under a tenth (it is held, or gone), in class otherwise; `<payer>_back_at` is
  where it stays in class for 3 s with nothing fast after. The gateway is `up` when its snapshot
  answers; it has a `gate` while its counters are listed and a `shaper` while its classes are.
  Kernel state left behind by a gateway that is down is counted on its own (`gw_stale_seconds`): it
  still holds the payers, and nobody meters them. `gw_unenforced_from_at` … `until_at` is the span
  of samples with neither a gate nor a shaper.
  What does not add up is printed on stderr as `E4-ANOMALY …`; a number that depends on it is left out.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

FAST = 1.5   # a payer faster than this times its class is not held
SLOW = 0.1   # under this times its class it is held or gone
LOW = 0.4    # what counts as in class on the low side
HELD = 3.0   # in class this long, with nothing fast after: back
BEFORE = 15.0   # the seconds before the crash that make a payer's rate before it


def fail(text: str) -> None:
    print(f"E4-ANOMALY {text}", file=sys.stderr)


def rx_samples(paths: str) -> list[tuple[float, dict[str, int | None]]]:
    """the receive counter of each column at each reading of the rx logs, by time"""
    out = []
    for path in paths.split(","):
        out += rx_log(path)
    return sorted(out, key=lambda r: r[0])


def rx_log(path: str) -> list[tuple[float, dict[str, int | None]]]:
    """the receive counter of each column at each reading of one rx log"""
    cols: list[str] | None = None
    out = []
    for line in Path(path).read_text().splitlines():
        if line.startswith("#"):
            if "rx_bytes of:" in line:
                cols = line.split("rx_bytes of:", 1)[1].split()
            continue
        f = line.split()
        if not f or cols is None:
            continue
        try:
            t = float(f[0])
        except ValueError:
            continue
        row: dict[str, int | None] = {}
        for cid, v in zip(cols, f[1:], strict=False):
            row[cid] = int(v) if v.isdigit() else None
        out.append((t, row))
    return out


def span(items: list[tuple], nd: int = 1) -> float:
    """the seconds an item covers: from its first field to field nd"""
    return sum(i[nd] - i[0] for i in items)


def payer(name: str, cls: int, samples: list, t0: float, window: tuple | None = None) -> dict:
    """one payer's traffic around the crash, from its receive counter; what it moved while the gateway
    was away (window: the gateway's last answer before, its first after), whoever limited it then"""
    r: dict = {f"{name}_class": cls}
    ints: list[tuple] = []   # (from, to, B/s, bytes) between two readings that are both numbers
    series = [(t, row[name]) for t, row in samples if row.get(name) is not None]
    for (t1, x), (t2, y) in zip(series, series[1:], strict=False):
        if t2 <= t1 or y < x:
            continue
        ints.append((t1, t2, (y - x) / (t2 - t1), y - x))
    if not ints:
        fail(f"{name}: fewer than two readings of its counter")
        return r
    before = [i for i in ints if i[1] <= t0 and i[0] >= t0 - BEFORE]
    if before:
        r[f"{name}_rate_before"] = int(sum(i[3] for i in before) / span(before))
    # an interval straddling the crash counts from the crash on, less what its rate before would have
    # moved in the part before it (a reading a second apart cannot show when the fast part began)
    pre = int(r.get(f"{name}_rate_before") or 0)
    after = []
    for t1, t2, rate, nbytes in ints:
        if t2 <= t0:
            continue
        if t1 < t0:
            nbytes = max(0, nbytes - int(pre * (t0 - t1)))
            rate, t1 = nbytes / (t2 - t0), t0
        after.append((t1, t2, rate, nbytes))
    if not after:
        fail(f"{name}: no reading after the crash")
        return r
    fast = [i for i in after if i[2] > FAST * cls]
    slow = [i for i in after if i[2] < SLOW * cls]
    r[f"{name}_after_seconds"] = round(span(after), 2)
    r[f"{name}_fast_seconds"] = round(span(fast), 2)
    r[f"{name}_slow_seconds"] = round(span(slow), 2)
    r[f"{name}_fast_bytes"] = sum(i[3] for i in fast)
    r[f"{name}_fast_rate_max"] = int(max((i[2] for i in fast), default=0))
    runs: list[float] = []   # the fast intervals in a row (a reading that cannot be trusted is one alone)
    end = None
    for t1, t2, _, _ in fast:
        if end is not None and t1 - end < 0.05:
            runs[-1] += t2 - t1
        else:
            runs.append(t2 - t1)
        end = t2
    r[f"{name}_fast_runs"] = len(runs)
    r[f"{name}_fast_longest_run"] = round(max(runs), 2) if runs else 0.0
    if window:
        covered, moved = 0.0, 0.0
        for t1, t2, rate, _ in ints:
            a, b = max(t1, window[0]), min(t2, window[1])
            if b > a:
                covered, moved = covered + b - a, moved + rate * (b - a)
        r[f"{name}_down_seconds"] = round(covered, 2)
        r[f"{name}_down_bytes"] = int(moved)
    for tag, items in (("fast", fast), ("slow", slow)):
        if items:
            r[f"{name}_first_{tag}_at"] = round(items[0][0] - t0, 2)
            r[f"{name}_last_{tag}_at"] = round(items[-1][1] - t0, 2)
    # back: in class for HELD s in a row, after the last fast interval
    start = fast[-1][1] if fast else t0
    run = 0.0
    run_from = None
    for t1, t2, rate, _ in after:
        if t2 <= start:
            continue
        if FAST * cls >= rate >= LOW * cls:
            if run == 0.0:
                run_from = t1
            run += t2 - t1
            if run >= HELD:
                r[f"{name}_back_at"] = round(run_from - t0, 2)
                break
        else:
            run = 0.0
    if f"{name}_back_at" not in r:
        fail(f"{name}: not back in class for {HELD:.0f} s within its last reading (+{after[-1][1] - t0:.1f} s)")
    return r


def gateway(path: str, t0: float) -> tuple[dict, list]:
    """the gateway's own times from its sampler log, and the log's rows for the budgets"""
    g: dict = {}
    rows: list = []   # (t, up, gate, classes, snapshot)
    for line in Path(path).read_text().splitlines():
        if not line.startswith("T:"):
            continue
        f = dict(part.split(":", 1) for part in line.split("|") if ":" in part)
        try:
            t = float(f.get("T") or "")
        except ValueError:
            continue
        try:
            snap = json.loads(f.get("S") or "null")
        except ValueError:
            snap = None
        up = isinstance(snap, dict) and "peers" in snap
        n = sum(1 for e in (f.get("C") or "").split(";") if len(e.split(":")) >= 7 and e.split(":")[1].isdigit())
        rows.append((t, up, bool(f.get("N")), n, snap if up else None))
    if not rows:
        fail("gw: no samples in the gateway's log")
        return g, rows
    nbefore = max((r[3] for r in rows if r[0] < t0), default=0)
    g["gw_classes_before"] = nbefore
    down = next((r[0] for r in rows if r[0] >= t0 and not r[1]), None)
    if down is None:
        fail("gw: the gateway answers in every sample after the crash")
        return g, rows
    last_up = max((r[0] for r in rows if r[0] < down and r[1]), default=down)
    ups = [r[0] for r in rows if r[0] >= down and r[1]]
    pairs = list(zip(rows, rows[1:], strict=False))
    if not ups:
        fail("gw: the gateway does not answer again")
    else:
        g["gw_down_seconds"] = round(ups[0] - last_up, 2)
        g["gw_back_at"] = round(ups[0] - t0, 2)
        g["_window"] = (last_up, ups[0])
        again = [b[0] for a, b in pairs if a[0] >= down and a[1] and not b[1]]
        g["gw_starts"] = 1 + len(again)
        if again:
            fail(f"gw: the gateway went down again at +{again[0] - t0:.1f} s ({g['gw_starts']} starts)")
    for key, there in (("gate_back_at", lambda r: r[2]), ("shaper_back_at", lambda r: r[3] >= nbefore)):
        hit = next((r[0] for r in rows if r[0] >= down and r[1] and there(r)), None)
        if hit is None:
            fail(f"gw: no sample with its {key.split('_')[0]} back")
        else:
            g[f"gw_{key}"] = round(hit - t0, 2)
    after = [r for r in rows if r[0] >= t0]
    for key, there in (("stale", lambda r: not r[1] and r[2] and r[3] >= nbefore),
                       ("unenforced", lambda r: not r[2] and r[3] == 0)):
        hit = [r[0] for r in after if there(r)]
        if hit:
            g[f"gw_{key}_from_at"] = round(hit[0] - t0, 2)
            g[f"gw_{key}_until_at"] = round(hit[-1] - t0, 2)
    return g, rows


def came_back(text: str, pubkey: str | None) -> int | None:
    """what the gateway's log says a payer came back to ("a payer came back to its budget
    peer=<key> remaining=<units>"), for that key; None when there is no such line"""
    if not text or not pubkey:
        return None
    key = pubkey.lower()[-32:]
    found = None
    for m in re.finditer(r"a payer came back to its budget.*?peer=(\S+).*?remaining=(\d+)", text):
        if m.group(1).lower()[-32:] == key:
            found = int(m.group(2))   # the last such line: a payer that reconnects twice comes back twice
    return found


def budgets(rows: list, t0: float, name: str, ip: str, log: str = "") -> dict:
    """what the gateway last knew of a payer before the crash, and first after its restart"""
    r: dict = {}

    def peer(snap) -> dict:
        return next((p for p in (snap or {}).get("peers") or [] if p.get("ip") == ip), None)

    down = next((t for t, up, _, _, _ in rows if t >= t0 and not up), t0)
    b = t = None
    for t, up, _, _, snap in rows:
        if t >= t0:
            break
        if up and peer(snap):
            b = peer(snap)
    a = None
    for t, up, _, _, snap in rows:
        if t >= down and up and peer(snap):
            a, tb = peer(snap), t
            break
    if b is None:
        fail(f"{name}: in no snapshot before the crash ({ip})")
        return r
    r[f"{name}_budget_before"] = b.get("budget")
    r[f"{name}_consumed_before"] = b.get("consumed")
    if a is None:
        fail(f"{name}: in no snapshot after the restart ({ip})")
        return r
    r[f"{name}_peer_back_at"] = round(tb - t0, 2)
    r[f"{name}_budget_after"] = a.get("budget")
    r[f"{name}_consumed_after"] = a.get("consumed")
    kept = came_back(log, b.get("pubkey"))
    if kept is None:
        fail(f"{name}: no \"came back to its budget\" line for its key in the gateway's log")
    else:
        r[f"{name}_came_back_remaining"] = kept
    try:
        r[f"{name}_budget_ratio"] = round(int(a["budget"]) / int(b["budget"]), 3)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        fail(f"{name}: its budget is not a number before ({b.get('budget')}) or after ({a.get('budget')})")
    return r


def main(argv: list[str]) -> int:
    if len(argv) < 5:
        sys.exit(__doc__)
    try:
        t0 = float(argv[3])
    except ValueError:
        sys.exit(f"E4: T0 is not a number: {argv[3]}")
    g, rows = gateway(argv[2], t0)
    window = g.pop("_window", None)
    samples = rx_samples(argv[1])
    out = dict(g)
    for spec in argv[4:]:
        if spec.startswith("log="):
            continue
        pid, cls, ip = spec.split(":")
        out.update(payer(pid, int(cls), samples, t0, window))
        log = next((a[4:] for a in argv[4:] if a.startswith("log=")), "")
        out.update(budgets(rows, t0, pid, ip, Path(log).read_text(errors="replace") if log else ""))
    for k, v in out.items():
        print(f"{k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
