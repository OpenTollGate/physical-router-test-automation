#!/usr/bin/env bash
# x7: what the gateway does with the traffic of a payer whose node restarts (A) or is away for half a minute (B).
# Found by accident in x5 (02:41 CET): its load pull was still running when the buyer was restarted. The gateway
# logged "dropping peer" and 3.8 s later "a payer came back to its budget" and "the peer's IPv6 follows its
# budget"; the pull received at least 145 MB more than its class can have carried in those seconds. The table
# says how that can happen: `ip daddr @known ip daddr != @allowed drop` gates an address the gateway knows,
# and only the mark rule `ip daddr <payer> meta mark set <class>` puts an address into a class; a payer that is
# in neither set, or without its mark rule, is forwarded unshaped. This measures it from the buyer's own
# interface (bytes received, 5 times a second) and from the gateway's own state (sets, mark rule, classes:
# read on the portal every 5 s):
#   A  the node restarts with the same demand (what a crash and respawn looks like): pull of 45 s, restart at 10 s
#   B  the node is stopped for AWAY seconds while its budget window is still running, then started again
# Demand 10 MB/s (class 12.5 MB/s); the unshaped path does about 80 MB/s, so an unshaped second stands out.
#   tg-v2-hw-t1-x7-restart.sh   results into <run dir>/x7/
# Env: EVIDENCE (run dir; default CURRENT), DEMAND (10000000 B/s), AWAY (30 s), EVENTS ("A B": the events to
#      run — E9 runs A alone), WAIT (180 s: how long the purchase may take)
set -u
SELF=$(readlink -f "${BASH_SOURCE[0]}"); R=${TG_HW_HOME:-/tmp/opencode}
CC=$R/tg-v2-hw-clctl.sh; G=$R/tg-v2-hw-gwctl.sh; W=$R/tg-v2-hw-node.sh; AN=$R/tg-v2-hw-x7-analyze.py
KH=$R/tg-v2-hw/known_hosts_mesh
GW=${GW:-@@GW@@}; CLIENT=${CLIENT:-@@CLIENT@@}; CONTROLLER=${CONTROLLER:-@@CONTROLLER@@}; HOSTLEG=${HOSTLEG:-@@HOSTLEG@@}
EV="${EVIDENCE:-}"; [ -n "$EV" ] || EV=$(cat "$R/tg-v2-hw/evidence/t1/CURRENT" 2>/dev/null)
[ -n "$EV" ] && [ -d "$EV" ] || { echo "x7: no staged run directory (set EVIDENCE)" >&2; exit 2; }
O=$EV/x7; mkdir -p "$O"
DEMAND="${DEMAND:-10000000}"; WANT=$((DEMAND + DEMAND / 4)); AWAY="${AWAY:-30}"; EVENTS="${EVENTS:-A B}"; WAIT="${WAIT:-180}"
RX=""; PULL=""; ST=""
say() { echo "$(date +%T) $*"; }
die() { say "x7: $*" >&2; exit 1; }
for ev in $EVENTS; do case $ev in A|B) ;; *) die "EVENTS: '$ev' is neither A nor B" ;; esac; done
gwr() { TGN_TO="${TGN_TO:-60}" bash "$W" "$GW" run "$1" 2>&1; }
gpeer() { bash "$G" peer "$1" 2>/dev/null; }
gwclass() { bash "$G" wait "$1" "$2" "${3:-60}" 2>&1; }
ping_route() {  # the wire stand-in sits behind the gateway (macvlan vepa): the controller reaches it through the portal
  if [ "$1" = add ]; then
    ip route replace "$CLIENT/32" via "$GW" dev "$HOSTLEG" 2>/dev/null
    PINGSRC=$(ip route get "$CLIENT" 2>/dev/null | sed -n 's/.* src \([0-9.]*\).*/\1/p')
  else
    ip route del "$CLIENT/32" via "$GW" dev "$HOSTLEG" 2>/dev/null
  fi
  for a in "$CONTROLLER" ${PINGSRC:-}; do   # the replies take the way back through the portal for whoever sends the pings
    if [ "$1" = add ]; then ip netns exec tg-v2-buyer ip route replace "$a/32" via "$GW" 2>/dev/null
    else ip netns exec tg-v2-buyer ip route del "$a/32" via "$GW" 2>/dev/null; fi
  done; }
mark() { gwr 'sh /tmp/tg-v2/x7-node.sh mark' | tail -1; }
push() {  # FILE -> /tmp/tg-v2/<name> on the portal, read back by md5
  local b got; b=$(basename "$1")
  got=$(gwr "cat > /tmp/tg-v2/$b && md5sum /tmp/tg-v2/$b" < "$1" | tail -1 | cut -d' ' -f1)
  [ "$got" = "$(md5sum "$1" | cut -d' ' -f1)" ] || die "$b did not arrive on the portal (read back '$got')"; }
now() { date +%s.%N; }
rx() { ip netns exec tg-v2-buyer cat /sys/class/net/tg-b0/statistics/rx_bytes 2>/dev/null || echo 0; }
rx_start() { ( while [ ! -e "$O/$1.stop" ]; do echo "$(now) $(rx)"; sleep 0.2; done ) > "$O/rx-$1.log" 2>&1 & RX=$!; }
rx_stop() { touch "$O/$1.stop"; wait "$RX" 2>/dev/null; rm -f "$O/$1.stop"; RX=""; }
state_start() { ( while [ ! -e "$O/$1.stop" ]; do echo "$(now) $(gwr 'sh /tmp/tg-v2/x7-node.sh state' | tail -1)"; sleep 5; done ) > "$O/state-$1.log" 2>&1 & ST=$!; }
state_stop() { touch "$O/$1.stop"; wait "$ST" 2>/dev/null; rm -f "$O/$1.stop"; ST=""; }
pullbg() { ( bash "$CC" pull "$1" 2>/dev/null | head -1 > "$O/pull-$2.txt" ) & PULL=$!; }  # wait for PULL in the main shell: inside $( ) it is nobody's child (x5's defect)

