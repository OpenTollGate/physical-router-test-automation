#!/usr/bin/env python3
"""x6: on which side of a purchase does a budget end first, and by how much?

  bsample                    a buyer snapshot on stdin -> one line for the budget log
  report O TAG SECS WANT [LEAD WINDOW_MS]
                             what the files of one x6 set say (O = the x6 output directory; TAG names the
                             files: the lead, or LEADw<window in s> for a set with another window)

x6 samples both ends of one purchase at 5 Hz: the payer's own count of its budget (host clock) and the
gateway's (portal uptime).  On either side a renewal shows as the expiry jumping forward by a window.
The gateway charges what is OFFERED to it (a counter before the queue), the payer counts what is
DELIVERED to it; the difference is why the gateway's budget can end before the payer's."""
import datetime
import importlib.util
import json
import os
import re
import statistics
import sys

LINK = re.compile(r"^(\S+)\s+INFO tollgated: link peer=\S+ shaped=(\d+) demand=(\d+) down=(\d+) up=(\d+)")


def med(xs):
    return statistics.median(xs) if xs else float("nan")


def spread(xs, nd=2):
    if not xs:
        return "none"
    xs = sorted(xs)
    return "n=%d min %.*f median %.*f max %.*f" % (len(xs), nd, xs[0], nd, med(xs), nd, xs[-1])


def cet(sec):
    return datetime.datetime.fromtimestamp(sec, datetime.timezone(datetime.timedelta(hours=1))).strftime("%H:%M:%S.%f")[:-3]


def bsample():
    """bought_expires_in_ms bought_budget access phase demand bought_reserved_rate; `none` without a peer."""
    try:
        peers = json.load(sys.stdin).get("peers") or []
        if not peers:
            print("none")
            return
        p = peers[0]
        print(" ".join(str(p.get(k) or 0) for k in ("bought_expires_in_ms", "bought_budget", "access", "phase", "demand", "bought_reserved_rate")))
    except Exception:
        print("none")


def buyer_side(path):
    """[t0, h, exp, budget, access, phase]: h is the middle of the bracket around the snapshot."""
    rows, none, bad = [], 0, 0
    for ln in open(path, errors="replace"):
        f = ln.split()
        try:
            t0, t1 = float(f[0]), float(f[1])
        except (ValueError, IndexError):
            continue
        if len(f) < 3 or f[2] == "none":
            none += 1
            continue
        try:
            rows.append([t0, (t0 + t1) / 2, int(f[2]), int(f[3]), f[4], f[5]])
        except (ValueError, IndexError):
            bad += 1
    return rows, none, bad


def gateway_side(path):
    """Samples on the portal's uptime axis; `cross` lines bracket the boot offset (wall clock minus uptime)."""
    samples, crosses, bad, none = [], [], 0, 0
    for ln in open(path, errors="replace"):
        if ln.startswith("cross "):
            f = ln.split()
            try:
                crosses.append((float(f[1]), int(f[2]), float(f[3])))
            except (ValueError, IndexError):
                bad += 1
            continue
        f = ln.split(None, 2)
        if len(f) < 3:
            continue
        try:
            u1, u2 = float(f[0]), float(f[1])
        except ValueError:
            bad += 1
            continue
        if f[2].strip() == "none":
            none += 1
            continue
        try:
            peers = json.loads(f[2]).get("peers") or []
            q = peers[0]
        except Exception:
            bad += 1
            continue
        def g(k, peer=q):
            return peer.get(k) or 0
        samples.append(dict(t=(u1 + u2) / 2, e=g("budget_expires_in_ms"), b=g("budget"), s=g("shaped_rate"), acc=q.get("access"),
                            ph=q.get("phase"), c=g("consumed"), z=g("authorized"), tp=g("to_payer"), r=g("reserved_rate"),
                            rb=(q.get("reported_balance") or {}).get("expires_in_ms")))
    return samples, crosses, bad, none


