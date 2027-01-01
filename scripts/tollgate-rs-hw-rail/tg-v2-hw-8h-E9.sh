#!/usr/bin/env bash
# BUDGET: 12
# EXPECT: exit 0 — on V4 a fair queue (fq_codel) is the leaf of a payer's class, made by the gateway itself, and what waits behind a download is small again: pings from the controller to the payer through the gateway are under 40 ms at p95 under a 10 MB/s download (plan: ≈ 12 ms; the default leaf in T1's dry-run: 337 ms) and, with the session at the 4,096 B/s floor, at least 2 of 6 answered, p50 under 2 s and none over 4 s (the default leaf: 12.8 s a ping, or none answered) — for the leaf the gateway made and for x5's own graft on top alike (the same leaf twice); then, the payer's node restarting under a download (x7 A), its class carries it again within 60 s, and the old flow's seconds after that are on record against finding 10 (master, T1's dry-run: ≈ 0 for 11 s)
# E9 (plan v2 §6): findings 7 and 10 on V4 (plan v2 §4a: fq_codel as the leaf of a payer's class, made by the
# gateway itself; T1 check 4 on the default leaf: p50 287 ms under a 10 MB/s download, 12.8 s per ping at
# the floor). T1-wire's x5 (tg-v2-hw-t1-x5-leaf.sh) runs unchanged, as a child process, with this experiment's
# directory as its run dir: it wants the wire payer b1's stack stopped, restarts it at DEMAND and pings it from
# the controller through the gateway — idle, under the load, at the floor — under the leaf that is on the
# class (on V4 the gateway's own fq_codel), then under a fq_codel it grafts itself, which it removes again.
# Its ping rows become this experiment's checks, read at T1's dry-run (run-1216-0239, master): the default
# leaf 60 of 60 pings at p95 337 ms under the load and 0 of 6 at the floor; x5's own graft 60 of 60 at p95
# 11.8 ms, and at the floor 3 of 6 at 610 ms — a fair queue keeps its queue short, so the pings wait the
# class's own cadence (one packet every 0.37 s at 4,096 B/s) and every other one is dropped; a check of
# "6 of 6" would fail the fix. Then x7 (tg-v2-hw-t1-x7-restart.sh), event A alone: b1's node restarts 10 s
# into a 45 s download; what the payer's interface received is read from x7's own samples (rx-A.log) for the
# 15 s after the class carried the payer again, and x7's analyzer (tg-v2-hw-x7-analyze.py) for the seconds
# above the class rate. Those numbers go on record: the plan has no expected value for finding 10 on V4
# (here it is measured; the soak on V5, E15, is read against E14's). The money line is the mark pair's.
# Env: HW8_DEMAND (10000000 B/s), HW8_X5_PINGW (60 pings under the load), HW8_X5_WAIT (180 s: what x5 waits
#      for a purchase), HW8_X5_FWAIT (150 s: for the floor), HW8_X7_WAIT (180 s), HW8_P95_MAX_MS (40),
#      HW8_FLOOR_MIN_ANSWERED (2 of 6), HW8_FLOOR_P50_MAX_MS (2000), HW8_FLOOR_MAX_MS (4000),
#      HW8_NEED_VARIANT (V4)
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
HAVE=$(cut -d' ' -f1 "$HW8_EXP/variant.txt" 2>/dev/null)
NEED=${HW8_NEED_VARIANT:-V4}
[ "$HAVE" = "$NEED" ] || hw8_setup_fail "variant ${HAVE:-unknown} — this experiment is read against $NEED (tg-v2-hw-8h.sh swap $NEED first)"
DEMAND=${HW8_DEMAND:-10000000}; PINGW=${HW8_X5_PINGW:-60}
X5WAIT=${HW8_X5_WAIT:-180}; X5FWAIT=${HW8_X5_FWAIT:-150}; X7WAIT=${HW8_X7_WAIT:-180}
P95MAX=${HW8_P95_MAX_MS:-40}; FLOORMIN=${HW8_FLOOR_MIN_ANSWERED:-2}
FLOORP50MAX=${HW8_FLOOR_P50_MAX_MS:-2000}; FLOORMAX=${HW8_FLOOR_MAX_MS:-4000}
X5=$R/tg-v2-hw-t1-x5-leaf.sh; X7=$R/tg-v2-hw-t1-x7-restart.sh; XAN=$R/tg-v2-hw-x7-analyze.py
[ -x "$X5" ] || hw8_setup_fail "$X5 is missing or not executable"
[ -x "$X7" ] || hw8_setup_fail "$X7 is missing or not executable"
[ -x "$XAN" ] || hw8_setup_fail "$XAN is missing or not executable"
hw8_require b1
O5=$HW8_EXP/x5; O7=$HW8_EXP/x7   # x5's and x7's run directories: their files stay with this experiment's evidence
S7=$O7/summary.txt
# shellcheck disable=SC2034,SC2154   # the library's cleanup reads HW8_STARTED
HW8_STARTED[b1]=1   # x5 and x7 restart b1's stack themselves; the cleanup ends it as every experiment does
count() {  # TEXT FILE: the lines with TEXT ('-' when the file is not there)
  local n; n=$(grep -c -- "$1" "$2" 2>/dev/null); case $n in ''|*[!0-9]*) echo - ;; *) echo "$n" ;; esac; }
