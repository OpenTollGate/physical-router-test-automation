#!/usr/bin/env bash
# x5: a fair queue as the leaf of the payer's HTB class. T1 check 4 measured the latency inside a
# saturated class with the kernel's default leaf (a pfifo of 1000 packets): p50 287 ms at a 10 MB/s
# download, 12.8 s per ping at the 4,096 B/s floor (dry-runs 1 and 2). This repeats both measurements
# with fq_codel grafted under the class, on the same hardware, both leaf types in one run:
#   default leaf: download at DEMAND, pings under it; then the session at the floor, pings under it
#   fq_codel leaf: the same two measurements
# Needs a staged T1 rail (lease ARMED, the wire buyer stopped). The leaf is registered with the lease as
# undo step 0004 BEFORE it is made, and is removed again at the end (x6 and the soak run on the default
# leaf, as the product ships). A buyer restart gets a fresh class with the default leaf, so the leaf is
# grafted again after each restart that precedes an fq_codel measurement.
#   tg-v2-hw-t1-x5-leaf.sh            results into <run dir>/x5/
# Env: EVIDENCE (run dir; default CURRENT), DEMAND (10000000 B/s), PINGW (60 pings under load),
#      WAIT (180 s: how long a purchase may take), FWAIT (150 s: how long the floor may take)
set -u
SELF=$(readlink -f "${BASH_SOURCE[0]}"); R=${TG_HW_HOME:-/tmp/opencode}   # TG_HW_HOME: the rehearsal with stand-in scripts
CC=$R/tg-v2-hw-clctl.sh; G=$R/tg-v2-hw-gwctl.sh; W=$R/tg-v2-hw-node.sh; CD=$R/tg-v2-hw-classdelta.py
GW=${GW:-@@GW@@}; CLIENT=${CLIENT:-@@CLIENT@@}; CONTROLLER=${CONTROLLER:-@@CONTROLLER@@}; HOSTLEG=${HOSTLEG:-@@HOSTLEG@@}
EV="${EVIDENCE:-}"; [ -n "$EV" ] || EV=$(cat "$R/tg-v2-hw/evidence/t1/CURRENT" 2>/dev/null)
[ -n "$EV" ] && [ -d "$EV" ] || { echo "x5: no staged run directory (set EVIDENCE)" >&2; exit 2; }
O=$EV/x5; mkdir -p "$O"
DEMAND="${DEMAND:-10000000}"; WANT=$((DEMAND + DEMAND / 4)); PINGW="${PINGW:-60}"
WAIT="${WAIT:-180}"; FWAIT="${FWAIT:-150}"
say() { echo "$(date +%T) $*"; }
die() { say "x5: $*" >&2; exit 1; }
gwr() { TGN_TO="${TGN_TO:-60}" bash "$W" "$GW" run "$1" 2>&1; }
gpeer() { bash "$G" peer "$1" 2>/dev/null; }
gwclass() { bash "$G" wait "$1" "$2" "${3:-60}" 2>&1; }
pstats() {  # ping output on stdin -> "N p50 p95 max" in ms
  python3 -c '
import re, sys
t = sorted(float(m) for m in re.findall(r"time=([0-9.]+) ms", sys.stdin.read()))
if not t:
    print("0 - - -")
else:
    q = lambda p: t[min(len(t) - 1, int(p * len(t)))]
    print(len(t), q(0.5), q(0.95), t[-1])'; }
ping_buyer() { ping -i "${3:-0.2}" -c "$1" -W "${2:-2}" "$CLIENT" 2>/dev/null | pstats; }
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
pullbg() {  # SECONDS NAME: a download in the background, result into $O/pull-NAME.txt
  ( bash "$CC" pull "$1" 2>/dev/null | head -1 > "$O/pull-$2.txt" ) & PULL=$!; }
pullend() { wait "$PULL" 2>/dev/null; cat "$O/pull-$1.txt" 2>/dev/null; }
leaf() {  # COMMAND NAME: x5-node.sh on the portal, full output into $O/tc-NAME.txt
  gwr "sh /tmp/tg-v2/x5-node.sh $1" > "$O/tc-$2.txt"; grep -E '^(qdisc|class htb|leaf|==)' "$O/tc-$2.txt" | cut -c1-160; }
mark() { gwr 'sh /tmp/tg-v2/x5-node.sh mark' | tail -1; }
sent() { sed -n 's/^class [0-9a-f:]* ([^)]*): sent \([0-9]*\) bytes in \([0-9]*\) packets since the first dump, dropped \([0-9]*\);.*/\1 bytes in \2 packets, dropped \3/p' "$1"; }
dips() {  # FROM TO NAME: gateway seconds at the floor between two log line numbers, into $O/dips-NAME.txt
  gwr "sh /tmp/tg-v2/x5-node.sh dips $1 $2" > "$O/dips-$3.txt"; head -1 "$O/dips-$3.txt"; }
load() {  # NAME LABEL: the saturated download with the leaf that is on the class now
  m0=$(mark); pullbg 60 "$1"; sleep 6; l=$(ping_buyer "$PINGW"); say "$2 leaf, download at $DEMAND B/s ($PINGW pings): $l"
  leaf dump "$1-under-load" >/dev/null; m1=$(mark); echo "$l" > "$O/lat-$1-load.txt"
  say "   under load: $(grep -E '^ Sent|^ backlog' "$O/tc-$1-under-load.txt" | head -2 | tr -s ' ' | tr '\n' ';' | sed 's/^ *;//; s/;$//')"
  say "   $(dips "$m0" "$m1" "$1-load")"; wait "$PULL" 2>/dev/null; say "   the download: $(cat "$O/pull-$1.txt")"; }  # the wait must be in the main shell: inside $( ) a background job is nobody's child (the first run, 02:40 CET, did not wait and its restart cut the load pull)
floor() {  # NAME LABEL [readd]: a buyer that buys nothing is held at the floor (T1 check 9); a download runs against it
  local n=$1 l
  bash "$CC" restart 0 >/dev/null 2>&1; say "   buyer restarted wanting nothing: $(gwclass shaped_rate 4096 "$FWAIT")"
  if [ "${3:-}" = readd ]; then leaf add "$n-readd" >/dev/null; say "   fq_codel grafted under the fresh class: $(grep -c 'rc=0' "$O/tc-$n-readd.txt") of $(grep -c '^leaf' "$O/tc-$n-readd.txt")"; fi
  leaf dump "$n-floor-start" >/dev/null
  pullbg 110 "$n-floor"; sleep 12
  leaf dump "$n-floor-mid" >/dev/null
  l=$(ping -i 1 -c 6 -W 20 "$CLIENT" 2>/dev/null | pstats); say "$2 leaf, the session at the floor (6 pings, 1 s apart): $l"
  wait "$PULL" 2>/dev/null; leaf dump "$n-floor" >/dev/null
  echo "$l" > "$O/lat-$n-floor.txt"
  python3 "$CD" "$O/tc-$n-floor-start.txt" "$O/tc-$n-floor.txt" | tee "$O/sent-$n-floor.txt" | sed 's/^/   /'
  say "   mid-pull: $(grep -E '^class htb|^ backlog|^ Sent' "$O/tc-$n-floor-mid.txt" | tr -s ' ' | tr '\n' ';' | cut -c1-330)"
  say "   the floor download: $(cat "$O/pull-$n-floor.txt" 2>/dev/null)"
  say "   gateway at the end: shaped_rate=$(gpeer shaped_rate) access=$(gpeer access) budget=$(gpeer budget)"
  bash "$CC" restart "$DEMAND" >/dev/null 2>&1; say "   buyer back at $DEMAND: $(gwclass shaped_rate "$WANT" "$WAIT")"; }

cat > "$O/x5-node.sh" <<'EOF'
# x5 on the node: the shaping state, and a fair queue as the leaf of the payer's class (x5 makes one class per payer)
case "$1" in
  dump) echo "== qdisc"; tc -s qdisc show dev br-lan 2>&1; echo "== class"; tc -s class show dev br-lan 2>&1
        echo "== filters to classes"; tc filter show dev br-lan 2>/dev/null | grep -o 'classid [0-9a-f:]*' | sort | uniq -c ;;
  add)  for c in $(tc class show dev br-lan 2>/dev/null | awk '/^class htb/{print $3}'); do
          tc qdisc replace dev br-lan parent "$c" fq_codel 2>&1; echo "leaf fq_codel under class $c: rc=$?"
        done
        tc -s qdisc show dev br-lan 2>&1 | grep -E '^qdisc' ;;
  del)  for c in $(tc class show dev br-lan 2>/dev/null | awk '/^class htb/{print $3}'); do
          tc qdisc del dev br-lan parent "$c" 2>/dev/null && echo "leaf removed under class $c (the default pfifo is back)"
        done
        tc -s qdisc show dev br-lan 2>&1 | grep -E '^qdisc' ;;
  mark) wc -l < /tmp/tg-v2/log/tollgated.log ;;
  dips) l=$(sed -n "$2,$3p" /tmp/tg-v2/log/tollgated.log)
        echo "gateway seconds at the floor (shaped=4096) between log lines $2 and $3: $(echo "$l" | grep -c 'shaped=4096') of $(echo "$l" | grep -c 'link peer')"
        echo "$l" | grep 'shaped=4096' | grep -oE 'T[0-9:]{8}' | tr '\n' ' '; echo ;;
