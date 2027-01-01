#!/usr/bin/env bash
# BUDGET: 20
# EXPECT: exit 0 — b1's class is 12.5 MB/s and an ingress policer at its door passes 6 MB/s; (a) three TCP downloads for 3 min: the payer is charged over what its applications received, by a tenth to a half (the counter over curl's bytes 1.08–1.50; the plan expects 1.10–1.30); (b) UDP offered at 12.5 MB/s for 60 s: about half is dropped at the door and the payer is charged for it (the counter over the receiver's bytes 1.80–2.50); b1's door is open again at the end
# E3 (plan v2 §6): the gateway's shaper is not the bottleneck — a slow last hop is. V0.
#   b1 buys a 12.5 MB/s class (demand 10 MB/s); an ingress policer at b1's door passes 6 MB/s and drops
#   the rest. The gateway's shaper sees a full class and counts every byte it lets through; what the
#   last hop dropped never reaches the payer's applications.
#   (a) three TCP downloads for HW8_E3_SECS s; (b) UDP offered at the class rate for HW8_E3_USECS s.
#   Charged = the gateway's counter for b1 (the money line). Received = what the station's applications
#   got: curl's bytes (TCP), the receiver's count (UDP). The interface counter is noted beside: a
#   policer may drop after it has counted.
# Env: HW8_E3_DEMAND (10000000), HW8_E3_POLICE (48mbit = 6 MB/s), HW8_E3_SECS (180), HW8_E3_USECS
#      (60), HW8_E3_PORT (8090), HW8_E3_UDP (0: part b is skipped), HW8_RWAIT (120).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1
# However E3 ends, b1's door is open again: the policer is this experiment's own.
trap 'hw8_by policer b1 off >/dev/null 2>&1; hw8_finish' EXIT
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
DEM=${HW8_E3_DEMAND:-10000000}; POL=${HW8_E3_POLICE:-48mbit}; SECS=${HW8_E3_SECS:-180}
USECS=${HW8_E3_USECS:-60}; UPORT=${HW8_E3_PORT:-8090}; UDP=${HW8_E3_UDP:-1}
CLASS=$(( DEM * 5 / 4 )); OH=""; ONS=""
over() {  # VALUE BASE → their ratio, '' when either is not a number
  case "${1:-x}${2:-x}" in *[!0-9.]*) echo '' ;; *) python3 -c 'import sys; b = float(sys.argv[2]); print(f"{float(sys.argv[1]) / b:.4f}" if b else "")' "$1" "$2" ;; esac
}
mn() { sed -n "s#^money b1: .* $1 \([+-][0-9]*\).*#\1#p" "$HW8_RAW/money-$2.txt" | head -n 1; }   # FIELD TAG (signed)
mf() { sed -n "s#^money b1: .* $1 \([0-9.]*\).*#\1#p" "$HW8_RAW/money-$2.txt" | head -n 1; }    # FIELD TAG (a plain number)
payload() {  # FILE…: the bytes the pulls of these logs delivered (curl's own count)
  awk '/^http=/{ for (i = 1; i <= NF; i++) if ($i ~ /^bytes=/) { sub(/^bytes=/, "", $i); b += $i } } END { printf "%d\n", b }' "$@"
}
tcpcnt() {  # the station's TCP segments: OutSegs and RetransSegs of its /proc/net/snmp
  # shellcheck disable=SC2016   # awk's own program, in single quotes
  ip netns exec "$HW8_NS" awk '/^Tcp:/{ if (!h) { for (i = 1; i <= NF; i++) c[i] = $i; h = 1 } else for (i = 1; i <= NF; i++) v[c[i]] = $i }
    END { print v["OutSegs"], v["RetransSegs"] }' /proc/net/snmp 2>/dev/null </dev/null
}
police_shown() { ip netns exec "$HW8_NS" tc filter show dev "$HW8_LINK" ingress 2>/dev/null </dev/null | grep -c police; }
origin_ns() {  # → the namespace that holds the origin's address (the station the downloads come from)
  local n
  OH=$(python3 -c 'import sys, urllib.parse; print(urllib.parse.urlparse(sys.argv[1]).hostname)' "$ORIGIN")
  for n in $(ip netns list | awk '{print $1}'); do
    ip netns exec "$n" ip -4 -br addr show 2>/dev/null </dev/null | grep -qF " $OH/" && { ONS=$n; return 0; }
  done
  return 1
}
udpv() { sed -n "s/^$1=\([0-9]*\).*/\1/p" "$2" | head -n 1; }   # NAME FILE → one number of the UDP tool's line
P3=""

