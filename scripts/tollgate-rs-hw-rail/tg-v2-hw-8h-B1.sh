#!/usr/bin/env bash
# BUDGET: 20
# EXPECT: exit 0 — the radio payer receives about its class at 2.5 MB/s and is charged what it receives (charged ÷ received 0.98–1.05); at 10 and 20 MB/s the same numbers stand next to the radio's retransmission share, the class's drops and the mesh latency of that minute — finding candidate 13: the payer is billed for every retransmission; the upload is metered
# B1 (plan v2 §6): what the radio adds to a payer's bill (T1 on real silicon). V0 — the baseline that B2
# (V5) and B3 are read against. The capacity comes first (radio numbers vary with the channel): a short
# download under a class above anything the radio carries. Then a HW8_B1_SECS download at each class
# 2.5 / 10 / 20 MB/s, and an upload. Per rate: charged ÷ received (the money line, against the client's
# own interface counter), the client's retransmission share (TcpRetransSegs ÷ OutSegs), the gateway
# class's drops, one 20-echo mesh sample taken during the download.
# Env: HW8_B1_RATES ("2500000 10000000 20000000"), HW8_B1_CAP (40000000), HW8_B1_CSECS (20),
#      HW8_B1_SECS (60), HW8_B1_UPMB (40: the upload's size in MB — the node client's contact ends
#      at 150 s, so the upload must fit in them at the radio's slowest paid uplink), HW8_RWAIT (120).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require r
RATES=${HW8_B1_RATES:-"2500000 10000000 20000000"}; CAPD=${HW8_B1_CAP:-40000000}
CSECS=${HW8_B1_CSECS:-20}; SECS=${HW8_B1_SECS:-60}; UPMB=${HW8_B1_UPMB:-40}
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
over() {  # VALUE BASE → their ratio, '' when either is not a number (a radio number may carry a dot)
  case "${1:-x}${2:-x}" in *[!0-9.]*) echo '' ;; *) python3 -c 'import sys; b = float(sys.argv[2]); print(f"{float(sys.argv[1]) / b:.4f}" if b else "")' "$1" "$2" ;; esac
}
mn() { sed -n "s#^money r: .* $1 \([+-][0-9]*\).*#\1#p" "$HW8_RAW/money-$2.txt" | head -n 1; }   # FIELD TAG (signed; `#` separates: a field may hold a slash)
mf() { sed -n "s#^money r: .* $1 \([0-9.]*\).*#\1#p" "$HW8_RAW/money-$2.txt" | head -n 1; }    # FIELD TAG (a plain number)
nn() { hw8_num "$1" "${2:-?}" ${3:+$3}; }   # a number of the digest, `?` when there is none
cnt() {  # out|retrans → one counter of the radio payer's /proc/net/snmp, as its sampler's `cnt` prints them
  local l
  l=$(rnc cnt </dev/null 2>/dev/null) || return 1
  awk -v k="$1" '{ for (i = 1; i < NF; i++) if ($i ~ /^T:[0-9]+$/) { if (k == "out") print substr($i, 3); else print $(i + 1); exit } }' <<<"$l"
}
pullsum() {  # the bytes and the seconds of one background pull's log
  awk '{ for (i = 1; i <= NF; i++) { if ($i ~ /^bytes=/) { sub(/^bytes=/, "", $i); b += $i } if ($i ~ /^time=/) { sub(/^time=/, "", $i); t += $i } } } END { printf "%d %.2f\n", b, t }' "$1" 2>/dev/null
}
declare -A V=()
CLASSRC=1 MESH=""
one() {  # NAME DEMAND SECS: the stack at DEMAND, a download of SECS s between wallet marks → the numbers of NAME in V[...]
  local c=$1 d=$2 s=$3 o0 o1 t0 t1 k v
  CLASSRC=1; V=(); MESH=""
  hw8_rstart "$d"; CLASSRC=$?
  case $CLASSRC in 3|4) stop_on "$CLASSRC" ;; esac
  HW8_MARK_WALLET=1 hw8_begin "$c-a" r
  o0=$(cnt out); t0=$(cnt retrans)
  hw8_gwsample_start "$c" 1 5 >/dev/null
  hw8_pullbg "$c" r "$s"
  hw8_sleep $(( s / 4 )) || exit 2
  MESH=$(hw8_meshping "$c"); cp "$HW8_RAW/mesh.log" "$HW8_RAW/mesh-$c.log" 2>/dev/null
  hw8_waitjob "pull:$c" $(( s + 60 )); hw8_pullend "$c" >/dev/null
  hw8_gwsample_stop "$c" >/dev/null
  o1=$(cnt out); t1=$(cnt retrans)
  HW8_MARK_WALLET=1 hw8_end "$c-b" r
  py money --peers "$PEERS" "$HW8_MARKS/$c-a" "$HW8_MARKS/$c-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$c.txt" 2>&1 </dev/null
  python3 "$R/tg-v2-hw-8h-class.py" "$HW8_RAW/gw-$c.log" "$RADIO" > "$HW8_RAW/class-$c.txt" 2>&1 || hw8_anomaly "$c: the class parser did not run"
  read -r 'V[pull_bytes]' 'V[pull_time]' _ < <(pullsum "$HW8_RAW/pull-$c.log")
  V[drawn]=$(mn drawn "$c"); V[rx]=$(mn rx "$c"); V[over_rx]=$(mf 'counter/rx' "$c")
  V[retrans]=$(over "$(( ${t1:-0} - ${t0:-0} ))" "$(( ${o1:-0} - ${o0:-0} ))")
  V[avg_Bps]=$(over "${V[pull_bytes]:-}" "${V[pull_time]:-}")
  while IFS='=' read -r k v; do V[c_${k#class_}]=$v; done < "$HW8_RAW/class-$c.txt"
  V[mesh_p95]=$(sed -n 's/.* p95 \([0-9.]*\).*/\1/p' <<<"$MESH" | head -n 1)
  hw8_note "$c: demand $d B/s, class $(gpeer r shaped_rate); $(grep '^money r' "$HW8_RAW/money-$c.txt" | cut -c1-330)"
  hw8_note "$c: the pull: $(tail -n 1 "$HW8_RAW/pull-$c.log" | cut -c1-200); retransmission share ${V[retrans]:-?}; class: $(tr '\n' ' ' < "$HW8_RAW/class-$c.txt"); mesh: $MESH"
}

# 1. the capacity: a short download under a class above anything the radio carries
one b1-cap "$CAPD" "$CSECS"
CAPV=${V[avg_Bps]:-}
nn cap_avg_Bps "${CAPV:-}" B/s
nn cap_over_class "$(over "${CAPV:-}" "$(( CAPD * 5 / 4 ))")"
hw8_note "capacity: ${CAPV:-?} B/s under a class of $(( CAPD * 5 / 4 )) B/s (the class showed: $([ "$CLASSRC" -eq 0 ] && echo yes || echo no)); the rates below are read against it"

# 2. a download at each class
BILL=""
for d in $RATES; do
  lbl=$(awk -v d="$d" 'BEGIN { printf "%g", d / 1000000 }'); c=b1-$lbl
  one "$c" "$d" "$SECS"
  hw8_bool "$lbl MB/s: the stack is up and its class shows" "$CLASSRC" true
  roc=$(over "${V[avg_Bps]:-}" "$(( d * 5 / 4 ))")
  nn "${lbl}_avg_Bps" "${V[avg_Bps]:-}" B/s
  nn "${lbl}_rate_over_class" "$roc"
  nn "${lbl}_rate_over_capacity" "$(over "${V[avg_Bps]:-}" "${CAPV:-}")"
  nn "${lbl}_drawn_B" "${V[drawn]:-}"; nn "${lbl}_rx_B" "${V[rx]:-}"
  nn "${lbl}_charged_over_received" "${V[over_rx]:-}"
  nn "${lbl}_retransmission_share" "${V[retrans]:-}"
  nn "${lbl}_class_bytes" "${V[c_bytes]:-}"; nn "${lbl}_class_dropped_pkts" "${V[c_dropped]:-}"
  nn "${lbl}_class_drop_share" "$(over "${V[c_dropped]:-}" "$(( ${V[c_pkts]:-0} + ${V[c_dropped]:-0} ))")"
  nn "${lbl}_mesh_p95_ms" "${V[mesh_p95]:-}"
  if [ "$d" = 2500000 ]; then
    hw8_range "2.5 MB/s: the payer receives about its class (its rate over the class)" "${roc:-x}" 0.70 1.05
    hw8_range "2.5 MB/s: charged ÷ received" "${V[over_rx]:-x}" 0.98 1.05
  fi
  BILL="$BILL $lbl MB/s: charged ÷ received ${V[over_rx]:-?}, retransmissions ${V[retrans]:-?}, class drops ${V[c_dropped]:-?} of $(( ${V[c_pkts]:-0} + ${V[c_dropped]:-0} )) packets, mesh p95 ${V[mesh_p95]:-?} ms;"
done

# 3. the upload
HW8_MARK_WALLET=1 hw8_begin up-a r
l=$(rnc uplink "$UPMB" </dev/null 2>&1); urc=$?; printf '%s\n' "$l" > "$HW8_RAW/uplink.txt"
case $l in http=*) ;; *) hw8_anomaly "upload: the radio payer's node client did not answer its uplink of $UPMB MB (rc $urc): $(head -c 200 <<<"$l" | tr '\n' ' ')" ;; esac
HW8_MARK_WALLET=1 hw8_end up-b r
py money --peers "$PEERS" "$HW8_MARKS/up-a" "$HW8_MARKS/up-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-up.txt" 2>&1 </dev/null
us=$(sed -n 's/.*speed_Bps=\([0-9]*\).*/\1/p' <<<"$l" | head -n 1); sent=$(sed -n 's/.* sent=\([0-9]*\).*/\1/p' <<<"$l" | head -n 1)
ch=$(mn counter up); ch=${ch#+}
hw8_note "upload: $l; $(grep '^money r' "$HW8_RAW/money-up.txt" | cut -c1-330)"
nn upload_speed_Bps "${us:-}"; nn upload_sent_B "${sent:-}"; nn upload_charged_B "${ch:-}"
nn upload_charged_over_sent "$(over "${ch:-}" "${sent:-}")"
ucs=$(over "${ch:-}" "${sent:-}")
hw8_range "the upload is metered (charged ÷ sent)" "${ucs:-x}" 0.80 1.30

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="capacity ${CAPV:-?} B/s;$BILL upload: ${us:-?} B/s, charged ÷ sent ${ucs:-?}"
hw8_done
