#!/usr/bin/env bash
# Runs ON ai-legion. T7's soak on T1's rail, with the wire stand-in for the radio buyer: one paying
# session for MINUTES with a continuous download, sampled about every LIGHT s (light: the gateway's
# snapshot) and every HEAVY light samples (heavy: RSS and peak RSS of the three daemons, load, memory,
# the size of the state directory, mint quotes and melts in the gateway's log, classes, sets and filters
# on the portal: that sample is a lease contact).
# Needs a staged rail (tg-v2-hw-t1.sh stage, CLIENT_MODE=ns: lease ARMED, gateway up) and the buyer
# stopped. Nothing here touches the portal beyond the lease's payload directory.
#   tg-v2-hw-t1-soak.sh run [MINUTES]   samples into <run dir>/soak/; stops early on <run dir>/soak/stop
#   tg-v2-hw-t1-soak.sh report          the summary of <run dir>/soak/ (also printed at the end of run)
# Env: MINUTES (150), DEMAND (2500000 B/s), LIGHT (15), HEAVY (4), EVIDENCE (the run dir; default CURRENT)
set -u
SELF=$(readlink -f "${BASH_SOURCE[0]}")
R=/tmp/opencode; W=$R/tg-v2-hw-node.sh; CC=$R/tg-v2-hw-clctl.sh; G=$R/tg-v2-hw-gwctl.sh
GW="${GW:-@@GW@@}"; DEMAND="${DEMAND:-2500000}"; LIGHT="${LIGHT:-15}"; HEAVY="${HEAVY:-4}"
EV="${EVIDENCE:-}"; [ -n "$EV" ] || EV=$(cat "$R/tg-v2-hw/evidence/t1/CURRENT" 2>/dev/null); SD=$EV/soak
say() { echo "$(date +%T) $*"; }
die() { say "$*" >&2; exit 1; }
phase() { bash "$W" "$GW" status 2>/dev/null | awk '/^phase:/{print $2; exit}'; }

# The heavy sample, as a file on the portal (inside the payload: the lease removes it). Processes by
# the path of their executable, never by name.
write_probe() {
  cat > "$SD/soak-probe.sh" <<'EOF'
for p in tollgated merchantd mintd; do
  for d in /proc/[0-9]*; do
    [ "$(readlink "$d/exe" 2>/dev/null)" = "/tmp/tg-v2/$p" ] && echo "$p $(awk '/^VmRSS/{print $2}' "$d/status") $(awk '/^VmHWM/{print $2}' "$d/status")"
  done
done
echo "load $(cut -d' ' -f1 /proc/loadavg) free $(awk '/^MemAvailable/{print $2}' /proc/meminfo) state_kb $(du -sk /tmp/tg-v2/state 2>/dev/null | cut -f1)"
echo "quotes $(grep -c 'mint quote created' /tmp/tg-v2/log/mintd.log 2>/dev/null) melts $(grep -c 'melt finalized' /tmp/tg-v2/log/mintd.log 2>/dev/null) loglines $(cat /tmp/tg-v2/log/*.log 2>/dev/null | wc -l)"
echo "classes $(tc class show dev br-lan | grep -c 'class htb') allowed $(nft list set inet tollgate allowed 2>/dev/null | grep -c '\.') known $(nft list set inet tollgate known 2>/dev/null | grep -c '\.') filters $(tc filter show dev br-lan 2>/dev/null | grep -c 'filter')"
EOF
  local got; got=$(bash "$W" "$GW" run 'cat > /tmp/tg-v2/soak-probe.sh && md5sum /tmp/tg-v2/soak-probe.sh' < "$SD/soak-probe.sh" 2>&1 | cut -d' ' -f1)
  [ "$got" = "$(md5sum "$SD/soak-probe.sh" | cut -d' ' -f1)" ] || die "the probe was not written on the portal: [$got]"
}

FIELDS="elapsed_s,access,phase,shaped_rate,to_payer,from_payer,budget_ms,rss_tollgated,hwm_tollgated,rss_merchantd,hwm_merchantd,rss_mintd,hwm_mintd,load1,memavail_kb,state_kb,quotes,melts,loglines,classes,allowed,known,filters,pull_bytes,pulls,pull_fail,lease_phase"

