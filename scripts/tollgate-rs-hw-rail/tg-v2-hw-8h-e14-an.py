#!/usr/bin/env python3
"""E14's numbers (E15 reads the same files): a soak, payer by payer.

  tg-v2-hw-8h-e14-an.py RAW PEERS T0 T1      one `key=value` per line

RAW    the experiment's raw directory: gw-soak.log (the gateway's sampler, a sample every 10 s),
       gw-link.log (the gateway's tollgated log: one `link` line per peer and second; `-` when the
       portal gave none — the lapse numbers are left out then), heavy.log (the heavy samples),
       mesh.log (the portal's echoes to the radio payer), meshpeers-begin.txt and meshpeers-end.txt
       (the portal's mesh stations), pull-<payer>.log (one line per download of that payer)
PEERS  the payers file (name pubkey ip mode)
T0 T1  the soak's window on the controller's clock: the instants of its begin and its end mark

Per payer: samples, access_active_share (of every sample of the window: one without the payer is one
with its access not active), at_reserved_share (of the samples that show it), floor_samples,
budget_windows (a lower bound: the sampler sees a window only when two of its samples fall in different
ones), budget_ms_max, reserved_rate, to_payer_B and counter_B (what they ran up to from sample to
sample: a counter that starts over while the payer was away is not read as a decrease); from the link
log link_seconds, lapses, lapses_per_min, lapse_len_median_s, lapse_len_max_s, floor_s, floor_share
(per cent of the link seconds), floor_s_not_a_lapse, offered_share (per cent of reserved x time — a payer
that pauses counts its pauses), nothing_offered_s, surplus_MB, surplus_s (seconds of budget) and
surplus_ms_per_s; away_s when the experiment kept the payer away by plan (raw/away.txt, a `payer from
to` line per event: those seconds are left to the event's own checks and taken from the duty's
denominator); from its pull log pulls, pull_failed, received_B, pull_s, rate_Bps, rate_over_class,
pull_rate_over_class_min and pull_rate_over_class_median (pull by pull), duty (its download seconds
over the seconds it was there), away_in_pulls_s and counter_over_received when it received more than
a megabyte. A pull line's end= (the controller's clock) places its download in time: the seconds it
spent inside an away event are not download seconds, and a download that straddles an event is no
reading of the class's rate.
A lapse is what the 12-16 census called one — a maximal run of logged seconds shaped below the
reserved rate that touches the floor (4096 B/s) — within a flow: a run a flow ends with is none. A
download's last second is logged at the floor (the rate the gateway holds once nothing is waited
for), and so are the seconds a payer is away for: on the 12-16 wire soak 23 of the census's 162 were
of that kind. The gateway meters at the nft forward
hook, before the qdisc: what it counts in a second may exceed the reserved rate — that excess is the
surplus. The gateway: gw_heavy_samples, gw_rss_<daemon>_first_kB, _last_kB and _growth_kB, gw_load1_max,
gw_memavail_min_kB, gw_quotes_first and _last, gw_melts_first and _last. The portal's echoes to the
radio payer: mesh_blocks, mesh_answered_min, mesh_loss_blocks, mesh_p50_median_ms, mesh_p95_median_ms,
mesh_p95_max_ms; its mesh station (the first of the dump): mesh_stations, r_mesh_tx_MB,
r_mesh_tx_retries_per_MB, r_mesh_tx_failed, r_mesh_signal_dbm.
A number that could not be read is left out, never set to zero: the experiment's checks fail on it.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

FLOOR = 4096  # B/s: the gateway's shaping floor
MB = 1_000_000
_LINK = re.compile(r"^(\S+)\s+INFO tollgated: link peer=([0-9a-f]+)\.\. shaped=(\d+) demand=(\d+) down=(\d+) up=(\d+)")
_PULL = re.compile(r"^http=(\d+) bytes=(\d+) speed_Bps=([\d.]*) time=([\d.]*)")
_END = re.compile(r"(?:^| )end=(\d+)")  # a pull line's end=, when it has one: the controller's clock
_PROC = re.compile(r"^proc (\S+) pid=\d+ rss_kB=(\d+) hwm_kB=(\d+) fds=(\d+) threads=(\d+)")
_LOAD = re.compile(r"^load ([\d.]+) ([\d.]+) ([\d.]+) memavail_kB (\d+)")
_MINTLOG = re.compile(r"^log tollgated lines (\d+) warn (\d+) error (\d+) quotes (\d+) melts (\d+)")


def lib():
    """The rail's library, beside this file (its name has dashes: not an import)."""
    spec = importlib.util.spec_from_file_location("hw8_lib", Path(__file__).with_name("tg-v2-hw-8h-lib.py"))
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def read(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def as_int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def as_float(value: object) -> float | None:
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    return float(s[n // 2]) if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def lapses(ts: list[float], shaped: list[int], ups: list[int], want: int) -> tuple[list[tuple[int, int]], int]:
    """(first second, length) of every lapse, and the seconds at the floor in the runs that are none.

    A run of logged seconds shaped below the reserved rate (consecutive ones: more than 2 s apart is a
    gap, a payer away) that touches the floor is a lapse without the seconds of nothing offered that may
    lead it, when the next logged second offered something — the flow went on. A run the flow ends with
    (the download complete, the payer gone, a gap) or that nothing offered leads waits for nothing: its
    floor seconds are counted apart.
    """
    found: list[tuple[int, int]] = []
    flow_end = 0
    i = 0
    n = len(shaped)
    while i < n:
        if shaped[i] >= want:
            i += 1
            continue
        j = i + 1
        while j < n and shaped[j] < want and ts[j] - ts[j - 1] <= 2:
            j += 1
        if any(s <= FLOOR for s in shaped[i:j]):
            k = i
            while k < j and ups[k] == 0:
                k += 1
            if k < j and j < n and ts[j] - ts[j - 1] <= 2 and ups[j] > 0:
                found.append((k, j - k))
            else:
                flow_end += sum(1 for s in shaped[i:j] if s <= FLOOR)
        i = j
    return found, flow_end


def ran_up(samples: list[tuple[float, dict]], key: str) -> int | None:
    """What a counter of the gateway's samples ran up to from sample to sample; None when fewer than two
    samples in a row show it. A counter that starts over while the payer was away is not a decrease."""
    total = 0
    prev: int | None = None
    seen = False
    for _t, s in samples:
        v = as_int(s.get(key))
        if v is None:
            prev = None
            continue
        if prev is not None:
            seen = True
            if v >= prev:
                total += v - prev
        prev = v
    return total if seen else None


def sampler_numbers(out: dict[str, object], raw: Path, L, names: dict[str, str], table: list[tuple], t0: float, t1: float) -> dict[str, int]:
    """The gateway's samples in the window, payer by payer; back: each payer's reserved rate."""
    samples: list[tuple[float, dict]] = []
    for line in read(raw / "gw-soak.log").splitlines():
        if not line.startswith("T:"):
            continue
        row = L.parse_sample_line(line)
        t = as_float(row.get("t")) if row else None
        if t is not None and t0 <= t <= t1:
            samples.append((t, L.sample_series(row, names)))
    ns = len(samples)
    out["samples"] = ns
    if samples:
        out["samples_span_s"] = round(samples[-1][0] - samples[0][0], 1)
    want: dict[str, int] = {}
    for name, pub, _ip, _mode in table:
        rows = [s for _t, s in samples if f"{name}.access" in s]
        if not rows:
            continue

        def col(field: str, key: str = name, rs: list = rows) -> list:
            return [s.get(f"{key}.{field}") for s in rs]

        common = Counter(str(v) for v in col("reserved_rate") if v is not None).most_common(1)
        if common:
            w = as_int(common[0][0])
            if w is not None:
                want[name] = w
                out[f"{name}_reserved_rate"] = w
        n = len(rows)
        active = sum(1 for v in col("access") if v == "active")
        out[f"{name}_access_active_share"] = f"{active / ns:.4f}"  # a sample without the payer: not active
        if name in want:
            at = sum(1 for v in col("shaped_rate") if as_int(v) == want[name])
            out[f"{name}_at_reserved_share"] = f"{at / n:.4f}"
        out[f"{name}_floor_samples"] = sum(1 for v in col("shaped_rate") if (x := as_int(v)) is not None and x <= FLOOR)
        ms = [as_int(v) for v in col("budget_ms")]
        windows = sum(1 for a, b in zip(ms, ms[1:], strict=False) if a is not None and b is not None and b > a + 1000)
        out[f"{name}_budget_windows"] = windows
        known = [x for x in ms if x is not None]
        if known:
            out[f"{name}_budget_ms_max"] = max(known)
        moved = ran_up(samples, f"{name}.to_payer")
        if moved is not None:
            out[f"{name}_to_payer_B"] = moved
        moved = ran_up(samples, f"counter.d{L.tag(pub)}")
        if moved is not None:
            out[f"{name}_counter_B"] = moved
    return want


def link_numbers(out: dict[str, object], raw: Path, table: list[tuple], want: dict[str, int], t0: float, t1: float) -> None:
    """The gateway's own account, one line per peer and second: the lapses, the floor, the surplus."""
    rows: dict[str, list[tuple[float, int, int]]] = {}
    for line in read(raw / "gw-link.log").splitlines():
        m = _LINK.match(line.replace("[prta-hw0] ", "", 1))
        if not m:
            continue
        who = next((name for name, pub, _ip, _mode in table if pub.startswith(m.group(2))), None)
        if who is None:
            continue
        try:
            t = datetime.fromisoformat(m.group(1).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if t0 <= t <= t1:
            rows.setdefault(who, []).append((t, int(m.group(3)), int(m.group(6))))
    for name, points in rows.items():
        points.sort()
        ts, shaped, ups = [p[0] for p in points], [p[1] for p in points], [p[2] for p in points]
        n = len(points)
        rate = want.get(name)
        if rate is None:  # no sample named the reserved rate: the rate the class was shaped at, mostly
            rate = Counter(shaped).most_common(1)[0][0]
        found, flow_end = lapses(ts, shaped, ups, rate)
        lens = [length for _first, length in found]
        out[f"{name}_link_seconds"] = n
        out[f"{name}_floor_s"] = sum(lens)
        out[f"{name}_floor_share"] = f"{100 * sum(lens) / n:.3f}"
        out[f"{name}_floor_s_not_a_lapse"] = flow_end
        out[f"{name}_offered_share"] = f"{100 * sum(ups) / (rate * n):.2f}"
        out[f"{name}_nothing_offered_s"] = sum(1 for u in ups if u == 0)
        surplus = sum(max(0, u - rate) for u in ups)
        out[f"{name}_surplus_MB"] = round(surplus / MB, 2)
        out[f"{name}_surplus_s"] = round(surplus / rate, 2)
        out[f"{name}_surplus_ms_per_s"] = round(1000 * surplus / rate / n, 2)
        out[f"{name}_lapses"] = len(found)
        out[f"{name}_lapses_per_min"] = round(len(found) / (n / 60), 2)
        if lens:
            out[f"{name}_lapse_len_median_s"] = median([float(x) for x in lens])
            out[f"{name}_lapse_len_max_s"] = max(lens)


def away_intervals(raw: Path, t0: float, t1: float) -> dict[str, list[tuple[float, float]]]:
    """The stretches of the window each payer was away by plan (E15's events; raw/away.txt: `payer from
    to`, the controller's clock, to the instant its class was back)."""
    out: dict[str, list[tuple[float, float]]] = {}
    for line in read(raw / "away.txt").splitlines():
        parts = line.split()
        if len(parts) != 3:
            continue
        a, b = as_float(parts[1]), as_float(parts[2])
        if a is not None and b is not None and b > a:
            out.setdefault(parts[0], []).append((max(a, t0), min(b, t1)))
    return out


def away_seconds(raw: Path, t0: float, t1: float) -> dict[str, int]:
    """The seconds of the window each payer was away by plan, each event rounded as it is logged: those
    seconds are left to the event's own checks and taken from the duty's denominator."""
    out: dict[str, int] = {}
    for name, parts in away_intervals(raw, t0, t1).items():
        secs = sum(round(b - a) for a, b in parts)
        if secs > 0:
            out[name] = secs
    return out


def pull_numbers(out: dict[str, object], raw: Path, table: list[tuple], want: dict[str, int], t0: float, t1: float) -> None:
    """What each payer's own downloads received, against the class and the gateway's counter. A pull
    line's end= places its download in time (the controller's clock, a moment after the download): the
    seconds it spent inside an away event are not download seconds, and it is no reading of the class's
    rate — on the wire the stand-in goes on delivering through the event, on the air the download stalls."""
    spans, away = away_intervals(raw, t0, t1), away_seconds(raw, t0, t1)
    for name, _pub, _ip, _mode in table:
        pulls = []
        for line in read(raw / f"pull-{name}.log").splitlines():
            m = _PULL.match(line)
            if m:
                end = _END.search(line)
                pulls.append((int(m.group(1)), int(m.group(2)), as_float(m.group(4)), as_float(end.group(1)) if end else None))
        if not pulls:
            continue
        whole = [p for p in pulls if p[0] == 200 and p[2]]
        out[f"{name}_pulls"] = len(pulls)
        out[f"{name}_pull_failed"] = len(pulls) - len(whole)
        inside = []  # per whole download: its seconds inside the payer's away events (None: no end= to tell)
        for _code, _bytes, secs, end in whole:
            if end is None:
                inside.append(None)
                continue
            start = end - secs
            inside.append(sum(max(0.0, min(end, b) - max(start, a)) for a, b in spans.get(name, [])))
        clean = [p for p, secs in zip(whole, inside, strict=True) if secs is None or secs < 1]
        received = sum(p[1] for p in whole)
        seconds = sum(p[2] for p in whole)
        held = sum(secs for secs in inside if secs)
        out[f"{name}_received_B"] = received
        out[f"{name}_pull_s"] = round(seconds, 1)
        if name in away:
            out[f"{name}_away_s"] = away[name]
        if held >= 0.5:
            out[f"{name}_away_in_pulls_s"] = round(held, 1)
        out[f"{name}_duty"] = f"{(seconds - held) / max(t1 - t0 - away.get(name, 0), 1):.4f}"
        clean_s = sum(p[2] for p in clean)
        rate = sum(p[1] for p in clean) / clean_s if clean_s else None
        if rate is not None:
            out[f"{name}_rate_Bps"] = int(rate)
            if name in want and want[name]:
                out[f"{name}_rate_over_class"] = f"{rate / want[name]:.4f}"
                each = sorted(p[1] / p[2] / want[name] for p in clean if p[2] >= 5)
                if each:
                    out[f"{name}_pull_rate_over_class_min"] = f"{each[0]:.4f}"
                    out[f"{name}_pull_rate_over_class_median"] = f"{median(each):.4f}"
        counter = as_int(out.get(f"{name}_counter_B"))
        if counter is not None and received > MB:
            out[f"{name}_counter_over_received"] = f"{counter / received:.4f}"


def heavy_numbers(out: dict[str, object], raw: Path) -> None:
    """The heavy samples of the gateway: the daemons' RSS first and last, the load, the mint's work."""
    rss: dict[str, list[int]] = {}
    loads: list[float] = []
    mem: list[int] = []
    quotes: list[int] = []
    melts: list[int] = []
    sample: dict[str, int] = {}  # a sample's first process of each daemon: on the stand-ins a payer's daemon of the same name follows

    def keep() -> None:
        for daemon, value in sample.items():
            rss.setdefault(daemon, []).append(value)

    for line in read(raw / "heavy.log").splitlines():
        if line.startswith("== "):
            keep()
            sample = {}
        elif m := _PROC.match(line):
            sample.setdefault(m.group(1).rsplit("/", 1)[-1], int(m.group(2)))  # the daemon's name, wherever it runs from
        elif m := _LOAD.match(line):
            loads.append(float(m.group(1)))
            mem.append(int(m.group(4)))
        elif m := _MINTLOG.match(line):
            quotes.append(int(m.group(4)))
            melts.append(int(m.group(5)))
    keep()
    out["gw_heavy_samples"] = max(len(v) for v in rss.values()) if rss else 0
    for daemon, values in sorted(rss.items()):
        out[f"gw_rss_{daemon}_first_kB"] = values[0]
        out[f"gw_rss_{daemon}_last_kB"] = values[-1]
        out[f"gw_rss_{daemon}_growth_kB"] = values[-1] - values[0]
    if loads:
        out["gw_load1_max"] = max(loads)
    if mem:
        out["gw_memavail_min_kB"] = min(mem)
    if quotes:
        out["gw_quotes_first"], out["gw_quotes_last"] = quotes[0], quotes[-1]
    if melts:
        out["gw_melts_first"], out["gw_melts_last"] = melts[0], melts[-1]


def mesh_numbers(out: dict[str, object], raw: Path, L, t0: float, t1: float) -> None:
    """The portal's echoes to the radio payer (D4) and the mesh station it answered by."""
    p50: list[float] = []
    p95: list[float] = []
    answered: list[int] = []
    loss_blocks = 0
    blocks = 0
    for label, sent, recv, _loss, a, b, _top in L.meshping(read(raw / "mesh.log")):
        first = label.split()[0] if label.split() else ""
        if not first.isdigit() or not (t0 <= int(first) <= t1):
            continue
        blocks += 1
        answered.append(recv)
        loss_blocks += recv < sent
        if a == a and b == b:  # not nan: a block with no reply has no latency
            p50.append(a)
            p95.append(b)
    out["mesh_blocks"] = blocks
    if blocks:
        out["mesh_answered_min"] = min(answered)
        out["mesh_loss_blocks"] = loss_blocks
    if p95:
        out["mesh_p50_median_ms"] = round(median(p50) or 0, 3)
        out["mesh_p95_median_ms"] = round(median(p95) or 0, 3)
        out["mesh_p95_max_ms"] = round(max(p95), 3)
    begin = L.meshpeers(read(raw / "meshpeers-begin.txt"))
    end = L.meshpeers(read(raw / "meshpeers-end.txt"))
    if end:
        out["mesh_stations"] = len(end)
        tx = end[0][2] - begin[0][2] if begin else None
        retries = end[0][3] - begin[0][3] if begin else None
        failed = end[0][4] - begin[0][4] if begin else None
        if tx is not None and tx > 0:
            out["r_mesh_tx_MB"] = round(tx / MB, 2)
            if retries is not None:
                out["r_mesh_tx_retries_per_MB"] = round(retries / (tx / MB), 1)
            if failed is not None:
                out["r_mesh_tx_failed"] = failed
        if end[0][5]:
            out["r_mesh_signal_dbm"] = end[0][5]


def main(argv: list[str]) -> int:
    if len(argv) != 5:
        sys.exit(__doc__)
    raw, L = Path(argv[1]), lib()
    table = L.peer_table(argv[2])
    t0, t1 = float(argv[3]), float(argv[4])
    out: dict[str, object] = {}
    names = {pub: name for name, pub, _ip, _mode in table}
    want = sampler_numbers(out, raw, L, names, table, t0, t1)
    link_numbers(out, raw, table, want, t0, t1)
    pull_numbers(out, raw, table, want, t0, t1)
    heavy_numbers(out, raw)
    mesh_numbers(out, raw, L, t0, t1)
    for key, value in out.items():
        print(f"{key}={value}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
