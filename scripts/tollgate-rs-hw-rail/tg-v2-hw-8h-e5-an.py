#!/usr/bin/env python3
"""E5's numbers: what a payer received while its node was away, and what the gateway showed meanwhile.

  tg-v2-hw-8h-e5-an.py TIMES RX_LOG GW_LOG PAYER_IP DEMAND [hold=SECONDS]   one `key=value` per line

TIMES      `key epoch' lines (stop_begin stop_done start_begin start_done shaped); for a payer without the
            5 Hz log (the radio payer) also the counter readings by hand rx_stop_done rx_start_begin, and
            where they were taken rx_held_end rx_late_begin (each with its `_t`); parked cases past the
            park also late_begin (when the second pull started)
RX_LOG     `epoch rx_bytes' at 5 Hz (a wire payer's interface), or `-`
GW_LOG     the gateway's sampler lines (T:<ts>|U:...|S:<snapshot>|C:<class:...;...>|...), or `-`
hold=      up to this many seconds after the stop a parked address must still be shut (118)
The held window is [stop_done, min(start_begin, stop_done + hold)] — for the radio payer, by its readings;
the late window is [late_begin, start_begin]. A number that could not be read is left out, never set to
zero: the experiment's checks fail on it.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def as_int(value: object) -> int | None:
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def read_times(path: Path) -> dict[str, float]:
    """`key value` pairs, one or more per line; a reading that failed (`-`) is left out."""
    out: dict[str, float] = {}
    for line in path.read_text().splitlines():
        words = line.split()
        for key, value in zip(words[::2], words[1::2], strict=False):
            try:
                out[key] = float(value)
            except ValueError:
                pass
    return out


def read_series(path: Path) -> list[tuple[float, int]]:
    out = []
    for line in path.read_text().splitlines():
        key, _, value = line.partition(" ")
        try:
            out.append((float(key), int(value)))
        except ValueError:
            continue  # the header, or a reading that failed
    out.sort()
    return out


def at(series: list[tuple[float, int]], t: float) -> int | None:
    """The counter at t, straight between the samples around it (None when the log does not reach t)."""
    lo = hi = None
    for ts, rx in series:
        if ts <= t:
            lo = (ts, rx)
        if ts >= t:
            hi = (ts, rx)
            break
    if lo is None or hi is None:
        return None
    if hi[0] == lo[0]:
        return lo[1]
    return int(round(lo[1] + (hi[1] - lo[1]) * (t - lo[0]) / (hi[0] - lo[0])))


def per_second(series: list[tuple[float, int]], t0: float, secs: int) -> list[int | None]:
    """Bytes over each whole second after t0; None for a second without a sample."""
    last: dict[int, int] = {}
    for ts, rx in series:
        k = int(ts - t0)
        if 0 <= k < secs:
            last[k] = rx
    out: list[int | None] = []
    prev = at(series, t0)
    for k in range(secs):
        if k not in last or prev is None:
            out.append(None)
            continue
        out.append(last[k] - prev)
        prev = last[k]
    return out


def gateway(path: Path, ip: str) -> list[dict]:
    """One row per sampler line: the time, the payer's fields when it is in the snapshot, the class count."""
    out = []
    for line in path.read_text().splitlines():
        if not line.startswith("T:"):
            continue
        fields = dict(part.split(":", 1) for part in line.split("|") if ":" in part)
        try:
            ts = float(fields["T"])
        except (KeyError, ValueError):
            continue
        row: dict = {"t": ts, "present": False, "classes": len([c for c in fields.get("C", "").split(";") if c.strip()])}
        try:
            snap = json.loads(fields.get("S") or "null")
        except ValueError:
            snap = None
        for peer in (snap or {}).get("peers") or []:
            if peer.get("ip") == ip:
                row.update(present=True, phase=str(peer.get("phase")), shaped=int(peer.get("shaped_rate") or 0),
                           consumed=int(peer.get("consumed") or 0), budget=int(peer.get("budget") or 0))
        out.append(row)
    return out


def around(rows: list[dict], t: float, after: bool) -> dict | None:
    """The last sample up to t, or the first from t."""
    got = None
    for row in rows:
        if after:
            if row["t"] >= t:
                return row
        elif row["t"] <= t:
            got = row
    return got


def show(name: str, row: dict | None) -> None:
    if row is None:
        return
    print(f"{name}_phase={row.get('phase')}")
    if row["present"]:
        print(f"{name}_consumed={row['consumed']}")
        print(f"{name}_budget={row['budget']}")
        print(f"{name}_shaped={row['shaped']}")


