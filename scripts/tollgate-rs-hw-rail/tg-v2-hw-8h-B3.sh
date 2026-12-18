#!/usr/bin/env bash
# BUDGET: 15
# EXPECT: exit 0 — idle, the radio payer answers in a few ms on both paths; under a download at the plan's rate (20 MB/s, or 80 % of B0's capacity when that is lower) the echoes that stand in the payer's class on the gateway wait tens to hundreds of ms at p95 behind the pfifo leaf (V0), and on V5 (fq_codel) at most half of that and under 100 ms; the portal's own echoes to the payer — never in a class, the radio's queue only — say how much of finding 7 is the gateway's; the payer's class is back after the swap, and the run ends with the gateway on V5
# B3 (plan v2 §6): findings 7 and 10 on the radio payer. On the wire a download's pings waited behind a
# pfifo leaf (T1: p50 287 ms; x5: p95 337 ms); on a radio the queue below the gateway may be the bigger
# one. Two paths are sounded at once — N samples of 20 echoes each, idle and under the load on the start
# variant (V0) and on the swapped one (V5; one swap in between):
#   class — the origin station's echoes to the payer (`ip netns exec tg-v2-origin ping`): the gateway
#            forwards them, marks them and queues them in the payer's class — the leaf acts here;
#   mesh  — the portal's own echoes (hw8_meshping): made on the gateway, never in a class — the radio's
#            queue and the air.
# Under V0 the difference between the two is the gateway's share of the latency; the ratio V5 ÷ V0 on the
# class path says whether a fair queue matters on the radio. The demand is the plan's: 20 MB/s, or 80 %
# of B0's capacity when that is lower (B0's numbers, unless HW8_B3_DEMAND says otherwise); the class is
# the demand × 5/4. Each loaded state: a mark pair of its own (its money line), the gateway sampler (the
# class's rate and drops), the node's TcpRetransSegs ÷ OutSegs. Finding 10 is on record only (how long the
# class took to come back after the swap).
# Env: HW8_B3_DEMAND (B/s), HW8_B3_SAMPLES (5), HW8_B3_SWAP (v5), HW8_B3_IDLE_P95_MAX_MS (30),
#      HW8_B3_V0_MIN_MS (10), HW8_B3_V5_MAX_MS (100), HW8_B3_V5_MAX_RATIO (0.5), HW8_RWAIT (120),
#      HW8_NEED_VARIANT (V0)
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
HAVE=$(cut -d' ' -f1 "$HW8_EXP/variant.txt" 2>/dev/null)
NEED=${HW8_NEED_VARIANT:-V0}
[ "$HAVE" = "$NEED" ] || hw8_setup_fail "variant ${HAVE:-unknown} — this experiment starts on $NEED (tg-v2-hw-8h.sh swap $NEED first)"
SWAP=${HW8_B3_SWAP:-v5}; SWAPT=V${SWAP#v}; SWADIR=$HW/bin-arm-$SWAP
[ -x "$SWADIR/tollgated" ] || hw8_setup_fail "$SWADIR/tollgated is missing: the variant of the swap (HW8_B3_SWAP=$SWAP) is not staged"
[ -x "$R/tg-v2-hw-8h.sh" ] || hw8_setup_fail "$R/tg-v2-hw-8h.sh is missing: the swap is the runner's"
[ -f "$R/tg-v2-hw-8h-class.py" ] || hw8_setup_fail "$R/tg-v2-hw-8h-class.py is missing"
ONS=tg-v2-origin   # the origin station (tg-v2-hw-stations.sh): its way to a payer is through the gateway
[ -e "/run/netns/$ONS" ] || hw8_setup_fail "station: origin ($ONS) is down (tg-v2-hw-stations.sh up brings the stations; the runner does so before every experiment)"
hw8_require r
N=${HW8_B3_SAMPLES:-5}; EACH=58
IDLEMAX=${HW8_B3_IDLE_P95_MAX_MS:-30}; V0MIN=${HW8_B3_V0_MIN_MS:-10}; V5MAX=${HW8_B3_V5_MAX_MS:-100}
RATIO=${HW8_B3_V5_MAX_RATIO:-0.5}
LOADS=$(( N * 45 + 60 ))   # a loaded state's pull runs until its samples are taken; this bounds it
b0cap() { sed -n 's/^num capacity_Bps=\([0-9]*\).*/\1/p' "$HW8_RUN"/*b0*/numbers.txt 2>/dev/null | tail -n 1; }
CAP=""; DEMAND=${HW8_B3_DEMAND:-}
if [ -z "$DEMAND" ]; then
  CAP=$(b0cap); DEMAND=20000000
  case $CAP in ''|*[!0-9]*) CAP="" ;; *) [ "$CAP" -gt 0 ] && [ $(( CAP * 4 / 5 )) -lt "$DEMAND" ] && DEMAND=$(( CAP * 4 / 5 )) ;; esac
  DEMAND=$(( DEMAND / 4 * 4 ))   # whole quarters: the class, the demand x 5/4, is a whole number of bytes