# 0. the class, and the policer at its door
hw8_by policer b1 off >/dev/null 2>&1   # whatever an earlier run left there
hw8_buy b1 "$DEM"; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_bool "0: b1 has its class at $CLASS B/s (demand $DEM)" "$rc" true
out=$(hw8_by policer b1 "$POL"); rc=$?
[ $rc -eq 0 ] || hw8_setup_fail "the policer is not set at b1's door: $out"
hw8_note "0: $out"
hw8_sanity "0: the policer is at b1's door (tc shows it)" "$(police_shown)" 1

# a) three TCP downloads through the policer: what the gateway counted over what curl got
hw8_begin tcp-a b1
read -r o0 t0 _ <<<"$(tcpcnt)"
ta=$(date +%s.%N)
for i in 1 2 3; do hw8_pullbg "e3-f$i" b1 "$SECS" "$SECS" >/dev/null; done   # one download each: one TCP flow each
hw8_sleep "$SECS" || exit 2
tb=$(date +%s.%N)
for i in 1 2 3; do hw8_pullend "e3-f$i" >/dev/null; done
read -r o1 t1 _ <<<"$(tcpcnt)"
hw8_end tcp-b b1
py money --peers "$PEERS" "$HW8_MARKS/tcp-a" "$HW8_MARKS/tcp-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-tcp.txt" 2>&1 </dev/null
got=$(payload "$HW8_RAW/pull-e3-f1.log" "$HW8_RAW/pull-e3-f2.log" "$HW8_RAW/pull-e3-f3.log")
ch=$(mn counter tcp); rx=$(mn rx tcp)
cpr=$(over "${ch#+}" "$got"); crx=$(over "${rx#+}" "$got"); span=$(awk -v a="$ta" -v b="$tb" 'BEGIN { printf "%.2f", b - a }'); rate=$(over "$got" "$span")
retr=$(over "$(( ${t1:-0} - ${t0:-0} ))" "$(( ${o1:-0} - ${o0:-0} ))")
hw8_sanity "a) the three downloads ran whole (every pull logged http 200; other lines: this many)" "$(cat "$HW8_RAW"/pull-e3-f*.log | grep -vc '^http=200 ')" 0
hw8_range "a) TCP: the payer is charged over what it received (the counter over curl's bytes)" "${cpr:-x}" 1.08 1.50
hw8_num tcp_payload_B "${got:-?}"; hw8_num tcp_counter_B "${ch:-?}"; hw8_num tcp_rx_B "${rx:-?}"
hw8_num tcp_charged_over_payload "${cpr:-?}"; hw8_num tcp_charged_over_rx "${crx:-?}"; hw8_num tcp_rate_Bps "${rate:-?}" B/s
hw8_num tcp_retransmission_share "${retr:-?}"; hw8_num tcp_class_Bps "$(gpeer b1 shaped_rate)" B/s
hw8_note "a) three downloads for $SECS s through a $POL policer: curl got ${got:-?} B at ${rate:-?} B/s (its class: $(gpeer b1 shaped_rate) B/s); the counter: ${ch:-?} B, the interface: ${rx:-?} B; retransmissions ${retr:-?}; $(grep '^money b1' "$HW8_RAW/money-tcp.txt" | cut -c1-330)"
P3="TCP: charged ÷ received ${cpr:-?} (curl), ÷ interface ${crx:-?}; retransmissions ${retr:-?};"