lat() {  # NAME: one of x5's ping rows, "N p50 p95 max" in ms ('- - - -' when the file is not there)
  local f=$O5/lat-$1.txt
  if [ -s "$f" ]; then tr -s ' \n' '  ' < "$f" | sed 's/^ *//; s/ *$//'; else echo "- - - -"; fi; }
row() {  # NAME → "N P50 P95 MAX": the row with every number that is not one as '-'
  local -a v
  local i out=""
  read -r -a v <<<"$(lat "$1")"
  for i in 0 1 2 3; do case "${v[$i]:-}" in ''|*[!0-9.]*) out="$out -" ;; *) out="$out ${v[$i]}" ;; esac; done
  echo "${out# }"; }
lat_checks() {  # NAME LABEL load|floor: what a ping row has to show — the pings answered, and the latency of its state
  local n p50 p95 mx
  read -r n p50 p95 mx <<<"$(row "$1")"
  hw8_num "x5_${1}_pings_answered" "${n:--}"
  hw8_num "x5_${1}_ping_p50_ms" "${p50:--}" ms
  hw8_num "x5_${1}_ping_p95_ms" "${p95:--}" ms
  hw8_num "x5_${1}_ping_max_ms" "${mx:--}" ms
  if [ "$3" = load ]; then
    hw8_range "$2: pings answered (of $PINGW)" "${n:--}" $(( PINGW - 10 )) "$PINGW"
    hw8_range "$2: p95 (ms; the plan ≈ 12, the default leaf in T1's dry-run 337)" "${p95:--}" 0.1 "$P95MAX"
  else
    hw8_range "$2: pings answered (of 6; x5's own graft on master in T1's dry-run: 3, the default leaf: 0)" "${n:--}" "$FLOORMIN" 6
    hw8_range "$2: p50 (ms; x5's own graft on master in T1's dry-run: 610, the default leaf: 12,800)" "${p50:--}" 0.1 "$FLOORP50MAX"
    hw8_range "$2: the slowest ping (ms; x5's own graft on master in T1's dry-run: 1,108)" "${mx:--}" 0.1 "$FLOORMAX"
  fi
}
x7vals() {  # → BACK GAPMB OVER HIGH LOW RATE N: x7's numbers of event A ('-' where its files have them not)
  python3 -c '
import re, sys
d, v = float(sys.argv[1]) / 1e6, sys.argv[2]   # the demand in MB/s; the directory of x7
tok = {}
try:
    t = open(v + "/events-A.txt").read().split()
    tok = dict(zip(t[0::2], t[1::2]))
except OSError:
    pass
rx = []
try:
    for line in open(v + "/rx-A.log"):   # "<host clock> <rx_bytes>", about 5 times a second
        p = line.split()
        if len(p) == 2:
            try:
                rx.append((float(p[0]), int(p[1])))
            except ValueError:
                pass
except OSError:
    pass
try:
    s = open(v + "/summary.txt").read()
except OSError:
    s = ""
out = ["-"] * 7
if "t0" in tok and "t2" in tok and rx:
    t0, t2 = float(tok["t0"]), float(tok["t2"])   # the restart begins; the class carries the payer again
    tot = 0.0   # received from the restart until the class returned (a sample is cut where a moment falls)
    for (ta, ba), (tb, bb) in zip(rx, rx[1:]):
        lo, hi = max(ta, t0), min(tb, t2)
        if hi > lo and tb > ta and bb >= ba:
            tot += (bb - ba) * (hi - lo) / (tb - ta)
    bins = {}   # the 15 s after the class returned, one bin a second
    for (ta, ba), (tb, bb) in zip(rx, rx[1:]):
        if tb > t2 and tb > ta and bb >= ba and tb - t2 < 15:
            lo = max(ta, t2)
            e = bins.setdefault(int(tb - t2), [0.0, 0.0])
            e[0] += (bb - ba) * (tb - lo) / (tb - ta); e[1] += tb - lo
    win = [b / t / 1e6 for b, t in bins.values() if t >= 0.8]   # MB/s of the seconds sampled for 0.8 s at least
    m = re.search(r"seconds above the class rate: ([0-9]+)", s)
    h = re.search(r"the highest ([0-9.]+) MB/s", s)
    over = "0" if "no second above the class rate" in s else (m.group(1) if m else "-")
    out = [f"{t2 - t0:.1f}", f"{tot / 1e6:.0f}", over, h.group(1) if h else "-",
           str(sum(r < 0.1 * d for r in win)) if win else "-", f"{sum(win) / len(win):.2f}" if win else "-",
           str(len(win))]
print(*out)' "$DEMAND" "$O7" 2>/dev/null; }
XPID=""
xrun() {  # LOG SCRIPT VAR=value…: a T1-wire script in the background — beaten, and stopped on the runner's word (these
  local t0=$SECONDS   # scripts sleep on their own, so a stop would not reach them); XRC is its exit status. Returns 1 when a stop ended it
  XRC=
  local log=$1; shift
  env "${@:2}" bash "$1" > "$log" 2>&1 </dev/null &
  XPID=$!
  while running "$XPID"; do
    hw8_sleep 5 || { killtree -TERM "$XPID"; wait "$XPID" 2>/dev/null; XPID=""; echo "== the child ended by a stop after $(( SECONDS - t0 )) s" >> "$log"; return 1; }
  done
  wait "$XPID"; XRC=$?; XPID=""
  return 0
}
e9_undo() {  # what a killed x5 or x7 leaves: its routes to the payer through the portal (their own traps do this)
  local src a
  src=$(ip route get "$CLIENT" 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')   # the address the pings leave by
  ip route del "$CLIENT/32" via "$GW" dev "$HOSTLEG" 2>/dev/null
  for a in "$CONTROLLER" "${src:-}"; do ip netns exec tg-v2-buyer ip route del "$a/32" via "$GW" 2>/dev/null; done
  hw8_by thaw >/dev/null 2>&1 || true
}
e9_finish() {  # the library's EXIT trap, behind what this experiment must undo first
  local rc=$?
  if [ -n "$XPID" ]; then killtree -KILL "$XPID"; e9_undo; fi
  (exit "$rc"); hw8_finish
}
trap e9_finish EXIT

hw8_begin e9 b1
hw8_by stop b1 >/dev/null 2>&1 || true   # x5 wants the wire payer's stack stopped: it starts the stack itself
hw8_num x5_pings_under_the_load "$PINGW"

# 1. x5: the leaf the gateway made against x5's own fq_codel
t0=$SECONDS
xrun "$HW8_RAW/x5.log" "$X5" "EVIDENCE=$HW8_EXP" "GW=$GW" "DEMAND=$DEMAND" "PINGW=$PINGW" "WAIT=$X5WAIT" "FWAIT=$X5FWAIT" || exit 2
hw8_num x5_seconds $(( SECONDS - t0 )) s
hw8_rc "x5 ran to its end" "$XRC"
[ -s "$O5/summary.txt" ] || hw8_note "x5 wrote no summary: $(tail -n 2 "$HW8_RAW/x5.log" | tr '\n' ' ' | cut -c1-240)"
n=$(grep -cE '^qdisc fq_codel [0-9a-f]+: parent [0-9a-f]+:[0-9a-f]+ ' "$O5/tc-default-before.txt" 2>/dev/null); case $n in ''|*[!0-9]*) n=- ;; esac
hw8_range "$NEED is on the class: fq_codel under the payer's class before x5 changes anything (qdisc; T1 on master: none, the leaf is pfifo)" "$n" 1 999
hw8_num x5_fq_codel_qdiscs_under_classes_before "$n"
g=$(count 'rc=0' "$O5/tc-fq-added.txt")
hw8_range "x5's own graft: fq_codel replaced under the payer's class (classes with rc=0)" "${g:--}" 1 999
read -r n p50 p95 mx <<<"$(row idle)"
hw8_num x5_idle_pings_answered "${n:--}"
hw8_num x5_idle_ping_p50_ms "${p50:--}" ms
hw8_num x5_idle_ping_p95_ms "${p95:--}" ms
lat_checks default-load "under the load, the leaf the gateway made ($NEED: fq_codel)" load
lat_checks fq-load "under the load, x5's own fq_codel on top" load
lat_checks default-floor "at the floor, the leaf the gateway made ($NEED: fq_codel)" floor
lat_checks fq-floor "at the floor, x5's own fq_codel on top" floor
read -r _ _ p95a _ <<<"$(row default-load)"; read -r _ _ p95b _ <<<"$(row fq-load)"
read -r nfa fp50a _ _ <<<"$(row default-floor)"; read -r nfb fp50b _ _ <<<"$(row fq-floor)"
s5=$(cat "$O5/summary.txt" 2>/dev/null)
q=$(sed -n 's/^fq_codel under the class during the fq_codel download: \([0-9]*\) qdisc.*/\1/p' <<<"$s5" | head -n 1); q=${q:--}
d1=$(sed -n 's/^.*gateway seconds at the floor during the downloads: default leaf \([0-9]*\) of [0-9]*, fq_codel leaf [0-9]* of [0-9]*$/\1/p' <<<"$s5" | head -n 1); d1=${d1:--}
d2=$(sed -n 's/^.*gateway seconds at the floor during the downloads: default leaf [0-9]* of [0-9]*, fq_codel leaf \([0-9]*\) of [0-9]*$/\1/p' <<<"$s5" | head -n 1); d2=${d2:--}
left=$(sed -n 's/^leaf removed at the end: \([0-9]*\) fq_codel qdisc left.*/\1/p' <<<"$s5" | head -n 1); left=${left:--}
hw8_num x5_fq_codel_under_the_class_during_its_download "$q" qdisc
hw8_range "x5's graft was on the class during its download (fq_codel qdisc under the class)" "${q:--}" 1 999
hw8_num x5_gateway_seconds_at_the_floor_during_the_load_download_leaf_made_by_the_gateway "$d1" s
hw8_num x5_gateway_seconds_at_the_floor_during_the_load_download_x5_graft "$d2" s
if [ "$d1" != 0 ] || [ "$d2" != 0 ]; then hw8_note "the gateway logged the session at the floor during a load download ($d1 s with its own leaf, $d2 s with x5's graft): finding 6's lapses (V3's to fix) blur the latency of those seconds"; fi
hw8_num x5_fq_codel_qdiscs_left_after_x5_removed_its_own "$left"   # T1 on master: 0 (its del takes every class's leaf; a fresh class gets the gateway's)

# 2. x7, event A: the payer's node restarts 10 s into a 45 s download — the class back, the old flow after it
t0=$SECONDS
xrun "$HW8_RAW/x7.log" "$X7" "EVIDENCE=$HW8_EXP" "GW=$GW" "DEMAND=$DEMAND" "EVENTS=A" "WAIT=$X7WAIT" || exit 2
hw8_num x7_seconds $(( SECONDS - t0 )) s
hw8_rc "x7 (event A) ran to its end" "$XRC"
[ -s "$S7" ] || hw8_note "x7 wrote no summary: $(tail -n 2 "$HW8_RAW/x7.log" | tr '\n' ' ' | cut -c1-240)"
read -r back gapmb over high low rate n7 <<<"$(x7vals)"
back=${back:--}; gapmb=${gapmb:--}; over=${over:--}; high=${high:--}; low=${low:--}; rate=${rate:--}; n7=${n7:--}
hw8_range "x7 A: the class carries the payer again within 60 s of its node's restart beginning (s; T1's dry-run on master: 9.6)" "$back" 0 60
case $n7 in ''|*[!0-9]*) w=short ;; *) if [ "$n7" -ge 10 ]; then w=ok; else w=short; fi ;; esac
hw8_sanity "x7 A: the payer's interface was sampled for 10 of the 15 s after the class returned at least (got ${n7} s)" "$w" ok
[ "$w" = ok ] || hw8_note "x7 A: the samples after the class returned cover ${n7} of 15 s (the class came back late, or the pull ended early)"
case "$low$rate" in ''|*[!0-9.]*) w=missing ;; *) w=ok ;; esac
hw8_sanity "x7 A: the old flow's rate after the class returned is measured (x7's samples of the payer's interface)" "$w" ok
hw8_num x7A_class_back_after_s "$back" s
hw8_num x7A_received_until_the_class_returned_MB "$gapmb" MB   # finding 8's gap (V2's, E7): the class could have carried less
hw8_num x7A_seconds_above_the_class_rate "$over"
hw8_num x7A_highest_rate_above_the_class_MBps "$high" MB/s
hw8_num x7A_old_flow_seconds_under_a_tenth_of_the_demand_in_the_15_s_after "$low" s
hw8_num x7A_rate_in_the_15_s_after_the_class_returned "$rate" MB/s
hw8_num x7A_seconds_sampled_after_the_class_returned "$n7" s
[ "$w" = ok ] || hw8_note "x7 A: nothing to read for the old flow after the class returned (x7's samples: $(wc -l < "$O7/rx-A.log" 2>/dev/null) lines)"
# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="E9 on $HAVE: under the load p95 ${p95a:--} ms with the gateway's leaf, ${p95b:--} ms with x5's graft on top (the plan ≈ 12; the default leaf 337); at the floor ${nfa:--} of 6 pings answered, p50 ${fp50a:--} ms with the gateway's leaf, ${nfb:--} of 6, p50 ${fp50b:--} ms with the graft on top (x5's graft on master in T1's dry-run: 3 of 6, 610 ms); the class back ${back:--} s after the restart began, the old flow under a tenth of the demand for ${low:--} of ${n7:--} s after it (master, T1's dry-run: 9.6 s; ≈ 0 for 11 s)"
hw8_done
