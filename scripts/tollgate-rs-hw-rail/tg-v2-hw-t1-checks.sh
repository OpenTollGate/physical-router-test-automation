#!/usr/bin/env bash
# Runs ON ai-legion after tg-v2-hw-t1.sh stage. The T1 checks of the plan on real silicon, one
# PASS/FAIL line each. Exit status nonzero when any check failed. A section that cannot run in the
# chosen mode, or that needs the owner's word, says NOT RUN and is counted as skipped: never PASS.
#
# Usage: tg-v2-hw-t1-checks.sh ["0 1 2 3 4 5 6 8 9"]     (the sections as ONE argument)
# Env: CLIENT_MODE (node|ns, default node) selects the buyer: tg-v2-hw-nclctl.sh on the WiFi node
#      @@NODE_NAME@@, or T0's wire buyer (tg-v2-hw-clctl.sh in namespace tg-v2-buyer) as its stand-in.
#      Sections 6 and 7 and the ping of 4 need the node; in ns mode they are skipped or rerouted.
#      ALLOW_PORTAL_REBOOT=1 allows 8b (a REBOOT of the shared portal). Not run otherwise.
set -u
NODE="${NODE:-@@NODE@@}"
GW="${GW:-@@GW@@}"
MODE="${CLIENT_MODE:-node}"
G=/tmp/opencode/tg-v2-hw-gwctl.sh
NC=/tmp/opencode/tg-v2-hw-nclctl.sh
CC=/tmp/opencode/tg-v2-hw-clctl.sh
W=/tmp/opencode/tg-v2-hw-node.sh
KH=/tmp/opencode/tg-v2-hw/known_hosts_mesh
OPT="-o ConnectTimeout=8 -o BatchMode=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$KH -o LogLevel=ERROR"
DEMAND="${DEMAND:-2000000}"        # what the buyer wants, bytes a second (2.5 MB/s with the headroom)
RESERVED="${RESERVED:-2500000}"
DEMAND3="${DEMAND3:-10000000}"     # the 10 MB/s run of the plan (80 Mbit/s)
RESERVED3="${RESERVED3:-12500000}"
MINFLOW="${MINFLOW:-4096}"         # the gateway's access.minimum_flow.bytes_per_second
ORIGIN="${ORIGIN:-http://192.0.2.10:8080/blob}"
HOSTLEG="${HOSTLEG:-@@HOSTLEG@@}"
CONTROLLER="${CONTROLLER:-@@CONTROLLER@@}"   # this host's leg on the bay: the gateway's door
BUYSEC="${BUYSEC:-180}"            # seconds until the purchase must show at the gateway
SECTIONS="${1:-0 1 2 3 4 5 6 7 8 9}"
E=/tmp/opencode/tg-v2-hw/evidence/t1
EV="${EVIDENCE:-$(cat "$E/CURRENT" 2>/dev/null)}"
[ -n "$EV" ] && [ -d "$EV" ] || { echo "no run in progress ($E/CURRENT): tg-v2-hw-t1.sh stage first, or set EVIDENCE" >&2; exit 2; }
exec > >(tee "$EV/checks-$(date +%H%M%S).log") 2>&1

