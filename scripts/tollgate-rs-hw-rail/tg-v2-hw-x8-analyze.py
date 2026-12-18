#!/usr/bin/env python3
"""x8 analyzer: did the budget a payer left behind survive its node's restart?

Usage: x8-analyze.py <x8 dir> <event> [<t0 epoch>] (default: from events-<event>.txt)
Reads snap-<event>.log (one snapshot per line: "<uptime> <json>"), before-<event>.txt / after-<event>.txt
("<host epoch> <uptime> <json>" -> host clock against the gateway's uptime), gw-<event>.log.
Prints the samples from 3 s before the restart and a verdict.
"""
import re
import sys

d, ev = sys.argv[1], sys.argv[2]
t0 = float(sys.argv[3]) if len(sys.argv) > 3 else float(open('%s/events-%s.txt' % (d, ev)).read().split()[1])
KEYS = ("shaped_rate", "access", "phase", "authorized", "consumed", "budget", "budget_expires_in_ms", "to_payer")


def field(text, key):
    m = re.search(r'"%s":("?)([^",}]*)' % key, text)
    return None if m is None else m.group(2)


def peer(text):
    """The first peer's fields, or None when the gateway lists no peer."""
    i = text.find('"peers":[')
    if i < 0:
        return None
    j = text.find('{', i)
    if j < 0 or text.find(']', i) < j:
        return None
    depth, end = 0, j
    for end in range(j, len(text)):
        depth += text[end] == '{'
        depth -= text[end] == '}'
        if depth == 0:
            break
    body = text[j:end + 1]
    return {k: field(body, k) for k in KEYS} or None


def rows(path, with_epoch=False):
    """(uptime, peer fields, line) per snapshot; the host epoch, when the line starts with one, is the 4th item."""
    out = []
    for line in open(path, errors='replace'):
        parts = line.split(' ', 2 if with_epoch else 1)
        try:
            uptime = float(parts[1 if with_epoch else 0])
        except (IndexError, ValueError):
            continue
        out.append((uptime, peer(line), line, float(parts[0]) if with_epoch else None))
    return out


samples = rows('%s/snap-%s.log' % (d, ev))
align = rows('%s/after-%s.txt' % (d, ev), True)
if not samples or not align:
    sys.exit('x8 %s: no samples (%d) or no alignment point (%d)' % (ev, len(samples), len(align)))
offset = align[0][3] - align[0][0]  # host epoch = uptime + offset
log = open('%s/gw-%s.log' % (d, ev), errors='replace').read()
came = re.findall(r'^\[?\S*\]?\s*(\S+)\s+INFO \S+: a payer came back to its budget.*?remaining=(\d+)', log, re.M)
dropped = re.findall(r'^\[?\S*\]?\s*(\S+)\s+INFO \S+: dropping peer', log, re.M)
burns = re.findall(r'^\[?\S*\]?\s*(\S+)\s+INFO \S+: burned what a channel paid.*?amount=(\d+)', log, re.M)
link = re.findall(r'^\[?\S*\]?\s*(\S+)\s+INFO \S+: link .*?shaped=(\d+) demand=\d+ down=(\d+) up=(\d+)', log, re.M)
R = int(came[0][1]) if came else None

print('event %s: restart begins at t=0; the gateway logged: dropping peer %s; came back %s; burned %s' % (
    ev, [t[11:23] for t in dropped] or 'never',
    ['%s remaining=%s' % (t[11:23], r) for t, r in came] or 'never', [a for _, a in burns]))
if link:
    print('  link lines (gateway clock, UTC): first %s shaped=%s up=%s; shaped values seen: %s' % (
        link[0][0][11:23], link[0][1], link[0][3], sorted({l[1] for l in link}, key=int)))
print('  t (s)  shaped     access     phase        authorized     consumed       budget  expires  to_payer')
first_after = None
shown = False
for uptime, p, _, _ in samples:
    t = uptime + offset - t0
    if t < -3:
        continue
    shown = True
    if p is None:
        print('%+7.2f  (the gateway lists no peer)' % t)
        continue
    print('%+7.2f  %-9s  %-9s  %-11s  %12s  %12s  %12s  %7s  %10s' % (
        t, p['shaped_rate'], p['access'], p['phase'], p['authorized'], p['consumed'], p['budget'],
        p['budget_expires_in_ms'], p['to_payer']))
    if t > 0 and first_after is None and p['authorized'] is not None:
        first_after = (t, p)
if not shown:
    sys.exit('x8 %s: no sample within the window (offset %.1f, t0 %.1f)' % (ev, offset, t0))

for name in ('before', 'after'):
    r = rows('%s/%s-%s.txt' % (d, name, ev), True)
    if r and r[1 - 1][1]:
        print('%s the restart (t=%+.1f): authorized %s consumed %s budget %s access %s to_payer %s' % (
            name.capitalize(), r[0][0] + offset - t0, r[0][1]['authorized'], r[0][1]['consumed'], r[0][1]['budget'],
            r[0][1]['access'], r[0][1]['to_payer']))

if R is None:
    print('VERDICT %s: no "came back to its budget" line -> the gateway kept no budget for the payer; nothing to wipe.' % ev)
    sys.exit(0)
after = [(u + offset - t0, q) for u, q, _, _ in samples if q and u + offset - t0 > 0]
held = [(t, q) for t, q in after if q['authorized'] == str(R)]
if not held:
    print('VERDICT %s: no sample caught the %d the payer came back to (the next top-up came faster than the sampling).' % (ev, R))
    if after:
        t, q = after[0]
        print('  first sample after the restart (t=%+.2f): authorized %s consumed %s budget %s' % (
            t, q['authorized'], q['consumed'], q['budget']))
    sys.exit(0)
t, p = held[0]
cons = [int(q['consumed']) for _, q in held]
first, hist = cons[-1], int(p['to_payer'] or 0)
print('VERDICT %s: the payer came back to %d; %d sample(s) show that budget before the next top-up (t=%+.2f .. t=%+.2f):' % (
    ev, R, len(held), t, held[-1][0]))
print('  first: authorized %s consumed %s budget %s access %s shaped %s; consumed over those samples %d .. %d; the to_payer counter stood at %d' % (
    p['authorized'], p['consumed'], p['budget'], p['access'], p['shaped_rate'], min(cons), max(cons), hist))
if first == 0:
    v = 'KEPT: nothing was drawn at the reconnect (the counter held nothing)'
elif hist and first >= hist:
    v = 'DRAWN: the counter\'s whole history (%d of %d kept, %.1f %%) was charged to the kept budget at its first reading' % (
        hist, R, 100.0 * hist / R)
else:
    v = 'DRAWN IN FULL: %d of %d kept (%.1f %%)' % (first, R, 100.0 * first / R)
print('  -> ' + v)
top = [(t2, q) for t2, q in after if t2 > held[-1][0] and q['authorized'] != str(R)]
if top:
    t2, q = top[0]
    line = '  the top-up after the reconnect landed at t=%+.2f: authorized %s, budget %s (the window is 30 s)' % (
        t2, q['authorized'], q['budget'])
    floor = [(t3, q3) for t3, q3 in top if q3['shaped_rate'] == '4096' or q3['budget'] == '0']
    if floor:
        line += '; it ran out at t=%+.2f, %.1f s later -> the floor until the next purchase' % (floor[0][0], floor[0][0] - t2)
    else:
        line += '; still carrying at t=%+.2f' % top[-1][0]
    print(line)
