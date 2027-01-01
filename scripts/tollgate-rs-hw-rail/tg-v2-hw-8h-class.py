#!/usr/bin/env python3
"""One payer's HTB class over a gateway sampler log (what hw8_gwsample_start writes).

  tg-v2-hw-8h-class.py GW_LOG PAYER_IP      `class_rate=`, `class_samples=`, `class_bytes=`, `class_pkts=`,
                                            `class_dropped=` — the counts are what they moved between the
                                            first and the last sample in which the payer has that class

The payer's class is the sampler's C: entry whose rate is the payer's shaped_rate in the same line
(`C:<class>:<rate_bps>:<ceil_bps>:<bytes>:<pkts>:<dropped>:<backlog_b>;...`). A payer without a class in
every sample prints nothing: the experiment's checks fail on the missing number.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        sys.exit(__doc__)
    first = last = None
    samples = 0
    rate = 0
    for line in Path(argv[1]).read_text().splitlines():
        if not line.startswith("T:"):
            continue
        fields = dict(part.split(":", 1) for part in line.split("|") if ":" in part)
        try:
            snap = json.loads(fields.get("S") or "null")
        except ValueError:
            snap = None
        peer = next((p for p in (snap or {}).get("peers") or [] if p.get("ip") == argv[2]), None)
        if not peer:
            continue
        rate = int(peer.get("shaped_rate") or 0)
        if rate <= 0:
            continue
        total = [0, 0, 0]
        hit = False
        for entry in (fields.get("C") or "").split(";"):
            f = entry.split(":")
            if len(f) >= 7 and f[1].isdigit() and int(f[1]) == rate:
                hit = True
                for i in range(3):
                    total[i] += int(f[3 + i])
        if not hit:
            continue
        samples += 1
        if first is None:
            first = total
        last = total
    if first is None:
        return 0
    print(f"class_rate={rate}")
    print(f"class_samples={samples}")
    for i, name in enumerate(("class_bytes", "class_pkts", "class_dropped")):
        print(f"{name}={last[i] - first[i]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