# The buyer, whichever it is. Every c_* line prints http=CODE bytes=N speed_Bps=S on its first line.
case "$MODE" in
  node) CLIENT="${CLIENT_IP:-$NODE}"
        c_start()   { NODE="$NODE" GW="$GW" bash "$NC" start "${1:-$DEMAND}" 2>&1; }
        c_stop()    { NODE="$NODE" GW="$GW" bash "$NC" stop 2>&1; }
        c_restart() { NODE="$NODE" GW="$GW" bash "$NC" restart "${1:-$DEMAND}" 2>&1; }
        c_pull()    { NODE="$NODE" GW="$GW" bash "$NC" pull "${1:-10}" 2>&1; }
        c_uplink()  { NODE="$NODE" GW="$GW" bash "$NC" uplink "${1:-40}" 2>&1; } ;;
  ns)   CLIENT="${CLIENT_IP:-@@CLIENT@@}"
        c_start()   { bash "$CC" start "${1:-$DEMAND}" 2>&1; }
        c_stop()    { bash "$CC" stop 2>&1; }
        c_restart() { bash "$CC" stop >/dev/null 2>&1; bash "$CC" start "${1:-$DEMAND}" 2>&1; }
        c_pull()    { bash "$CC" pull "${1:-20}" 2>&1; }
        c_uplink()  { bash "$CC" uplink "${1:-10}" 2>&1; } ;;
  *) echo "CLIENT_MODE must be node or ns"; exit 2 ;;
esac

