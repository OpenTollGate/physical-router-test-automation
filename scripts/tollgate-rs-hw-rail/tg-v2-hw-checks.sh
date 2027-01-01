#!/usr/bin/env bash
# Runs ON ai-legion with the gateway (@@PORTAL_NAME@@), the buyer (namespace tg-v2-buyer) and the
# origin up. The rust-v2 checks on real silicon (plan tier T0), one PASS/FAIL line each.
#
# The gateway is read through its FIRST peer: one paying session at a time (tg-v2-hw-8h-E17.sh, which
# runs this suite in the 8-hour session, sees to it that b1's is the only one).
#
# Mirrors tollgate-rs testing/purchase and testing/forwarding against the portal's real kernel
# forwarding path. Exit status is nonzero when any check failed.
#
# Usage: tg-v2-hw-checks.sh "1 2 3 4 5 6 7 8"    (the sections as ONE argument)
#   MINFLOW  the gateway's access.minimum_flow.bytes_per_second; 0 when the
#            gateway has no floor (what sections 4 and 5 expect of a session
#            that is not paying: carried slowly, or dropped)
#   STRANGER_WAIT  seconds before section 7 expects a stopped client's address to be a
#            stranger's: 0 (at once) on master; 125 or more on a gateway that parks a
#            departed payer (the address stays shut for 120 s — plan v2 §4a), whose
#            section 7 then reads the park itself
set -u
R=${TG_HW_HOME:-/tmp/opencode}   # TG_HW_HOME: the rehearsal keeps its stacks under another directory
G=$R/tg-v2-hw-gwctl.sh
C=$R/tg-v2-hw-clctl.sh
DEMAND="${DEMAND:-2000000}"      # what the buyer wants, bytes a second
RESERVED="${RESERVED:-2500000}"  # demand plus the default 25% headroom
MINFLOW="${MINFLOW:-4096}"       # the gateway's access.minimum_flow.bytes_per_second
CLIENT="${CLIENT:-@@CLIENT@@}"
GWIP="${GWIP:-@@GW@@}"
ORIGIN="${ORIGIN:-http://192.0.2.10:8080/blob}"
HOSTLEG="${HOSTLEG:-@@HOSTLEG@@}"
SECTIONS="${1:-1 2 3 4 5 6 7 8}"
STRANGER_WAIT="${STRANGER_WAIT:-0}"