def windows(samples):
    """One window per budget: a new one starts where the expiry or the authorization jumps."""
    wins, cur = [], [samples[0]]
    for s in samples[1:]:
        if s["e"] > cur[-1]["e"] + 5000 or s["z"] > cur[-1]["z"]:
            wins.append(cur)
            cur = [s]
        else:
            cur.append(s)
    wins.append(cur)
    return wins


def word(p, key):
    for w in p:
        if w.startswith(key + "="):
            return float(w.split("=", 1)[1])
    return 0.0


def report(o, tag, secs, want, lead=None, win=None):
    lead = int(lead if lead is not None else tag)
    secs, want = int(secs), int(want)
    title = f"renew_lead_ms {lead}" + (f", window_ms {int(win)}" if win else "")
    out = []
    P = out.append

    pulls = [ln.split() for ln in open(f"{o}/pull-{tag}.log", errors="replace") if ln.strip()]
    ok = [p for p in pulls if p and p[0] == "http=200"]
    bsum = sum(word(p, "bytes") for p in ok)
    tsum = sum(word(p, "time") for p in ok)

    rows, none, bad = buyer_side(f"{o}/budget-{tag}.log")
    dl = [h + e / 1000.0 for _, h, e, _, _, _ in rows]
    ren = [i for i in range(1, len(rows)) if dl[i] - dl[i - 1] > 5.0]
    margins = [rows[i - 1][2] for i in ren]
    intervals = [dl[ren[k]] - dl[ren[k - 1]] for k in range(1, len(ren))]
    zeros = [r for r in rows if r[2] == 0 and r[5] == "established"]
    acc = {}
    for r in rows:
        acc[r[4]] = acc.get(r[4], 0) + 1

    samples, crosses, gbad, gnone = gateway_side(f"{o}/gw-{tag}.log")
    lo = max((d - u2 for _, d, u2 in crosses), default=float("nan"))
    hi = min((d - u1 for u1, d, _ in crosses), default=float("nan"))
    off = (lo + hi) / 2
    wins = windows(samples) if samples else []
    gw_deadl = [med([s["t"] + s["e"] / 1000.0 for s in w if s["e"] > 0]) for w in wins[1:] if any(s["e"] > 0 for s in w)]
    table, early, spare, lapse, floor_seen = [], [], [], 0, 0.0
    grants, charges, offereds, floor_rows = [], [], [], 0
    t_rens = {}      # window k -> when the gateway had the renewal applied (uptime axis)
    for k in range(1, len(wins) - 1):
        w = wins[k]
        pos = [s for s in w if s["e"] > 0]
        prev = [s for s in wins[k - 1] if s["e"] > 0]
        if len(pos) < 2 or not prev:
            continue
        last, pl, nxt = pos[-1], prev[-1], wins[k + 1][0]
        zero = [s for s in w if s["e"] == 0 and s["ph"] == "established"]
        g = med([s["t"] + s["e"] / 1000.0 for s in pos])
        rate = (pos[-1]["c"] - pos[-2]["c"]) / (pos[-1]["t"] - pos[-2]["t"]) if pos[-1]["t"] > pos[-2]["t"] else 0.0
        t_ren = (w[-1]["t"] + nxt["t"]) / 2          # the renewal was applied between these two samples
        if zero:
            t_zero = (last["t"] + zero[0]["t"]) / 2
            note = "at the floor for %.2f s" % (t_ren - t_zero)
            floor_seen += t_ren - t_zero
        else:
            t_zero = last["t"] + (last["b"] / rate if rate > 0 else 0)
            note = "no sample at the floor"
        grant, charge, offered = last["z"] - pl["z"], last["c"] - pl["c"], last["tp"] - pl["tp"]
        elapsed = last["t"] - pl["t"]
        e, h = g - t_zero, t_zero - t_ren
        early.append(e)
        spare.append(h)
        t_rens[k] = t_ren
        grants.append(grant / 1e6)
        charges.append(charge / 1e6)
        offereds.append(offered / 1e6)
        if h < 0:
            lapse += 1
        if zero:
            floor_rows += 1
        table.append("%3d  granted %6.2f MB  charged %6.2f MB  offered %6.2f MB in %5.2f s (%.2f MB/s offered, %.2f charged)  "
                     "budget ended %5.2f s before its deadline  next budget %6.2f s %s  %s"
                     % (k, grant / 1e6, charge / 1e6, offered / 1e6, elapsed, offered / elapsed / 1e6 if elapsed else 0,
                        charge / elapsed / 1e6 if elapsed else 0, e, abs(h), "before the end" if h >= 0 else "after the end", note))
    with open(f"{o}/windows-{tag}.txt", "w") as fh:
        fh.write(f"x6 set {title}: one line per gateway budget window (5 Hz samples, portal uptime axis; "
                 f"reserved {want} B/s; the first and the last window of the set are left out)\n")
        fh.write("\n".join(table) + "\n")

    shaped = [s["s"] for s in samples]
    links, floor, step, slow, offered, excess, deficit = 0, 0, 0, 0, 0, 0, 0
    floor_at = []
    for ln in open(f"{o}/link-{tag}.log", errors="replace"):
        m = LINK.match(ln.split("] ", 1)[-1])
        if not m:
            continue
        links += 1
        s, up = int(m.group(2)), int(m.group(5))
        if s == 4096:
            floor += 1
            floor_at.append(m.group(1)[11:19])
        elif s != want:
            step += 1
        elif up < want / 2:
            slow += 1
        offered += up
        excess += max(0, up - want)
        deficit += max(0, want - up)

    sent, dropped = 0, 0
    a, b = f"{o}/class-{tag}-start.txt", f"{o}/class-{tag}-end.txt"
    if os.path.exists(a) and os.path.exists(b):
        spec = importlib.util.spec_from_file_location("classdelta", os.path.join(os.path.dirname(os.path.abspath(__file__)), "tg-v2-hw-classdelta.py"))
        cd = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cd)
        ca, cb = cd.parse(a), cd.parse(b)
        for c in set(ca) & set(cb):
            sent += cb[c]["sent"] - ca[c]["sent"]
            dropped += cb[c]["dropped"] - ca[c]["dropped"]
    marks = {}      # marks-LEAD.txt: "t0 <host epoch> c0 <gateway counter> m0 <log line>", then the same with 1
    if os.path.exists(f"{o}/marks-{tag}.txt"):
        for ln in open(f"{o}/marks-{tag}.txt"):
            f = ln.split()
            marks.update(dict(zip(f[0::2], f[1::2], strict=False)))
    both = "t0" in marks and "t1" in marks
    span = float(marks["t1"]) - float(marks["t0"]) if both else float("nan")
    dtp = int(marks["c1"]) - int(marks["c0"]) if both else 0

    P(f"== x6 set: {title}, {secs} s at {want} B/s reserved ({want * 8 / 1e6:.1f} Mbit/s)  ({cet(rows[0][1])} .. {cet(rows[-1][1])} CET)" if rows else f"== x6 set: {title}")
    P(f"pulls: {len(ok)} of {len(pulls)} answered http=200; received {bsum / 1e6:.1f} MB in {tsum:.0f} s of download = {bsum / tsum / 1e6 if tsum else 0:.2f} MB/s"
      + ("; other answers: " + " ".join(" ".join(p) for p in pulls if p not in ok)[:160] if len(pulls) > len(ok) else ""))
    P(f"the payer's own count (host clock, {len(rows)} samples" + (f", {none} without a peer, {bad} unreadable" if none or bad else "") + f"): "
      f"{len(ren)} renewals; {spread([rows[i - 1][2] / 1000.0 for i in ren], 3)} s of budget left when one came in; "
      f"renewals {spread(intervals, 2)} s apart; access " + ", ".join(f"{k} x{v}" for k, v in sorted(acc.items()))
      + (f"; {len(zeros)} samples with NO budget ({len(zeros) / 5:.1f} s at 5 Hz)" if zeros else "; never without a budget"))
    P(f"the gateway's count (portal uptime, {len(samples)} samples" + (f", {gnone} unanswered, {gbad} unreadable" if gnone or gbad else "") + "): "
      f"shaped 4096 in {sum(1 for s in shaped if s == 4096)} samples, {want} in {sum(1 for s in shaped if s == want)}; "
      + (f"{len(crosses)} brackets of the boot offset: {lo:.3f} .. {hi:.3f}" if crosses else "no bracket of the boot offset"))
    if early:
        P(f"   budget windows measured: {len(early)} (of {len(wins)}; the first and the last are cut by the set); granted {med(grants):.2f} MB each, "
          f"charged {med(charges):.2f} MB, offered {med(offereds):.2f} MB ({sum(offereds) / sum(charges) * 100 if sum(charges) else 0:.1f}% of what was charged)")
        P(f"   the gateway's budget ended {spread(early, 2)} s before its own deadline: it charges what is offered, more than the reserved rate")
        P(f"   the next budget came in with {spread([x for x in spare if x >= 0], 2)} s to spare; {lapse} of {len(spare)} windows ran out before it came "
          f"(the floor seen in {floor_rows} of them, {floor_seen:.1f} s at 5 Hz)")
    if ren and len(gw_deadl) == len(ren) and crosses:
        diffs = [dl[i] - (g + off) for i, g in zip(ren, gw_deadl, strict=False)]
        P(f"one purchase, two clocks: the payer's deadline is {med(diffs) * 1000:+.0f} ms from the gateway's on the wall clock "
          f"(min {min(diffs) * 1000:+.0f}, max {max(diffs) * 1000:+.0f}; = the message's transit time plus any wall-clock difference between host and portal)")
        delta = [(t_rens[k] + off) - (dl[ren[k - 1]] - lead / 1000.0) for k in sorted(t_rens) if k - 1 < len(ren)]
        if delta:
            P(f"the gateway had the renewal applied {spread([x * 1000 for x in delta], 0)} ms after the payer's earliest moment "
              f"(its deadline minus the lead; the payer checks every 100 ms, the samples are 200 ms apart)")
    elif ren:
        P(f"renewals seen: {len(ren)} on the payer's side, {len(gw_deadl)} on the gateway's")
    P(f"gateway link log, {links} seconds: at the floor {floor}" + (f" ({' '.join(floor_at[:12])}{' …' if len(floor_at) > 12 else ''} UTC)" if floor_at else "")
      + f", step-down shaped {step}, slow (under half the reserved rate) {slow}; offered {offered / 1e6:.1f} MB, {excess / 1e6:.1f} MB over the reserved rate, "
      f"{deficit / 1e6:.1f} MB under; reserved rate x time = {links * want / 1e6:.1f} MB")
    P(f"offered, delivered, received: the gateway's counter {dtp / 1e6:.1f} MB in {span:.0f} s = {dtp / span / 1e6 if span > 0 else 0:.2f} MB/s; "
      f"the class dequeued {sent / 1e6:.1f} MB (dropped {dropped}) = {sent / span / 1e6 if span > 0 else 0:.2f} MB/s; "
      f"the downloads got {bsum / 1e6:.1f} MB at {bsum / tsum / 1e6 if tsum else 0:.2f} MB/s (the pulls run up to a minute past the marks)")
    if early:
        P(f"=> {title}: the budget ends {med(early):.2f} s early on the gateway (median); a lead of {lead / 1000:.1f} s leaves "
          f"{lead / 1000 - med(early):+.2f} s; lapses in {lapse} of {len(spare)} windows, the floor in {floor} of {links} logged seconds")
    return out


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "bsample":
        bsample()
    elif len(sys.argv) in (6, 7, 8) and sys.argv[1] == "report":
        for _l in report(*sys.argv[2:8]):
            print(_l)
    else:
        sys.stderr.write(__doc__)
        sys.exit(2)