pass=0; fail=0; skip=0; CAP=""
ok()  { echo "PASS: $*"; pass=$((pass+1)); }
bad() { echo "FAIL: $*"; fail=$((fail+1)); }
sk()  { echo "NOT RUN: $*"; skip=$((skip+1)); }
eq()  { if [ "$3" = "$2" ]; then ok "$1 = $3"; else bad "$1: got '$3', wanted '$2'"; fi; }
gt()  { if [ "${3:-x}" -gt "$2" ] 2>/dev/null; then ok "$1: $3 > $2"; else bad "$1: '$3' is not > $2"; fi; }
lt()  { if [ "${3:-x}" -lt "$2" ] 2>/dev/null; then ok "$1: $3 < $2"; else bad "$1: '$3' is not < $2"; fi; }
want() { if [ "$2" = 0 ]; then ok "$1"; else bad "$1"; fi; }
mb() { printf '%d.%02d MB/s' $(( $1 / 1000000 )) $(( ($1 % 1000000) / 10000 )); }
gpeer() { "$G" peer "$1" 2>/dev/null; }
in_set() { "$G" nft 2>/dev/null | grep -A2 "set $1 " | grep -q "$CLIENT"; }
parse_pull() {  # FILE -> CODE BYTES SPEED
  local out; out=$(head -1 "$1")
  CODE=${out#http=}; CODE=${CODE%% *}
  BYTES=${out#*bytes=}; BYTES=${BYTES%% *}; BYTES=${BYTES:-0}
  SPEED=${out#*speed_Bps=}; SPEED=${SPEED%% *}; SPEED=${SPEED%%.*}; SPEED=${SPEED:-0}
}
pull() {  # SECONDS -> CODE BYTES SPEED (a download from the origin through the gateway)
  local f; f=$(mktemp /tmp/tg-v2-pull.XXXXXX)
  c_pull "${1:-10}" > "$f"; parse_pull "$f"; echo "  ${1:-10} s pull: $(head -1 "$f")"; rm -f "$f"
}
pstats() {  # ping output on stdin -> "N p50 p95 max" in ms
python3 -c '
import re, sys
t = sorted(float(m) for m in re.findall(r"time=([0-9.]+) ms", sys.stdin.read()))
if not t:
    print("0 - - -")
else:
    q = lambda p: t[min(len(t) - 1, int(p * len(t)))]
    print(len(t), q(0.5), q(0.95), t[-1])'; }
ping_buyer() {  # COUNT -> "N p50 p95 max" : from the controller to the buyer's address
  local r; r=$(ping -i 0.2 -c "$1" -W 2 "$CLIENT" 2>/dev/null | pstats); echo "$r"; }
ping_route() {  # the wire stand-in sits behind the gateway (macvlan vepa): the controller reaches it through the
  # portal, and it answers through the portal too (a vepa child cannot reach its parent directly)
  [ "$MODE" = ns ] || return 0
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
capacity() {  # what the path carries with no session (the plan's "the radio's capacity"): CODE BYTES SPEED
  echo "  (capacity: no buyer session, an unshaped ${CAPSEC:-8} s pull)"
  c_stop >/dev/null 2>&1
  i=0; while [ $i -lt 30 ]; do [ -z "$(gpeer access)" ] && break; sleep 1; i=$((i+1)); done
  pull "${CAPSEC:-8}"; CAP=$SPEED
  eq "capacity http code" 200 "$CODE"
  if [ "${CAP:-0}" -gt 6000000 ]; then ok "capacity > 6 MB/s: a path that can show shaping"; else echo "  NOTE capacity $(mb "${CAP:-0}") is below 6 MB/s: the 2.5 MB/s run still shows shaping, the 10 MB/s run is capacity-bound"; fi
}
node_arm() {  # (re)arm the node's lease and push the buyer: what stage_node did
  local out
  out=$(TGN_TO=150 bash "$W" "$NODE" arm "${LEASE:-1200}" "${MAX:-3600}" "$GW" 2>&1) || { bad "node: arm after the reboot: $out"; return 1; }
  out=$(NODE="$NODE" GW="$GW" bash "$NC" push 2>&1) || { bad "node: buyer push after the reboot: $out"; return 1; }
  bash "$W" "$NODE" keeper stop t1node >/dev/null 2>&1; bash "$W" "$NODE" keeper start t1node "${KEEP:-300}" >/dev/null 2>&1
}

for n in $SECTIONS; do
case "$n" in
0)
  echo "== 0. what the path carries with no session (the radio's capacity for the node, the wire for the stand-in)"
  capacity
  ;;
1)
  echo "== 1. the demand becomes a purchase over the ${MODE/node/mesh link} and the purchase a shaped rate"
  t0=$SECONDS
  c_start "$DEMAND" >/dev/null 2>&1
  "$G" wait shaped_rate "$RESERVED" "$BUYSEC" >/dev/null; want "the gateway shaped the buyer to $RESERVED within $BUYSEC s" $?
  echo "  purchase settled $(( SECONDS - t0 ))s after the buyer came up"
  eq "gateway shaped_rate" "$RESERVED" "$(gpeer shaped_rate)"
  eq "gateway reserved_rate" "$RESERVED" "$(gpeer reserved_rate)"
  eq "gateway access" active "$(gpeer access)"
  eq "gateway session phase" established "$(gpeer phase)"
  gt "gateway budget_expires_in_ms" 0 "$(gpeer budget_expires_in_ms)"
  if [ "$MODE" = ns ]; then
    eq "client bought_reserved_rate" "$RESERVED" "$(bash "$CC" peer bought_reserved_rate 2>/dev/null)"
    bash "$CC" peer reported_balance 2>/dev/null | python3 -c 'import json,sys
try:
    sys.exit(0 if int(json.load(sys.stdin)["remaining"]) > 0 else 1)
except Exception:
    sys.exit(1)'; want "client heard a Balance with budget left" $?
  else
    echo "  (the node has no socat: its own snapshot is not readable; the gateway's view above is the evidence)"
  fi
  ;;
2)
  echo "== 2. a download at 2.5 MB/s (20 Mbit/s): measured at the buyer, counted at the gateway"
  [ "$CAP" ] || { c_stop >/dev/null 2>&1; capacity; }
  [ "$(gpeer shaped_rate)" = "$RESERVED" ] || { c_start "$DEMAND" >/dev/null 2>&1; "$G" wait shaped_rate "$RESERVED" "$BUYSEC" >/dev/null; }
  want "paying before the download" $?
  if [ "$MODE" = ns ]; then bash "$CC" route 2>/dev/null | head -1 | grep -q "via $GW"; want "client routes to the origin through the gateway" $?; fi
  before=$(gpeer to_payer); b0=$SECONDS
  pull 20
  eq "download http code" 200 "$CODE"
  if [ "${CAP:-0}" -gt 3100000 ]; then
    gt "download bytes (20 s at 1.5 MB/s would be 30 MB)" 30000000 "$BYTES"
    lt "download speed (< 6 MB/s: something is shaping)" 6000000 "$SPEED"
    gt "download speed (> 1.5 MB/s: it gets what it paid for)" 1500000 "$SPEED"
  else
    echo "  NOTE the path carries only $(mb "${CAP:-0}") unshaped, less than the 2.5 MB/s reserved: shaping cannot show here"
    gt "download bytes (20 s at half the reserved rate would be 25 MB)" 25000000 "$BYTES"
    lt "download speed (not above the path's capacity)" $(( ${CAP:-0} * 13 / 10 )) "$SPEED"
  fi
  counted=$(( $(gpeer to_payer) - ${before:-0} ))
  gt "gateway counted the download (to_payer grew by >= 90% of $BYTES)" $(( BYTES * 9 / 10 )) "$counted"
  "$G" tc 2>/dev/null | grep -q "rate 20Mbit ceil 20Mbit"; want "tc class at 20 Mbit/s (2.5 MB/s x 8)" $?
  in_set allowed; want "client address in nft set allowed" $?
  in_set known;   want "client address in nft set known" $?
  ;;
3)
  echo "== 3. the same at 10 MB/s (80 Mbit/s), against the path's capacity"
  [ "$CAP" ] || { c_stop >/dev/null 2>&1; capacity; }
  c_restart "$DEMAND3" >/dev/null 2>&1
  "$G" wait shaped_rate "$RESERVED3" "$BUYSEC" >/dev/null; want "gateway shaped the buyer to $RESERVED3 within $BUYSEC s" $?
  eq "gateway reserved_rate" "$RESERVED3" "$(gpeer reserved_rate)"
  before=$(gpeer to_payer)
  pull 20
  eq "download http code" 200 "$CODE"
  echo "  unshaped capacity of the path: $(mb "${CAP:-0}"); download at 10 MB/s demand: $(mb "$SPEED")"
  if [ "${CAP:-0}" -gt 13000000 ]; then
    gt "download speed (> 6 MB/s)" 6000000 "$SPEED"
    lt "download speed (< 16 MB/s: shaped near the 12.5 MB/s reserved)" 16000000 "$SPEED"
    "$G" tc 2>/dev/null | grep -q "rate 100Mbit ceil 100Mbit"; want "tc class at 100 Mbit/s (12.5 MB/s x 8)" $?
  else
    echo "  NOTE capacity-bound: the path carries $(mb "${CAP:-0}"), less than the 12.5 MB/s reserved, so the radio (or the wire) is the bottleneck here, not the shaper"
    gt "download speed (> 6 MB/s where the path allows)" 6000000 "$SPEED"
    ge_cap=$(( ${CAP:-0} * 7 / 10 )); gt "download speed (>= 70% of the capacity: $(mb "$ge_cap"))" "$ge_cap" "$SPEED"
  fi
  counted=$(( $(gpeer to_payer) - ${before:-0} ))
  gt "gateway counted the download (to_payer grew by >= 90% of $BYTES)" $(( BYTES * 9 / 10 )) "$counted"
  echo "  router during the 10 MB/s run: $("$G" status 2>/dev/null | grep 'router load' | cut -c1-120)"
  ;;
4)
  echo "== 4. latency while the saturated download runs (ping from the controller to the buyer: p50 / p95 / max)"
  [ "$MODE" = node ] || ping_route add
  c_restart "$DEMAND3" >/dev/null 2>&1; "$G" wait shaped_rate "$RESERVED3" "$BUYSEC" >/dev/null
  idle=$(ping_buyer 20); echo "  idle (20 pings): $idle"
  f=$(mktemp /tmp/tg-v2-pull.XXXXXX); c_pull 30 > "$f" & pp=$!
  sleep 6; load=$(ping_buyer 60); echo "  under the download (60 pings): $load"
  wait "$pp" 2>/dev/null; parse_pull "$f"; rm -f "$f"
  [ "$MODE" = node ] || ping_route del
  echo "  the download meanwhile: http $CODE, $(mb "$SPEED") (capacity $(mb "${CAP:-0}") )"
  set -- $idle; i50=${2:-0}; set -- $load; n=${1:-0}; l50=${2:-0}; l95=${3:-0}; lmx=${4:-0}
  if [ "$n" -lt 50 ]; then bad "under load only $n of 60 pings came back (idle $idle; load $load)"
  elif python3 -c "import sys; sys.exit(0 if float('$l95') - float('$i50') < 200 else 1)"; then ok "no bufferbloat: p95 under load ${l95} ms against p50 ${i50} ms idle (p50 ${l50}, max ${lmx} ms)"
  else bad "bufferbloat: p95 under load ${l95} ms against p50 ${i50} ms idle (p50 ${l50}, max ${lmx} ms)"; fi
  ;;