esac
EOF
got=$(gwr 'cat > /tmp/tg-v2/x5-node.sh && md5sum /tmp/tg-v2/x5-node.sh' < "$O/x5-node.sh" | tail -1 | cut -d' ' -f1)
[ "$got" = "$(md5sum "$O/x5-node.sh" | cut -d' ' -f1)" ] || die "x5-node.sh did not arrive on the portal (read back '$got')"

cleanup() { bash "$CC" thaw >/dev/null 2>&1; ping_route del; say "x5: routes removed, buyer thawed"; }
trap cleanup EXIT

say "x5: the leaf of the payer's class, the default pfifo against fq_codel (demand $DEMAND B/s, shaped $WANT)"
ph=$(bash "$W" "$GW" status 2>/dev/null | awk '/^phase:/{print $2; exit}'); [ "$ph" = ARMED ] || die "the lease is not ARMED (phase ${ph:-none})"
systemctl is-active --quiet tg-v2-buyer.scope 2>/dev/null && die "the wire buyer is running: stop it first ($CC stop)"

ping_route add
bash "$CC" restart "$DEMAND" >/dev/null 2>&1
say "purchase: $(gwclass shaped_rate "$WANT" "$WAIT") ($(date +%T))"
idle=$(ping_buyer 20); say "idle, no download (20 pings): N p50 p95 max = $idle"; echo "$idle" > "$O/lat-idle.txt"
leaf dump default-before | sed 's/^/   /'