pass=0; fail=0
ok()  { echo "PASS: $*"; pass=$((pass+1)); }
bad() { echo "FAIL: $*"; fail=$((fail+1)); }
eq()  { if [ "$3" = "$2" ]; then ok "$1 = $3"; else bad "$1: got '$3', wanted '$2'"; fi; }
gt()  { if [ "${3:-x}" -gt "$2" ] 2>/dev/null; then ok "$1: $3 > $2"; else bad "$1: '$3' is not > $2"; fi; }
lt()  { if [ "${3:-x}" -lt "$2" ] 2>/dev/null; then ok "$1: $3 < $2"; else bad "$1: '$3' is not < $2"; fi; }
want() { if [ "$2" = 0 ]; then ok "$1"; else bad "$1"; fi; }
gpeer() { $G peer "$1" 2>/dev/null; }
in_set() { $G nft 2>/dev/null | grep -A2 "set $1 " | grep -q "$CLIENT"; }
parse_pull() {  # FILE -> CODE BYTES SPEED
  local out; out=$(head -1 "$1")
  CODE=${out#http=}; CODE=${CODE%% *}
  BYTES=${out#*bytes=}; BYTES=${BYTES%% *}; BYTES=${BYTES:-0}
  SPEED=${out#*speed_Bps=}; SPEED=${SPEED%% *}; SPEED=${SPEED%%.*}; SPEED=${SPEED:-0}
}
cpull() {  # SECONDS -> CODE BYTES SPEED (a download from the origin through the gateway)
  local f; f=$(mktemp /tmp/tg-v2-pull.XXXXXX)
  $C pull "${1:-10}" > "$f" 2>/dev/null; parse_pull "$f"; rm -f "$f"
}
budget_left() {  # bytes of budget the gateway keeps on disk for its payers
  $G budgets 2>/dev/null | python3 -c '
import json, sys
text = sys.stdin.read()
body = text[text.index("{"):text.rindex("}") + 1] if "{" in text else "{}"
kept = json.loads(body)
values = kept.values() if isinstance(kept, dict) else []
print(sum(int(v.get("remaining", 0)) if isinstance(v, dict) else int(v) for v in values))'
}
budget_secs() {  # seconds until the kept budget's deadline: the record is rewritten only at each
  # renewal, so `remaining` is stale between writes and the deadline is the true clock
  $G budgets 2>/dev/null | python3 -c '
import json, sys, time
text = sys.stdin.read()
body = text[text.index("{"):text.rindex("}") + 1] if "{" in text else "{}"
kept = json.loads(body)
now = time.time()
left = [int(v.get("deadline_unix_ms", 0)) / 1000 - now for v in kept.values() if isinstance(v, dict)]
print(int(max(left)) if left else 0)'
}
has_balance() { $C peer reported_balance 2>/dev/null | python3 -c '
import json, sys
try:
    sys.exit(0 if int(json.load(sys.stdin)["remaining"]) > 0 else 1)
except Exception:
    sys.exit(1)'; }
floor_or_drop() {  # what a session at rate 0 gets: carried at the floor, or dropped. $1 = seconds, $2 = label
  in_set allowed; local in=$?   # at once: an `if [ … ]` that comes between overwrites $?
  if [ "$MINFLOW" -gt 0 ]; then
    # The floor is a rate, not a level, so the gate stays open: carried slowly, not dropped.
    want "$2 client in the allowed set (carried at the floor)" "$in"
    cpull "$1"; echo "  $1 s pull while $2: http $CODE, $BYTES bytes, $SPEED B/s"
    eq "$2 download http code (carried at the floor)" 200 "$CODE"
    lt "$2 download bytes (< 15 kB per second)" $(( 15000 * $1 )) "$BYTES"
    gt "$2 download bytes (not dropped either: >= 2 kB per second)" $(( 2000 * $1 )) "$BYTES"
  else
    if [ "$in" -eq 0 ]; then bad "$2 client in the allowed set"; else ok "$2 client not in the allowed set"; fi
    cpull "$1"; echo "  $1 s pull while $2: http $CODE, $BYTES bytes"
    eq "$2 download http code (dropped: no answer at all)" 000 "$CODE"
    eq "$2 download bytes" 0 "$BYTES"
  fi
}
router_busy() { ssh -o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR "root@$GWIP" 'echo "load $(cut -d" " -f1-3 /proc/loadavg)"; top -bn1 2>/dev/null | sed -n "1,3p;6,13p"' </dev/null | tr -s ' '; }

for n in $SECTIONS; do
case "$n" in
1)
  echo "== 1. demand becomes a purchase, and a purchase a shaped rate"
  t0=$SECONDS
  $G wait shaped_rate "$RESERVED" 90 >/dev/null || bad "the gateway never shaped the buyer to $RESERVED"
  echo "  purchase settled $(( SECONDS - t0 ))s after the buyer came up"
  eq "gateway shaped_rate" "$RESERVED" "$(gpeer shaped_rate)"
  eq "gateway reserved_rate" "$RESERVED" "$(gpeer reserved_rate)"
  eq "gateway access" active "$(gpeer access)"
  eq "gateway session phase" established "$(gpeer phase)"
  eq "client bought_reserved_rate" "$RESERVED" "$($C peer bought_reserved_rate)"
  gt "gateway budget_expires_in_ms" 0 "$(gpeer budget_expires_in_ms)"
  has_balance; want "client heard a Balance with budget left" $?
  ;;
2)
  echo "== 2. a real download through the gateway, timed (and what it costs the portal)"
  $C route 2>/dev/null | head -1 | grep -q "via $GWIP" ; want "client routes to the origin through the gateway" $?
  before=$(gpeer to_payer)
  f=$(mktemp /tmp/tg-v2-pull.XXXXXX)
  $C pull 20 > "$f" 2>/dev/null & ppid_=$!
  sleep 10; router_busy | sed 's/^/  router mid-pull: /'
  wait "$ppid_" 2>/dev/null; parse_pull "$f"; rm -f "$f"
  echo "  20 s pull: http $CODE, $BYTES bytes, $SPEED B/s"
  eq "download http code" 200 "$CODE"
  gt "download bytes (20 s at 1.5 MB/s would be 30 MB)" 30000000 "$BYTES"
  lt "download speed (< 6 MB/s: something is shaping)" 6000000 "$SPEED"
  gt "download speed (> 1.5 MB/s: it gets what it paid for)" 1500000 "$SPEED"
  gt "gateway nftables to_payer counter" 1000000 "$(gpeer to_payer)"
  # Counted in the kernel: most of what arrived was drawn against the budget.
  counted=$(( $(gpeer to_payer) - ${before:-0} ))
  gt "gateway counted the download (to_payer grew by >= 90% of $BYTES)" $(( BYTES * 9 / 10 )) "$counted"
  $G tc 2>/dev/null | grep -q "rate 20Mbit ceil 20Mbit"; want "tc class at 20 Mbit/s (2.5 MB/s x 8)" $?
  in_set allowed; want "client address in nft set allowed" $?
  in_set known;   want "client address in nft set known" $?
  ;;
3)
  echo "== 3. the budget outlives the session and a restart of the gateway"
  # The kept budget is thirty seconds of the reserved rate with an ABSOLUTE deadline
  # (tollgate-net/src/budgets.rs: a record past its deadline is dropped when read). So the
  # round trip has to fit in what is left when the client goes. Upstream's docker test is
  # fast enough to ignore that; a stop, a restart and a start on an ARM router are not
  # (first run: 10 s of budget left, the client back too late, a fresh purchase instead).
  # Sync to a renewal: the record is rewritten only then (deadline_unix_ms jumps ~30 s), so
  # leave as soon as the time to its deadline is at its maximum.
  [ "$(gpeer shaped_rate)" = "$RESERVED" ] || { $C start "$DEMAND" >/dev/null 2>&1; $G wait shaped_rate "$RESERVED" 90 >/dev/null; }
  want "paying before the round trip" $?
  i=0; while [ $i -lt 50 ]; do secs=$(budget_secs); [ "${secs:-0}" -ge 28 ] && break; sleep 1; i=$((i+1)); done
  echo "  renewal seen after ${i}s: $(budget_left) bytes on disk, ${secs} s to its deadline"
  [ "${secs:-0}" -ge 28 ]; want "synced to a renewal (${secs} s to the deadline)" $?
  t0=$SECONDS
  $C stop >/dev/null 2>&1; ts=$(( SECONDS - t0 ))
  $G restart >/dev/null 2>&1; tr=$(( SECONDS - t0 ))
  left=$(budget_left); tb=$(( SECONDS - t0 ))
  echo "  client stopped at ${ts}s, gateway back at ${tr}s, budget read at ${tb}s: $left bytes on disk, $(( ${secs:-0} - tb )) s to its deadline"
  gt "budget kept on disk across the gateway's restart" 0 "$left"
  $C start "$DEMAND" >/dev/null 2>&1; tc=$(( SECONDS - t0 ))
  echo "  client up at ${tc}s, i.e. with about $(( ${secs:-0} - tc )) s of the kept budget's window left"
  $G logs 400 2>/dev/null | grep -q "a payer came back to its budget"; want "gateway log: 'a payer came back to its budget' (client back at ${tc}s)" $?
  $G wait shaped_rate "$RESERVED" 90 >/dev/null; want "client carried again at what it reserves" $?
  $G logs 400 2>/dev/null | grep "a payer came back" | sed -E 's/^\[prta-hw0\] [0-9TZ:.-]+ +INFO tollgate_net::node: /  gateway log: /'
  ;;
4)
  echo "== 4. a session that buys nothing is held at the floor, not thrown off"
  $C restart 0 >/dev/null 2>&1
  $G wait shaped_rate "$MINFLOW" 60 >/dev/null; want "unpaid session shaped to its floor ($MINFLOW B/s)" $?
  echo "  unpaid: access=$(gpeer access) shaped_rate=$(gpeer shaped_rate)"
  in_set known; want "unpaid client known (it has a session)" $?
  floor_or_drop 10 unpaid
  ;;
