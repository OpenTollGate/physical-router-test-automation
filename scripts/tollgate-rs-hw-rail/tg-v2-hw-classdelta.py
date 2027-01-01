#!/usr/bin/env python3
"""classdelta.py BEFORE AFTER: what the HTB classes on br-lan sent between two `tc -s class show` dumps.

`Sent` is what the class dequeued (delivered to the wire); the gateway's nft counter sits before the
qdisc and also counts what the class queued or dropped.  The two together are the offered/delivered pair."""
import re
import sys


def parse(path):
    out, cur = {}, None
    for line in open(path, errors="replace"):
        m = re.match(r"\s*class htb (\S+) ", line)
        if m:
            cur = m.group(1)
            r = re.search(r" rate (\S+) ceil", line)
            out[cur] = {"rate": r.group(1) if r else "?", "sent": 0, "pkt": 0, "dropped": 0, "backlog": 0, "backlogp": 0}
            continue
        if cur is None:
            continue
        s = line.strip()
        m = re.match(r"Sent (\d+) bytes (\d+) pkt \(dropped (\d+)", s)
        if m:
            out[cur].update(sent=int(m.group(1)), pkt=int(m.group(2)), dropped=int(m.group(3)))
            continue
        m = re.match(r"backlog (\d+)b (\d+)p", s)
        if m:
            out[cur].update(backlog=int(m.group(1)), backlogp=int(m.group(2)))
    return out


def main(a_path, b_path):
    """Per class: what it sent between the two dumps. Returns (lines, {class: sent bytes})."""
    a, b = parse(a_path), parse(b_path)
    both, sent, lines = sorted(set(a) & set(b)), {}, []
    for c in sorted(set(a) | set(b)):
        if c not in both:
            lines.append(f"class {c}: only in the {'after' if c in b else 'before'} dump (the buyer restarted in between)")
            continue
        d, e = b[c], a[c]
        sent[c] = d["sent"] - e["sent"]
        lines.append(f"class {c} ({d['rate']}): sent {sent[c]} bytes in {d['pkt'] - e['pkt']} packets since the first dump, "
                     f"dropped {d['dropped'] - e['dropped']}; backlog now {d['backlog']}b {d['backlogp']}p")
    if not a or not b:
        lines.append(f"classes: before {sorted(a)} after {sorted(b)}")
    return lines, sent


if __name__ == "__main__":
    for _line in main(sys.argv[1], sys.argv[2])[0]:
        print(_line)