# The undo step before the leaf. At a revert it runs before the gateway's own step, while tc is installed;
# the gateway's root qdisc takes its leaves with it anyway.
bash "$W" "$GW" add leafqdisc <<'EOF' || die "the undo step for the leaf is not registered"
# x5: fq_codel under the payer's classes goes, whether or not the root qdisc still stands
for c in $(tc class show dev br-lan 2>/dev/null | awk '/^class htb/{print $3}'); do tc qdisc del dev br-lan parent "$c" 2>/dev/null; done
exit 0
EOF

say "== 1. the default leaf"
load default pfifo
floor default default
say "== 2. fq_codel as the leaf"
leaf add fq-added | sed 's/^/   /'
load fq fq_codel
floor fq fq_codel readd
leaf del leaf-removed | sed 's/^/   /'

{
  echo "== x5 summary ($(date '+%F %T')): ping from the controller to the buyer through the gateway, N p50 p95 max in ms"
  echo "idle, no download:                     $(cat "$O/lat-idle.txt")"
  echo "default leaf, download at $DEMAND:  $(cat "$O/lat-default-load.txt")   download: $(cat "$O/pull-default.txt")"
  echo "fq_codel leaf, download at $DEMAND: $(cat "$O/lat-fq-load.txt")   download: $(cat "$O/pull-fq.txt")"
  echo "default leaf, session at the floor:   $(cat "$O/lat-default-floor.txt")   the class sent $(sent "$O/sent-default-floor.txt"); download: $(cat "$O/pull-default-floor.txt")"
  echo "fq_codel leaf, session at the floor:  $(cat "$O/lat-fq-floor.txt")   the class sent $(sent "$O/sent-fq-floor.txt"); download: $(cat "$O/pull-fq-floor.txt")"
  echo "fq_codel under the class during the fq_codel download: $(grep -c '^qdisc fq_codel' "$O/tc-fq-under-load.txt") qdisc   gateway seconds at the floor during the downloads: default leaf $(sed -n 's/^gateway seconds at the floor (shaped=4096) between log lines [0-9]* and [0-9]*: //p' "$O/dips-default-load.txt"), fq_codel leaf $(sed -n 's/^gateway seconds at the floor (shaped=4096) between log lines [0-9]* and [0-9]*: //p' "$O/dips-fq-load.txt")"
  echo "leaf removed at the end: $(grep -c '^qdisc fq_codel' "$O/tc-leaf-removed.txt") fq_codel qdisc left; undo step 0004-leafqdisc stays registered with the lease (nothing left for it to do)"
} | tee "$O/summary.txt"
say "x5 done: $O/summary.txt"