5)
  echo "== 5. uplink: metered at the gateway, carried by the ${MODE/node/mesh link}"
  c_restart "$DEMAND" >/dev/null 2>&1; "$G" wait shaped_rate "$RESERVED" "$BUYSEC" >/dev/null; want "buyer paying" $?
  before=$(gpeer from_payer)
  up=$(c_uplink); echo "  uplink: $(head -1 <<<"$up")"
  UB=$(head -1 <<<"$up"); UB=${UB#*bytes=}; UB=${UB%% *}; UB=${UB:-0}
  UC=$(head -1 <<<"$up"); UC=${UC#http=}; UC=${UC%% *}
  eq "uplink http code (the sink took it all)" 200 "$UC"
  gt "uplink bytes (> 15 MB: not blocked by the gate)" 15000000 "$UB"
  grew=$(( $(gpeer from_payer) - ${before:-0} ))
  gt "gateway counted the uplink (from_payer grew by >= 90% of $UB)" $(( UB * 9 / 10 )) "$grew"
  ;;
6)
  echo "== 6. the node reboots mid-session: its budget is gone with the RAM, it re-buys on return"
  if [ "$MODE" != node ]; then sk "6: no node in ns mode (the wire stand-in is not a mesh node that reboots)"; continue; fi
  c_restart "$DEMAND" >/dev/null 2>&1; "$G" wait shaped_rate "$RESERVED" "$BUYSEC" >/dev/null; want "paying before the reboot" $?
  came=$("$G" logs 2000 2>/dev/null | grep -c 'came back to its budget')
  t0=$SECONDS
  echo "  rebooting the node: $(TGN_TO=20 bash "$W" "$NODE" run 'sync; reboot' 2>&1 | tail -1 | cut -c1-120) (the connection dies with it)"
  i=0; while [ $i -lt 72 ]; do sleep 5; i=$((i+1)); T=8; if timeout 10 ssh $OPT "root@$NODE" 'echo up' </dev/null 2>/dev/null | grep -qx up; then break; fi; done
  back=$(( SECONDS - t0 ))
  [ $i -lt 72 ] && ok "node back by ssh after ${back}s" || bad "node not back by ssh within $(( 72 * 5 ))s"
  s=$(timeout 20 ssh $OPT "root@$NODE" 'ls -d /tmp/tg-v2 /tmp/tg-v2-lease 2>&1 | tr "\n" ";"; echo "uptime $(cut -d. -f1 /proc/uptime)s"' </dev/null 2>&1)
  echo "  after the reboot: $s"
  grep -q "No such file" <<<"$s" && ! grep -q "^/tmp/tg-v2" <<<"$s" && ok "nothing of ours on the node after the reboot (RAM only)" || bad "something of ours is on the node after the reboot: $s"
  i=0; while [ $i -lt 12 ]; do TGN_TO=60 bash "$W" "$NODE" push >/dev/null 2>&1 && break; sleep 5; i=$((i+1)); done
  node_arm || continue
  c_start "$DEMAND" >/dev/null 2>&1
  "$G" wait shaped_rate "$RESERVED" "$BUYSEC" >/dev/null; want "the node bought again after the reboot (gateway carries it at $RESERVED again, $(( SECONDS - t0 ))s after the reboot command)" $?
  came2=$("$G" logs 2000 2>/dev/null | grep -c 'came back to its budget')
  if [ "${came2:-0}" -gt "${came:-0}" ]; then echo "  NOTE the gateway says 'a payer came back to its budget': the node was back inside its 30 s budget window, so this run does not show the re-buy"; else ok "a fresh purchase, not a return to the old budget (no new 'came back to its budget' line: the old one expired)"; fi
  pull 10; eq "download after the reboot http code" 200 "$CODE"; gt "download after the reboot (> 1.5 MB/s)" 1500000 "$SPEED"
  ;;
7)
  echo "== 7. mesh channel or width change mid-session"
  sk "7: changes the shared portal's radio (mesh11sd/wireless on @@PORTAL_NAME@@): not without the owner's word, and it needs the radio-lab harness (conwrt-bench data/bench/radiolab-20261207/harness)"
  ;;