cat > "$O/x7-node.sh" <<'EOF'
# x7 on the gateway, read-only: the log mark, the shaping state in one line, the full counters
case "$1" in
  mark) wc -l < /tmp/tg-v2/log/tollgated.log ;;
  state) echo "$(cut -d' ' -f1 /proc/uptime) classes=$(tc class show dev br-lan 2>/dev/null | grep -c 'class htb') known=$(nft list set inet tollgate known 2>/dev/null | grep -c '\.') allowed=$(nft list set inet tollgate allowed 2>/dev/null | grep -c '\.') mark=$(nft list chain inet tollgate forward 2>/dev/null | grep -c '@@CLIENT@@') direct=$(tc -s qdisc show dev br-lan 2>/dev/null | head -1 | grep -o 'direct_packets_stat [0-9]*' | cut -d' ' -f2) peers=$(socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock </dev/null | tr -d '\n' | grep -o '"peers":\[.*' | cut -c1-300)" ;;
  tc) tc -s qdisc show dev br-lan 2>&1; tc -s class show dev br-lan 2>&1 ;;
esac
EOF
sh -n "$O/x7-node.sh" || die "x7-node.sh does not parse"
[ -x "$AN" ] || die "$AN is missing or not executable"

cleanup() {  # nothing of this stays on the portal (one script in the payload directory); the buyer keeps running
  [ -n "$RX" ] && kill "$RX" 2>/dev/null; [ -n "$ST" ] && kill "$ST" 2>/dev/null; [ -n "$PULL" ] && kill "$PULL" 2>/dev/null
  rm -f "$O"/*.stop; ping_route del
  say "x7: samplers stopped, routes removed"; }
trap cleanup EXIT

say "x7: the payer's traffic across its node's restart (A) and across its node being away $AWAY s (B); events $EVENTS; demand $DEMAND B/s, class $WANT B/s"
ph=$(bash "$W" "$GW" status 2>/dev/null | awk '/^phase:/{print $2; exit}'); [ "$ph" = ARMED ] || die "the lease is not ARMED (phase ${ph:-none})"
push "$O/x7-node.sh"
ping_route add

for ev in $EVENTS; do
  bash "$CC" restart "$DEMAND" >/dev/null 2>&1; say "$ev: a fresh window first (the node restarted at $DEMAND B/s)"  # x6 left the buyer at 2.5 MB/s: A must begin at DEMAND too
  say "== $ev: purchase: $(gwclass shaped_rate "$WANT" "$WAIT")"
  plen=45; [ "$ev" = B ] && plen=$(( AWAY + 45 ))
  pullbg "$plen" "$ev"; rx_start "$ev" "$(( plen + 15 ))"; state_start "$ev" "$(( plen + 15 ))"
  sleep 10
  gwr 'sh /tmp/tg-v2/x7-node.sh tc' > "$O/tc-$ev-before.txt"
  m0=$(mark); t0=$(now)
  if [ "$ev" = A ]; then
    bash "$CC" restart "$DEMAND" >/dev/null 2>&1; t1=$(now)
    w=$(gwclass shaped_rate "$WANT" "$WAIT"); t2=$(now)
    echo "t0 $t0 t2 $t2 restart_begins $t0 restart_returned $t1 shaped_again $t2" > "$O/events-$ev.txt"
    say "   node restarted: the command took $(python3 -c "print(f'{$t1 - $t0:.1f}')") s; carried at $WANT again $(python3 -c "print(f'{$t2 - $t0:.1f}')") s after the restart began: $w"
  else
    bash "$CC" stop >/dev/null 2>&1; t1=$(now)
    sleep "$AWAY"
    t2=$(now); bash "$CC" start "$DEMAND" >/dev/null 2>&1; t3=$(now)
    w=$(gwclass shaped_rate "$WANT" "$WAIT"); t4=$(now)
    echo "t0 $t0 t1 $t1 t2 $t2 t3 $t3 t4 $t4 stop_begins $t0 stop_returned $t1 start_begins $t2 start_returned $t3 shaped_again $t4" > "$O/events-$ev.txt"
    say "   stopped (command $(python3 -c "print(f'{$t1 - $t0:.1f}')") s), away $AWAY s, started (command $(python3 -c "print(f'{$t3 - $t2:.1f}')") s); carried at $WANT again $(python3 -c "print(f'{$t4 - $t2:.1f}')") s after the start began: $w"
  fi
  m1=$(mark)
  gwr 'sh /tmp/tg-v2/x7-node.sh tc' > "$O/tc-$ev-after.txt"
  wait "$PULL" 2>/dev/null; PULL=""
  rx_stop "$ev"; state_stop "$ev"
  gwr "sed -n '${m0},${m1}p' /tmp/tg-v2/log/tollgated.log" > "$O/gw-$ev.log"
  say "   the pull: $(cat "$O/pull-$ev.txt")"
  python3 "$AN" "$O" "$ev" "$WANT" | tee -a "$O/summary.txt"
done
say "x7 done: $O/summary.txt"
