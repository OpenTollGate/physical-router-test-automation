#!/usr/bin/env python3
"""x7-analyze.py O EVENT WANT: what the buyer's interface received per second across the event, and what the gateway had for the payer.
  rx-EVENT.log     "<host clock> <rx_bytes>"            about 5 times a second
  state-EVENT.log  "<host clock> <portal uptime> classes=N known=N allowed=N mark=N direct=N peers=..."   every ~5.5 s
  events-EVENT.txt t0 <event>_begins t1 <event>_returned [t2 start_begins t3 start_returned] tN shaped_again   (host clock)
  gw-EVENT.log     the gateway's log between two marks
An unshaped second shows as a rate above the class rate (WANT B/s); the path does about 80 MB/s."""
import sys
import re
import datetime
O, ev, WANT = sys.argv[1], sys.argv[2], int(sys.argv[3])
MB = 1e6
def hms(t):
    return datetime.datetime.fromtimestamp(t).strftime("%H:%M:%S.%f")[:-5]
tok = open(f"{O}/events-{ev}.txt").read().split()
E = {tok[i]: float(tok[i + 1]) for i in range(0, len(tok) - 1, 2)}
t0 = E["t0"]
rx = []
for line in open(f"{O}/rx-{ev}.log"):
    p = line.split()
    if len(p) == 2:
        try:
            rx.append((float(p[0]), int(p[1])))
        except ValueError:
            pass
print(f"== x7 {ev}: bytes received by the buyer's interface, per second from 6 s before the event (t0 = {hms(t0)}); class rate {WANT/MB:.2f} MB/s; * = above the class rate")
print("   events: " + ", ".join(f"{k} at +{v - t0:.1f} s" for k, v in E.items() if k != "t0") + f"; {len(rx)} samples over {rx[-1][0] - rx[0][0]:.0f} s" if rx else "no samples")
bins = {}
for (ta, ba), (tb, bb) in zip(rx, rx[1:], strict=False):
    if tb <= ta or bb < ba:
        continue
    k = int(tb - t0)
    d = bins.setdefault(k, [0.0, 0.0])
    d[0] += bb - ba
    d[1] += tb - ta
ks = [k for k in sorted(bins) if -6 <= k < max(E.values()) - t0 + 12]
print("   rate in MB/s by second (a sample is filed under the second in which it ended):")
for i in range(0, len(ks), 8):
    cells = []
    for k in ks[i:i + 8]:
        b, s = bins[k]
        r = b / s / MB if s > 0 else 0.0
        cells.append(f"{k:+3d}s {r:5.1f}{'*' if r > 1.25 * WANT / MB else ' '}")
    print("     " + "   ".join(cells))
def between(a, b):
    tot = dt = 0.0
    for (ta, ba), (tb, bb) in zip(rx, rx[1:], strict=False):
        lo, hi = max(ta, a), min(tb, b)
        if hi > lo and tb > ta and bb >= ba:
            f = (hi - lo) / (tb - ta)
            tot += (bb - ba) * f
            dt += hi - lo
    return tot, dt
def win(label, a, b):
    tot, dt = between(a, b)
    print(f"   {label}: {dt:.1f} s, {tot/MB:.0f} MB received = {tot/dt/MB if dt else 0:.1f} MB/s on average "
          f"(the class could have carried {WANT*dt/MB:.0f} MB in that time)")
    return tot, dt
over = sorted(k for k, (b, s) in bins.items() if s > 0.2 and b / s > 1.25 * WANT)
if over:
    top = max(bins[k][0] / bins[k][1] / MB for k in over)
    print(f"   seconds above the class rate: {len(over)}, from {over[0]:+d} s to {over[-1]:+d} s; the highest {top:.1f} MB/s")
else:
    print("   no second above the class rate: the download stayed inside its class")
if ev == "A":
    win("from the restart begins until the class carries the payer again", E["t0"], E["t2"])
else:
    win("the stop command", E["t0"], E["t1"])
    win("the node away (stop returned until the start begins)", E["t1"], E["t2"])
    win("from the start begins until the class carries the payer again", E["t2"], E["t4"])
try:
    st = [l.split() for l in open(f"{O}/state-{ev}.log") if l.strip()]
    print(f"   the gateway's state for the payer ({len(st)} samples, its own commands, read every ~5.5 s):")
    for p in st:
        try:
            t = float(p[0])
        except ValueError:
            continue
        print(f"     {t - t0:+6.1f} s  {' '.join(p[2:])}")
except FileNotFoundError:
    pass
pat = re.compile(r"^(\S+)\s+INFO tollgated: link peer=\S+ shaped=(\d+) demand=(\d+) down=(\d+) up=(\d+)")
link, other = [], []
for line in open(f"{O}/gw-{ev}.log", errors="replace"):
    s = line.replace("[prta-hw0] ", "", 1)
    m = pat.match(s)
    if m:
        link.append((m.group(1)[11:19], int(m.group(2)), int(m.group(5))))
    elif " INFO tollgated: link " not in s:
        other.append(s.strip())
print(f"   gateway log between the marks: {len(link)} link seconds, {len(other)} other lines")
for s in other:
    print("     " + re.sub(r"^\S+T(\d\d:\d\d:\d\d)\.\d+Z\s+", r"\1  ", s)[:230])
if link:
    print("   link seconds (UTC time, shaped in B/s, offered in MB): " + " ".join(f"{t} {sh} {up/MB:.1f}" for t, sh, up in link))
    print(f"   offered per the gateway in those seconds: {sum(u for _, _, u in link)/MB:.0f} MB")