5)
  echo "== 5. the budget runs out under a node that renews nothing, and comes back"
  $C restart "$DEMAND" >/dev/null 2>&1
  $G wait shaped_rate "$RESERVED" 60 >/dev/null; want "paying before the freeze" $?
  $C freeze >/dev/null 2>&1
  $G wait shaped_rate "$MINFLOW" 90 >/dev/null; want "lapsed session falls to its floor ($MINFLOW B/s: its budget ran out)" $?
  echo "  lapsed: access=$(gpeer access) shaped_rate=$(gpeer shaped_rate) budget_expires_in_ms=$(gpeer budget_expires_in_ms)"
  floor_or_drop 6 lapsed
  $C thaw >/dev/null 2>&1
  $G wait shaped_rate "$RESERVED" 90 >/dev/null; want "thawed node bought again; carried at what it reserves" $?
  ;;
6)
  echo "== 6. the node dies hard: the kernel's stale state holds until the node is back"
  $C restart "$DEMAND" >/dev/null 2>&1
  $G wait shaped_rate "$RESERVED" 60 >/dev/null; want "paying before the crash" $?
  $G kill9 2>&1 | sed 's/^/  /' > /tmp/tg-v2-hw-check6.out; cat /tmp/tg-v2-hw-check6.out
  grep -q "tollgate tables left: 1" /tmp/tg-v2-hw-check6.out; want "after SIGKILL the nftables table is still installed (no clean exit ran to remove it)" $?
  cpull 5; echo "  5 s pull with the node dead: http $CODE, $BYTES bytes, $SPEED B/s"
  eq "node dead: download still served from the kernel's stale state" 200 "$CODE"
  lt "node dead: still shaped (< 6 MB/s)" 6000000 "$SPEED"
  gt "node dead: still carried at its rate (> 1.5 MB/s)" 1500000 "$SPEED"
  # Respawn as procd would (the packaging init script's `respawn 3600 5 5`): 5 s apart, up to 5 tries.
  attempts=0; pid=""; out=""
  while [ $attempts -lt 5 ]; do
    sleep 5; attempts=$((attempts+1))
    out=$($G node 2>&1); pid=$(echo "$out" | sed -n 's/^node pid: //p')
    echo "  respawn attempt $attempts: pid=[${pid:-none}] $(echo "$out" | tail -2 | tr '\n' ';')"
    ssh -o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR "root@$GWIP" "grep -v '^\s*\$' /tmp/tg-v2/run/tollgated.log | tail -4 | sed 's/^/      log: /'" </dev/null
    [ -n "$pid" ] && break
  done
  [ "$attempts" -eq 1 ]; want "the FIRST respawn attempt installs the enforcer again (no gap in enforcement)" $?
  [ -n "$pid" ]; want "node back within procd's retry budget ($attempts attempt(s) of 5)" $?
  if [ -n "$pid" ]; then
    echo "$out" | grep -q "tollgate tables: 1"; want "respawned node: nftables table back" $?
    $G wait shaped_rate "$RESERVED" 90 >/dev/null; want "respawned node: client re-established, carried at its rate" $?
    $G tc 2>/dev/null | grep -q "rate 20Mbit ceil 20Mbit"; want "respawned node: the client's tc class back" $?
    cpull 8; echo "  8 s pull after the respawn: http $CODE, $BYTES bytes, $SPEED B/s"
    eq "after the respawn: download http code" 200 "$CODE"
    lt "after the respawn: shaped again (< 6 MB/s)" 6000000 "$SPEED"
  fi
  ;;