fi
CLASS=$(( DEMAND * 5 / 4 ))
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
over() {  # VALUE BASE → their ratio, '' when either is not a number (a radio number may carry a dot)
  case "${1:-x}${2:-x}" in *[!0-9.]*) echo '' ;; *) python3 -c 'import sys; b = float(sys.argv[2]); print(f"{float(sys.argv[1]) / b:.4f}" if b else "")' "$1" "$2" ;; esac
}
nn() { hw8_num "$1" "${2:--}" ${3:+"$3"}; }   # a number of the digest, `-` when there is none
cnt() {  # out|retrans → one counter of the radio payer's /proc/net/snmp, as its sampler's `cnt` prints them
  local l
  l=$(rnc cnt </dev/null 2>/dev/null) || return 1
  awk -v k="$1" '{ for (i = 1; i < NF; i++) if ($i ~ /^T:[0-9]+$/) { if (k == "out") print substr($i, 3); else print $(i + 1); exit } }' <<<"$l"
}
pullsum() {  # the bytes and the seconds of one background pull's log
  awk '{ for (i = 1; i <= NF; i++) { if ($i ~ /^bytes=/) { sub(/^bytes=/, "", $i); b += $i } if ($i ~ /^time=/) { sub(/^time=/, "", $i); t += $i } } } END { printf "%d %.2f\n", b, t }' "$1" 2>/dev/null
}
pline() {  # the parser's line → "received p50 p95 max" in ms ('-' where there is no number)
  awk '{ for (i = 1; i < NF; i++) { if ($i == "received") r = $(i + 1); else if ($i == "p50") a = $(i + 1); else if ($i == "p95") b = $(i + 1); else if ($i == "max") c = $(i + 1) }
         if (r !~ /^[0-9]+$/) r = "-"; if (a !~ /^[0-9.]+$/) a = "-"; if (b !~ /^[0-9.]+$/) b = "-"; if (c !~ /^[0-9.]+$/) c = "-"
         print r, a, b, c }' <<<"${1:-}"
}
num() { grep -E '^[0-9]+([.][0-9]+)?$'; }   # the numbers of a column
sumc() { num < <(cut -d' ' -f"$2" "$1" 2>/dev/null) | awk '{ s += $1 } END { if (NR) printf "%d\n", s; else print "-" }'; }
agg() {  # FILE COLUMN: the median of a column's numbers
  sort -g < <(cut -d' ' -f"$2" "$1" 2>/dev/null | num) | awk '{ a[NR] = $1 } END { if (!NR) print "-"; else if (NR % 2) print a[(NR + 1) / 2]; else printf "%.6g\n", (a[NR / 2] + a[NR / 2 + 1]) / 2 }'
}
high() {  # FILE COLUMN: the largest of a column's numbers
  sort -g < <(cut -d' ' -f"$2" "$1" 2>/dev/null | num) | tail -n 1
}
declare -A V=()
CLASSRC=1 PULL=""
state() {  # NAME: N samples, each 20 echoes on both paths at once → raw/lat-class-NAME.txt, raw/lat-mesh-NAME.txt (a line per sample)
  local s=$1 i m c
  : > "$HW8_RAW/lat-class-$s.txt"; : > "$HW8_RAW/lat-mesh-$s.txt"
  for i in $(seq 1 "$N"); do
    # shellcheck disable=SC2153   # RADIO is the library's: the radio payer's address
    { echo "B:$(date +%s) $s-$i"; ip netns exec "$ONS" ping -c 20 -i 1 -W 2 -w 25 "$RADIO" 2>&1; } >> "$HW8_RAW/cping.log" 2>&1 &
    # shellcheck disable=SC2034,SC2154   # the library's HW8_JOBS (an associative array there) ends the job by its key
    HW8_JOBS[classping]=$!
    m=$(hw8_meshping "$s-$i"); pline "$m" >> "$HW8_RAW/lat-mesh-$s.txt"
    hw8_waitjob classping 30
    c=$(py meshping "$HW8_RAW/cping.log" --last 1); pline "$c" >> "$HW8_RAW/lat-class-$s.txt"
    hw8_note "$s-$i: through the class: $c — the portal's own: $m"
  done
}
rows() {  # NAME: a state's numbers, both paths (in V[...] too: answered, p50, p95 and max per path)
  local s=$1 p a b c d
  for p in class mesh; do
    a=$(sumc "$HW8_RAW/lat-$p-$s.txt" 1); b=$(agg "$HW8_RAW/lat-$p-$s.txt" 2)
    c=$(agg "$HW8_RAW/lat-$p-$s.txt" 3); d=$(high "$HW8_RAW/lat-$p-$s.txt" 3)
    V[${p}_answered]=$a; V[${p}_p50]=$b; V[${p}_p95]=$c; V[${p}_max]=$d
    nn "${s}_${p}_echoes_answered" "$a" "of $(( N * 20 ))"
    nn "${s}_${p}_p50_median_ms" "$b"; nn "${s}_${p}_p95_median_ms" "$c"; nn "${s}_${p}_p95_highest_ms" "$d"
  done
}
load() {  # NAME: the download on, N samples, the download off — a mark pair around it all; NAME's numbers in V[...]
  local s=$1 o0 o1 t0 t1
  V=(); CLASSRC=0
  HW8_MARK_WALLET=1 hw8_begin "$s-a" r
  o0=$(cnt out); t0=$(cnt retrans)
  hw8_pullbg "$s" r "$LOADS" "$EACH"
  hw8_sleep 8 || exit 2
  hw8_gwsample_start "$s" 1 5 >/dev/null
  state "$s"
  hw8_gwsample_stop "$s" >/dev/null
  touch "$(hw8_stopfile "pull:$s")"; hw8_waitjob "pull:$s" $(( EACH + 25 ))   # the download in flight ends by itself
  PULL=$(tail -n 1 "$HW8_RAW/pull-$s.out" 2>/dev/null)
  o1=$(cnt out); t1=$(cnt retrans)
  HW8_MARK_WALLET=1 hw8_end "$s-b" r
  py money --peers "$PEERS" "$HW8_MARKS/$s-a" "$HW8_MARKS/$s-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$s.txt" 2>&1 </dev/null
  python3 "$R/tg-v2-hw-8h-class.py" "$HW8_RAW/gw-$s.log" "$RADIO" > "$HW8_RAW/class-$s.txt" 2>&1 || hw8_anomaly "$s: the class parser did not run"
  read -r 'V[pull_bytes]' 'V[pull_time]' _ < <(pullsum "$HW8_RAW/pull-$s.log")
  V[avg_Bps]=$(over "${V[pull_bytes]:-}" "${V[pull_time]:-}")
  V[retrans]=$(over "$(( ${t1:-0} - ${t0:-0} ))" "$(( ${o1:-0} - ${o0:-0} ))")
  while IFS='=' read -r k v; do V[c_${k#class_}]=$v; done < "$HW8_RAW/class-$s.txt"
  rows "$s"
  hw8_note "$s: the pull: $PULL; class: $(tr '\n' ' ' < "$HW8_RAW/class-$s.txt"); $(grep '^money r' "$HW8_RAW/money-$s.txt" | cut -c1-300)"
}
loaded() {  # LABEL: what a loaded state has to show — its download at about the class, both paths answering
  local roc
  hw8_bool "$1 under the load: the stack is up and its class shows" "$CLASSRC" true
  roc=$(over "${V[avg_Bps]:-}" "$CLASS")
  nn "${S}_avg_Bps" "${V[avg_Bps]:-}" B/s; nn "${S}_rate_over_class" "$roc"
  nn "${S}_pull_bytes" "${V[pull_bytes]:-}"; nn "${S}_retransmission_share" "${V[retrans]:-}"
  nn "${S}_class_dropped_pkts" "${V[c_dropped]:-}"
  nn "${S}_class_drop_share" "$(over "${V[c_dropped]:-}" "$(( ${V[c_pkts]:-0} + ${V[c_dropped]:-0} ))")"
  hw8_range "$1 under the load: the download runs at about its class (rate over the class)" "${roc:--}" 0.50 1.05
  hw8_range "$1 under the load: the echoes through the class are answered (of $(( N * 20 )))" "${V[class_answered]:--}" 50 "$(( N * 20 ))"
  hw8_range "$1 under the load: the portal's own echoes are answered (of $(( N * 20 )))" "${V[mesh_answered]:--}" 50 "$(( N * 20 ))"
}

# 1. the payer's stack at the demand; idle
hw8_rstart "$DEMAND"; CLASSRC=$?
case $CLASSRC in 3|4) stop_on "$CLASSRC" ;; esac
shown=$(gpeer r shaped_rate)   # the class the gateway gives is the one the load is read against (hw8_rstart waited for the demand x 5/4)
case $shown in ''|*[!0-9]*) ;; *) CLASS=$shown ;; esac
hw8_sanity "the payer's class is the demand x 5/4" "$CLASS" "$(( DEMAND * 5 / 4 ))"
hw8_note "demand $DEMAND B/s (B0's capacity ${CAP:-?} B/s), class $CLASS B/s; the swap: $SWAP; a sample is 20 echoes on both paths at once, $N samples a state"
hw8_bool "idle: the stack is up and its class shows" "$CLASSRC" true
V=(); state idle; rows idle
hw8_range "idle: the echoes through the class are answered (of $(( N * 20 )))" "${V[class_answered]:--}" $(( N * 18 )) "$(( N * 20 ))"
hw8_range "idle: their p95 (median of the samples, ms)" "${V[class_p95]:--}" 0.1 "$IDLEMAX"
hw8_range "idle: the portal's own echoes are answered (of $(( N * 20 )))" "${V[mesh_answered]:--}" $(( N * 18 )) "$(( N * 20 ))"
hw8_range "idle: their p95 (median of the samples, ms)" "${V[mesh_p95]:--}" 0.1 "$IDLEMAX"
ci=${V[class_p95]:-}; mi=${V[mesh_p95]:-}