8)
  echo "== 8. the gateway restarts: the buyer is carried again; the gap is measured"
  c_restart "$DEMAND" >/dev/null 2>&1; "$G" wait shaped_rate "$RESERVED" "$BUYSEC" >/dev/null; want "paying before the restart" $?
  t0=$SECONDS; "$G" restart >/dev/null 2>&1; tg=$(( SECONDS - t0 ))
  "$G" wait shaped_rate "$RESERVED" "$BUYSEC" >/dev/null; want "buyer carried at its rate again, $(( SECONDS - t0 ))s after the restart began (the gateway was back at ${tg}s)" $?
  pull 10; eq "download after the gateway restart http code" 200 "$CODE"; gt "download after the gateway restart (> 1.5 MB/s)" 1500000 "$SPEED"
  if [ "${ALLOW_PORTAL_REBOOT:-0}" = 1 ]; then sk "8b: the portal reboot variant is not scripted yet (a reboot also ends the lease's RAM state, so it is a reset in itself)"
  else sk "8b: a REBOOT of the gateway's router (the shared portal) would show that RAM-only budgets mean a re-buy and measure that gap: not run, shared mesh infrastructure, needs the owner's word (ALLOW_PORTAL_REBOOT=1 and a script)"; fi
  ;;
9)
  echo "== 9. a session that buys nothing is held at the floor, not thrown off"
  c_restart 0 >/dev/null 2>&1
  "$G" wait shaped_rate "$MINFLOW" "$BUYSEC" >/dev/null; want "unpaid session shaped to its floor ($MINFLOW B/s)" $?
  echo "  unpaid: access=$(gpeer access) shaped_rate=$(gpeer shaped_rate)"
  in_set known; want "unpaid client known (it has a session)" $?
  in_set allowed; aset=$?
  if [ "$MINFLOW" -gt 0 ]; then
    want "unpaid client in the allowed set (carried at the floor)" "$aset"
    pull 10; eq "unpaid download http code (carried at the floor)" 200 "$CODE"
    lt "unpaid download bytes (< 15 kB per second)" 150000 "$BYTES"
    gt "unpaid download bytes (not dropped either: >= 2 kB per second)" 20000 "$BYTES"
  else
    [ "$aset" -eq 0 ] && bad "unpaid client in the allowed set" || ok "unpaid client not in the allowed set"
    pull 10; eq "unpaid download http code (dropped: no answer at all)" 000 "$CODE"; eq "unpaid download bytes" 0 "$BYTES"
  fi
  ;;
*) echo "NOT RUN: unknown section $n"; skip=$((skip+1)) ;;
esac
done
echo "== $pass passed, $fail failed, $skip not run (mode $MODE; evidence $EV)"
[ "$fail" -eq 0 ]