# b) UDP offered at the class rate: what the receiver got of it
if [ "$UDP" = 1 ]; then
  b1ip=$(ip netns exec "$HW8_NS" ip -4 -o addr show dev "$HW8_LINK" 2>/dev/null </dev/null | awk '{print $4}' | cut -d/ -f1)
  [ -n "$b1ip" ] || hw8_setup_fail "b1 has no address on $HW8_LINK"
  origin_ns || hw8_setup_fail "no namespace holds the origin's address (the origin: $ORIGIN)"
  ip netns exec "$HW8_NS" python3 "$R/tg-v2-hw-8h-udp.py" recv "$UPORT" $(( USECS + 8 )) > "$HW8_RAW/udp-recv.txt" 2>&1 </dev/null &
  urpid=$!
  hw8_sleep 2 || exit 2
  hw8_begin udp-a b1
  ip netns exec "$ONS" python3 "$R/tg-v2-hw-8h-udp.py" send "$OH" "$b1ip" "$UPORT" "$CLASS" "$USECS" > "$HW8_RAW/udp-send.txt" 2>&1 </dev/null
  hw8_sleep 2 || exit 2   # the last datagrams on their way, the marks' own time
  hw8_end udp-b b1
  wait "$urpid"; rrc=$?
  py money --peers "$PEERS" "$HW8_MARKS/udp-a" "$HW8_MARKS/udp-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-udp.txt" 2>&1 </dev/null
  got=$(udpv udp_received "$HW8_RAW/udp-recv.txt"); sent=$(udpv udp_sent "$HW8_RAW/udp-send.txt")
  sbps=$(sed -n 's/.* Bps=\([0-9]*\).*/\1/p' "$HW8_RAW/udp-send.txt" | head -n 1); ch=$(mn counter udp); rx=$(mn rx udp)
  share=$(over "$got" "$sent"); cpr=$(over "${ch#+}" "$got"); crx=$(over "${rx#+}" "$got")
  if [ "$rrc" -ne 0 ] || [ -z "$got" ] || [ -z "$sent" ]; then hw8_anomaly "b) the UDP tools did not both answer (receiver rc $rrc: $(head -c 200 "$HW8_RAW/udp-recv.txt"))"; fi
  hw8_sanity "b) the origin offered the class rate (its own count within a tenth)" "$(awk -v s="${sent:-0}" -v w=$(( CLASS * USECS )) 'BEGIN { print (s >= w * 0.9 && s <= w * 1.1) ? "yes" : "no" }')" yes
  hw8_range "b) UDP: about half of it is dropped before the receiver (received over offered)" "${share:-x}" 0.35 0.60
  hw8_range "b) UDP: the payer is charged for what the last hop dropped (the counter over the receiver's bytes)" "${cpr:-x}" 1.80 2.50
  hw8_num udp_offered_B "${sent:-?}"; hw8_num udp_offered_Bps "${sbps:-?}" B/s; hw8_num udp_received_B "${got:-?}"
  hw8_num udp_received_over_offered "${share:-?}"; hw8_num udp_counter_B "${ch:-?}"; hw8_num udp_rx_B "${rx:-?}"
  hw8_num udp_charged_over_received "${cpr:-?}"; hw8_num udp_charged_over_rx "${crx:-?}"
  hw8_note "b) UDP: offered ${sent:-?} B at ${sbps:-?} B/s from $ONS to $b1ip:$UPORT in $USECS s, received ${got:-?} B; the counter: ${ch:-?} B, the interface: ${rx:-?} B; $(grep '^money b1' "$HW8_RAW/money-udp.txt" | cut -c1-330)"
  P3="$P3 UDP: offered ${sent:-?} B, received ${got:-?} B (${share:-?}), charged ÷ received ${cpr:-?}, ÷ interface ${crx:-?};"
else
  hw8_note "b) skipped (HW8_E3_UDP=0)"; P3="$P3 UDP: skipped;"
fi

# the end: the door is open again
hw8_by policer b1 off >/dev/null 2>&1
hw8_sanity "end: the policer is gone from b1's door" "$(police_shown)" 0

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="$P3 class $(gpeer b1 shaped_rate) B/s, policer $POL"
hw8_done