# 2. under the load, the start variant's leaf (V0: pfifo)
S=start; load "$S"; loaded "$NEED"
hw8_range "$NEED under the load: the class's p95 (ms; the wire in T1's dry-run: 337) — the queue is the class's" "${V[class_p95]:--}" "$V0MIN" 60000
c0=${V[class_p95]:-}; m0=${V[mesh_p95]:-}
share=$(awk -v a="$c0" -v b="$m0" 'BEGIN { if (a ~ /^[0-9.]+$/ && b ~ /^[0-9.]+$/) printf "%.6g\n", a - b }')
nn start_gateway_share_ms "$share"   # what waits in the class: the path through it minus the portal's own

# 3. the swap: the gateway restarts on the other variant (nothing of this experiment talks to it meanwhile)
hw8_beat; t0=$SECONDS
bash "$R/tg-v2-hw-8h.sh" swap "$SWAP" > "$HW8_RAW/swap.log" 2>&1 </dev/null; SRC=$?
tb=$SECONDS
hw8_rc "the swap to $SWAPT (exit status)" "$SRC" 0
hw8_note "the swap: $(tail -n 2 "$HW8_RAW/swap.log" 2>/dev/null | tr '\n' ' ' | cut -c1-260)"
hw8_num swap_seconds $(( tb - t0 )) s
hw8_check "the gateway is on $SWAPT now (the runner's variant file)" "$(cut -d' ' -f1 "$HW8_RUN/variant" 2>/dev/null)" "$SWAPT"
hw8_check "… and it runs the staged file (sha256, the first 12)" "$(cut -d' ' -f2 "$HW8_RUN/variant" 2>/dev/null)" "$(sha256sum "$SWADIR/tollgated" | cut -c1-12)"
BACKRC=1
if [ "$SRC" -eq 0 ]; then
  gwait r shaped_rate "$CLASS" "${HW8_RWAIT:-120}" 3; rc=$?
  case $rc in 3|4) stop_on "$rc" ;; 0) BACKRC=0 ;; esac
  if [ "$BACKRC" -ne 0 ]; then   # the class came back with neither the gateway's start nor a contact: a fresh stack
    hw8_anomaly "after the swap the payer's class did not show within ${HW8_RWAIT:-120} s (wait rc $rc): the payer's stack restarted"
    hw8_rstop; hw8_rstart "$DEMAND"; CLASSRC=$?
    case $CLASSRC in 3|4) stop_on "$CLASSRC" ;; esac
    shown=$(gpeer r shaped_rate); case $shown in ''|*[!0-9]*) ;; *) CLASS=$shown ;; esac
  fi
