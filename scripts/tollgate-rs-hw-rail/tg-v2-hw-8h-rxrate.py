#!/usr/bin/env python3
"""Per-column rates of a receive-counter log (what hw8_rxlog_start writes).

  tg-v2-hw-8h-rxrate.py RX_LOG [FROM TO]     `<name>_bytes=N` and `<name>_Bps=N` per column

The first line names the columns (`# ... of: b1 b2 b3`); a column without a name is `col<N>`. Samples
outside [FROM, TO] (epoch seconds) are left out. A column's span runs between its own first and last
numeric readings, so a column that stopped being read does not shorten the others'.
"""
from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 4):
        sys.exit(__doc__)
    lo = float(argv[2]) if len(argv) == 4 else float("-inf")
    hi = float(argv[3]) if len(argv) == 4 else float("inf")
    names: list[str] = []
    first: dict[int, tuple[float, int]] = {}
    last: dict[int, tuple[float, int]] = {}
    for line in Path(argv[1]).read_text().splitlines():
        if line.startswith("#"):
            if " of: " in line:
                names = line.split(" of: ", 1)[1].split()
            continue
        parts = line.split()
        try:
            t = float(parts[0])
        except (IndexError, ValueError):
            continue
        if not lo <= t <= hi:
            continue
        for i, value in enumerate(parts[1:], start=1):
            try:
                rx = int(value)
            except ValueError:
                continue  # a reading that failed
            first.setdefault(i, (t, rx))
            last[i] = (t, rx)
    for i in sorted(first):
        name = names[i - 1] if i <= len(names) else f"col{i}"
        t0, r0 = first[i]
        t1, r1 = last[i]
        print(f"{name}_bytes={r1 - r0}")
        print(f"{name}_Bps={(r1 - r0) / (t1 - t0):.0f}" if t1 > t0 else f"{name}_Bps=")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