7)
  echo "== 7. a LAN device with no buyer session is not gated (the ip enforcer gates known peers only)"
  $G status 2>/dev/null | grep -q "nft tollgate table: 1" || { echo "  (node down: starting the gateway)"; $G start >/dev/null 2>&1; }
  $C stop >/dev/null 2>&1
  i=0; while [ $i -lt 60 ]; do [ -z "$(gpeer access)" ] && break; sleep 1; i=$((i+1)); done
  eq "gateway forgot the peer after the client stopped (${i}s)" "" "$(gpeer access)"
  in_set allowed; ina=$?
  in_set known; ink=$?
  if [ "$STRANGER_WAIT" -gt 0 ]; then
    # A gateway that parks (plan v2 §4a): out of the allowed set at once, still known for the park's
    # while (the gate drops for it), a stranger's again after it.
    want "parked client out of the allowed set" "$(( 1 - ina ))"
    if [ "$ink" -eq 0 ]; then ok "parked client still known (parked, not forgotten)"; else bad "parked client already forgotten"; fi
    echo "  waiting ${STRANGER_WAIT}s: the park over, the address is a stranger's again"
    i=0; while [ $i -lt "$STRANGER_WAIT" ]; do sleep 1; i=$((i+1)); done
    if in_set known; then bad "after the park the address is still known"; else ok "after the park the client is no longer known"; fi
  else
    if [ "$ink" -eq 0 ]; then bad "stopped client still in the known set"; else ok "stopped client no longer known"; fi
  fi
  $G nft 2>/dev/null | grep -q "chain forward"; want "gateway still has its forward chain (the node is up)" $?
  cpull 5; echo "  5 s pull with no session: http $CODE, $BYTES bytes, $SPEED B/s"
  eq "no session: download http code" 200 "$CODE"
  gt "no session: unshaped (> 6 MB/s)" 6000000 "$SPEED"
  echo "  (this is the unshaped capacity of the path; the 'shaping' bounds above read against it)"
  ;;