fi
back=-; if [ "$BACKRC" -eq 0 ]; then back=$(( SECONDS - tb )); fi
hw8_num class_back_after_s "$back" s   # finding 10, on record: the payer's class after the gateway's restart
hw8_bool "$SWAPT: the payer's class is back after the swap" "$BACKRC" true

# 4. under the load, the swapped variant's leaf (V5: fq_codel)
S=swapped; load "$S"; loaded "$SWAPT"
r1=$(over "${V[class_p95]:-}" "$c0")
nn swapped_over_start_class_p95 "$r1"   # the swapped variant ÷ the start variant, on the class path
hw8_range "$SWAPT against $NEED: the class's p95 under the load (ratio of the medians)" "${r1:--}" 0 "$RATIO"
hw8_range "$SWAPT under the load: the class's p95 (ms)" "${V[class_p95]:--}" 0.1 "$V5MAX"

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="idle: the class ${ci:-?} ms, the portal's own ${mi:-?} ms (p95, medians);$NEED under the load: the class ${c0:-?} ms, the portal's own ${m0:-?} ms — the gateway's share ${share:-?} ms;$SWAPT: the class ${V[class_p95]:-?} ms, the portal's own ${V[mesh_p95]:-?} ms, against $NEED ${r1:--}; the class back after the swap in ${back} s"
hw8_done