def main(argv: list[str]) -> int:
    if len(argv) < 6 or any(not a.startswith("hold=") for a in argv[6:]):
        sys.exit(__doc__)
    hold = 118.0
    for arg in argv[6:]:
        hold = float(arg[5:])
    tm = read_times(Path(argv[1]))
    series = read_series(Path(argv[2])) if argv[2] != "-" else []
    rows = gateway(Path(argv[3]), argv[4]) if argv[3] != "-" else []
    demand = float(argv[5])
    for key in ("stop_begin", "stop_done", "start_begin", "start_done"):
        if key not in tm:
            sys.exit(f"e5-an: times has no {key}")
    print(f"stop_cmd_s={tm['stop_done'] - tm['stop_begin']:.1f}")
    print(f"start_cmd_s={tm['start_done'] - tm['start_begin']:.1f}")
    away = tm["start_begin"] - tm["stop_done"]
    print(f"away_s={away:.1f}")
    if series:
        rx0, rx1 = at(series, tm["stop_done"]), at(series, tm["start_begin"])
        span = away
    else:   # two readings by hand: the seconds between them are what they cover
        rx0, rx1 = as_int(tm.get("rx_stop_done")), as_int(tm.get("rx_start_begin"))
        span = max(tm.get("rx_start_begin_t", tm["start_begin"]) - tm.get("rx_stop_done_t", tm["stop_done"]), 0.1)
    h0 = h1 = l0 = None
    held = 0.0
    if rx0 is not None and rx1 is not None:
        print(f"rx_away_B={rx1 - rx0}")
        print(f"rate_away_Bps={(rx1 - rx0) / span:.0f}")
        print(f"rate_away_over_demand={(rx1 - rx0) / span / demand:.2f}")
        held_end = as_int(tm.get("rx_held_end"))
        if series:
            end = min(tm["start_begin"], tm["stop_done"] + hold)
            h0, h1, held = at(series, tm["stop_done"]), at(series, end), max(end - tm["stop_done"], 0.0)
        elif held_end is not None:
            h0, h1, held = rx0, held_end, max(tm.get("rx_held_end_t", tm["stop_done"]) - tm.get("rx_stop_done_t", tm["stop_done"]), 0.1)
        else:
            h0, h1, held = rx0, rx1, span
        if h0 is not None and h1 is not None:
            print(f"rx_held_B={h1 - h0}")
            print(f"held_s={held:.1f}")
        if "late_begin" in tm and tm["late_begin"] < tm["start_begin"]:
            if series:
                l0, lspan = at(series, tm["late_begin"]), away - (tm["late_begin"] - tm["stop_done"])
            else:
                l0, lspan = as_int(tm.get("rx_late_begin")), max(tm.get("rx_start_begin_t", tm["start_begin"]) - tm.get("rx_late_begin_t", tm["late_begin"]), 0.1)
            if l0 is not None:
                print(f"rx_late_B={rx1 - l0}")
                print(f"late_s={lspan:.1f}")
                print(f"rate_late_over_demand={(rx1 - l0) / lspan / demand:.2f}")
    if "shaped" in tm:
        back = tm["shaped"] - tm["start_done"]
        print(f"back_in_shape_s={back:.1f}")
    if series and "shaped" in tm:
        loose = per_second(series, tm["start_done"], 60)
        hot = [b for b in loose[: max(1, int(back) + 1)] if b is not None and b > 1.5 * demand]
        print(f"unshaped_after_s={len(hot)}")
        peak = [b for b in loose[:15] if b is not None]
        if peak:
            print(f"first15_max_Bps={max(peak)}")
        stalled = 0
        for b in per_second(series, tm["shaped"], 45):
            if b is None or b >= 0.3 * demand:
                break
            stalled += 1
        print(f"stall_after_class_s={stalled}")
    if series and h0 is not None and h1 is not None and held >= 1:   # from which second after the stop the flow stands still
        secs = per_second(series, tm["stop_done"], int(held))
        for k, _ in enumerate(secs):
            if all(o is None or o < 0.05 * demand for o in secs[k:]):
                print(f"still_from_s={k}")
                break
    if rows:
        mid = [r for r in rows if tm["stop_done"] <= r["t"] < tm["start_begin"]]
        print(f"gw_away_samples={len(mid)}")
        print(f"gw_away_absent={sum(1 for r in mid if not r['present'] or r.get('phase') != 'up')}")
        print(f"gw_away_shaped={sum(1 for r in mid if r['present'] and r.get('shaped', 0) > 0)}")
        print(f"gw_away_classes_max={max((r['classes'] for r in mid), default=0)}")
        show("gw_pre", around(rows, tm["stop_done"], False))
        show("gw_ret", around(rows, tm["start_done"], True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