8)
  echo "== 8. the uplink is metered too; a paying buyer's neighbour is left alone"
  $C start "$DEMAND" >/dev/null 2>&1
  $G wait shaped_rate "$RESERVED" 90 >/dev/null; want "buyer paying" $?
  before=$(gpeer from_payer)
  up=$($C uplink 10 2>/dev/null | head -1); echo "  10 s uplink: $up"
  UB=${up#*bytes=}; UB=${UB%% *}; UB=${UB:-0}
  gt "uplink bytes (> 1.5 MB/s: not blocked by the gate)" 15000000 "$UB"
  grew=$(( $(gpeer from_payer) - ${before:-0} ))
  gt "gateway counted the uplink (from_payer grew by >= 90% of $UB)" $(( UB * 9 / 10 )) "$grew"
  # The bystander is this host's own stack on the same leg: no buyer, no session.
  ip route replace 192.0.2.10/32 via "$GWIP" dev "$HOSTLEG" 2>/dev/null
  b=$(curl -s --max-time 8 -o /dev/null -w 'http=%{http_code} bytes=%{size_download} speed_Bps=%{speed_download}' "$ORIGIN" 2>/dev/null)
  ip route del 192.0.2.10/32 2>/dev/null
  echo "  bystander 8 s pull while the buyer pays: $b"
  BC=${b#http=}; BC=${BC%% *}; BS=${b#*speed_Bps=}; BS=${BS%%.*}; BS=${BS:-0}
  eq "bystander download http code" 200 "$BC"
  gt "bystander unshaped (> 6 MB/s)" 6000000 "$BS"
  eq "buyer still held at its rate meanwhile" "$RESERVED" "$(gpeer shaped_rate)"
  $G nft 2>/dev/null | grep -A2 "set known " | grep -q "@@CONTROLLER@@"; [ $? -eq 0 ] && bad "bystander is in the known set" || ok "bystander not in the known set"
  ;;
esac
done
rm -f /tmp/tg-v2-hw-check6.out   # section 6's own capture: nothing of the suite stays on the controller
echo "== $pass passed, $fail failed"
[ "$fail" -eq 0 ]