write_parsers() {
  cat > "$SD/row.py" <<'PYEOF'
import json, re, sys
snap = sys.stdin.read() if sys.argv[1] == "-" else sys.argv[1]
heavy = sys.argv[2]
pull = (sys.argv[3] if len(sys.argv) > 3 else "0 0 0").split()
try:
    peers = json.loads(snap).get("peers") or [{}]
    p = peers[0] if peers else {}
except Exception:
    p = {}
def g(k):
    v = p.get(k)
    return "" if v is None else v
def one(pat):
    m = re.search(pat, heavy)
    return m.group(1) if m else ""
pull += ["0"] * (3 - len(pull))
print(",".join(str(x) for x in [
    g("access"), g("phase"), g("shaped_rate"), g("to_payer"), g("from_payer"), g("budget_expires_in_ms"),
    one(r"tollgated (\d+)"), one(r"tollgated \d+ (\d+)"),
    one(r"merchantd (\d+)"), one(r"merchantd \d+ (\d+)"),
    one(r"mintd (\d+)"), one(r"mintd \d+ (\d+)"),
    one(r"load ([\d.]+)"), one(r"free (\d+)"), one(r"state_kb (\d+)"),
    one(r"quotes (\d+)"), one(r"melts (\d+)"), one(r"loglines (\d+)"),
    one(r"classes (\d+)"), one(r"allowed (\d+)"), one(r"known (\d+)"), one(r"filters (\d+)"),
    pull[0], pull[1], pull[2],
]))
PYEOF
  cat > "$SD/summary.py" <<'PYEOF'
import csv, sys
rows = list(csv.DictReader(open(sys.argv[1])))
if not rows:
    print("no samples"); sys.exit(0)
heavy = ["rss_tollgated", "hwm_tollgated", "rss_merchantd", "hwm_merchantd", "rss_mintd", "hwm_mintd",
         "load1", "memavail_kb", "state_kb", "quotes", "melts", "loglines", "classes", "allowed", "known", "filters"]
last = {}
for r in rows:                                   # forward-fill the once-a-minute fields
    for k in heavy:
        if r[k] == "":
            r[k] = last[k]
        else:
            last[k] = r[k]
            r["_h"] = "1"
def num(r, k):
    try:
        return float(r[k])
    except Exception:
        return 0.0
t = [int(r["elapsed_s"]) for r in rows]
gaps = sorted(b - a for a, b in zip(t, t[1:]))
spacing = gaps[len(gaps) // 2] if gaps else 0
dur = t[-1]
print("samples: %d over %d min %d s, one every ~%d s (%d with the portal-side fields)" % (
    len(rows), dur // 60, dur % 60, spacing, sum(1 for r in rows if r.get("_h"))))
def hist(k):
    h = {}
    for r in rows:
        h[r[k]] = h.get(r[k], 0) + 1
    return ", ".join("%s x%d" % (a, b) for a, b in sorted(h.items(), key=lambda x: -x[1]))
print("access:", hist("access"))
print("session phase:", hist("phase"))
print("shaped_rate:", hist("shaped_rate"))
print("lease phase:", hist("lease_phase"))
want = str(int(int(sys.argv[2]) * 5 / 4))   # the class rate is demand x 1.25 (observed: shaped_rate = reserved_rate)
bad = [r for r in rows if r["access"] != "active" or r["shaped_rate"] != want]
print("samples not carried at %s B/s with access active: %d %s" % (
    want, len(bad), ("(first at " + bad[0]["elapsed_s"] + " s: access=" + bad[0]["access"] + " shaped_rate=" + bad[0]["shaped_rate"] + ")") if bad else ""))
renew = sum(1 for a, b in zip(rows, rows[1:]) if num(b, "budget_ms") > num(a, "budget_ms") + 1000)
print("budget windows seen opening (budget_ms rose between two samples): %d (a lower bound at ~%d s spacing)" % (renew, spacing))
print("budget_ms: min %.0f, max %.0f" % (min(num(r, "budget_ms") for r in rows), max(num(r, "budget_ms") for r in rows)))
hv = [r for r in rows if r.get("_h")]
q0, q1 = num(hv[0], "quotes"), num(hv[-1], "quotes"); m0, m1 = num(hv[0], "melts"), num(hv[-1], "melts")
ht = int(hv[-1]["elapsed_s"]) - int(hv[0]["elapsed_s"])
print("gateway mint log: mint quotes %d -> %d (+%d in %d min: one every ~%.0f s), melts finalized %d -> %d (+%d)" % (
    q0, q1, q1 - q0, ht // 60, (ht / (q1 - q0)) if q1 > q0 else 0, m0, m1, m1 - m0))
for d in ("tollgated", "merchantd", "mintd"):
    v = [num(r, "rss_" + d) for r in hv]; w = [num(r, "hwm_" + d) for r in hv]
    print("RSS %-10s first %d kB, last %d kB, min %d, max %d kB; peak (VmHWM) %d kB" % (d, v[0], v[-1], min(v), max(v), max(w)))
st = [num(r, "state_kb") for r in hv]
print("state directory on the portal: %d kB -> %d kB; gateway log lines %d -> %d" % (
    st[0], st[-1], num(hv[0], "loglines"), num(hv[-1], "loglines")))
print("router load1 max %.2f; MemAvailable first %d kB, min %d kB, last %d kB" % (
    max(num(r, "load1") for r in rows), num(hv[0], "memavail_kb"), min(num(r, "memavail_kb") for r in hv), num(hv[-1], "memavail_kb")))
for k in ("classes", "allowed", "known", "filters"):
    print("%s: %s" % (k, hist(k)))
tb = num(rows[-1], "to_payer") - num(rows[0], "to_payer"); fb = num(rows[-1], "from_payer") - num(rows[0], "from_payer")
pb = num(rows[-1], "pull_bytes") - num(rows[0], "pull_bytes")
print("to_payer +%d B against %d B received by the buyer's downloads between the first and the last sample: ratio %s" % (
    tb, pb, ("%.4f" % (tb / pb)) if pb else "n/a"))
print("from_payer +%d B; pulls: %s, failed: %s" % (fb, rows[-1]["pulls"], rows[-1]["pull_fail"]))
PYEOF
}

pull_totals() { awk '{for(i=1;i<=NF;i++){split($i,a,"="); if(a[1]=="bytes") b+=a[2]; if(a[1]=="http"){n++; if(a[2]!="200") f++}}} END{printf "%d %d %d", b, n, f}' "$SD/pull.log" 2>/dev/null; }

case "${1:-}" in
  run)
    [ -n "$EV" ] && [ -d "$EV" ] || die "no staged run: set EVIDENCE to the run directory of tg-v2-hw-t1.sh stage"
    [ "$(phase)" = ARMED ] || die "the portal's lease is not ARMED (phase $(phase))"
    ! systemctl is-active --quiet tg-v2-buyer.scope 2>/dev/null || die "the wire buyer is running: stop it first ($CC stop)"
    mkdir -p "$SD"; rm -f "$SD/stop" "$SD/pull.log" "$SD/samples.csv"
    write_probe; write_parsers
    say "buyer up, wanting $DEMAND B/s"
    bash "$CC" start "$DEMAND" >/dev/null 2>&1
    bash "$G" wait shaped_rate "$((DEMAND * 5 / 4))" 180; say "purchase: $?"   # the class rate is demand x 1.25
    # The download: back-to-back pulls a little longer than the light interval, until the stop file.
    # A pull that fails is followed by a pause, so a dead gateway cannot spin this loop.
    ( while [ ! -f "$SD/stop" ]; do
        l=$(bash "$CC" pull $((LIGHT + 40)) 2>/dev/null | head -1); echo "$l" >> "$SD/pull.log"
        case "$l" in http=200*) ;; *) sleep 5 ;; esac
      done ) &
    lp=$!
    echo "$FIELDS" > "$SD/samples.csv"
    t0=$SECONDS; i=0
    while [ $(( SECONDS - t0 )) -lt $(( ${2:-$MINUTES} * 60 )) ] && [ ! -f "$SD/stop" ]; do
      sleep "$LIGHT"; i=$((i+1))
      heavy=""
      if [ $(( i % HEAVY )) -eq 1 ]; then heavy=$(TGN_TO=60 bash "$W" "$GW" run 'sh /tmp/tg-v2/soak-probe.sh' 2>&1); fi
      row=$(bash "$G" snapshot 2>/dev/null | python3 "$SD/row.py" - "$heavy" "$(pull_totals)" 2>/dev/null)
      [ -n "$row" ] && echo "$(( SECONDS - t0 )),$row,$(phase)" >> "$SD/samples.csv"
      [ $(( i % 20 )) -eq 0 ] && say "$(( SECONDS - t0 )) s: $(tail -1 "$SD/samples.csv" | cut -c1-150)"
    done
    touch "$SD/stop"; say "stop asked at $(( SECONDS - t0 )) s; the last pull ends by itself"
    sleep 2; wait "$lp" 2>/dev/null
    bash "$G" status > "$SD/gateway-status.txt" 2>&1; bash "$G" nft > "$SD/gateway-nft.txt" 2>&1
    bash "$G" tc > "$SD/gateway-tc.txt" 2>&1; bash "$G" budgets > "$SD/gateway-budgets.txt" 2>&1
    for c in access phase shaped_rate reserved_rate bought_reserved_rate to_payer from_payer budget_expires_in_ms; do printf '%s=%s\n' "$c" "$(bash "$G" peer "$c" 2>/dev/null)"; done > "$SD/peer-end.txt"
    bash "$G" logs 20000 > "$SD/gateway-logs-filtered.txt" 2>&1
    bash "$CC" logs > "$SD/buyer-logs.txt" 2>&1; bash "$CC" status > "$SD/buyer-status.txt" 2>&1
    "$SELF" report
    ;;
  report)
    [ -s "$SD/samples.csv" ] || die "no samples in $SD"
    python3 "$SD/summary.py" "$SD/samples.csv" "${DEMAND}"
    echo "gateway WARN/ERROR lines in the filtered log: $(grep -c -E ' (WARN|ERROR) ' "$SD/gateway-logs-filtered.txt" 2>/dev/null)"; grep -E ' (WARN|ERROR) ' "$SD/gateway-logs-filtered.txt" 2>/dev/null | sed -E 's/^[^ ]+ +//; s/[0-9a-f]{12,}/H/g; s/[0-9]+/N/g' | cut -c1-140 | sort | uniq -c | sort -rn | head -8
    ;;
  *)
    sed -n '2,/^set -u/p' "$SELF" | sed '$d'; exit 2 ;;
esac
