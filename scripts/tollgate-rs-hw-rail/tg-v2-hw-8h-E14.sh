#!/usr/bin/env bash
# BUDGET: 20
# EXPECT: exit 0 — the session's workload holds for the soak on V0: B1 and R download back to back at about their classes, B2 in its rhythm of 30 s on and 30 s off, B3 idle in its reserved class; every payer keeps its access, the portal's echoes to R are answered, the gateway's samples cover the window — and the findings are numbers: per payer the lapses, the floor's share, the surplus and the counter over what its downloads received, B3 what it was charged for nothing, the gateway's growth in memory
# E14 (plan v2 §6): the soak of the session's workload, on V0 — what E15 (V5, with events) is read
# against. Four payers at the plan's rates: B1 downloads back to back at 2.5 MB/s, B2 30 s on and
# 30 s off at 5 MB/s with the lead and window the product ships (1200 ms, 10 s), B3 idles in its
# 8 MB/s reserved class, and the radio payer downloads back to back at 2.5 MB/s. Around the window:
# a mark pair of the four payers (its money line), the gateway's sampler every 10 s, a heavy sample
# and the portal's echoes to R every minute (D4), the node's retransmission counters, the gateway's
# own log (a line per peer and second). The analyzer (tg-v2-hw-8h-e14-an.py) turns the files into
# numbers, payer by payer: the lapses (finding 6), the floor's share, the surplus (what was offered
# above the class — charged on V0), the counter over what the downloads received, and the gateway's
# growth in memory. Here they are recorded, not judged: exit 0 says the workload ran as planned, so
# that the numbers mean something. E15.sh execs this file on V5 with thresholds (HW8_SOAK_MAX_FLOOR_PCT,
# HW8_SOAK_MAX_SURPLUS_MS_PER_S: judged then) and with events (HW8_SOAK_EVENTS "20:b2restart
# 40:b3away 50:raway"): b2's node restarts under its rhythm (what the gateway keeps for it and what
# it holds survive, nothing charged for its time down beyond the window it had paid for, a download
# whole after it), b3 and r are away 30 s (out of the gateway's allowed set while away and still
# known — parked, not forgotten; nothing delivered to the address meanwhile; the class back at the
# return). The events' seconds are their own: they stretch the window, do not count against its budget,
# and raw/away.txt names them (`payer from to`) so that the analyzer leaves them out of a payer's duty:
# out of its denominator, and — by the pull logs' end= — out of a download that straddles one.
# Env: HW8_SOAK_SECS (900), HW8_SOAK_PULL_SECS (30), HW8_SOAK_SAMPLE_SECS (10), HW8_SOAK_MESH_SECS
#      (40: with a block's 20 echoes, a block a minute), HW8_SOAK_DEMANDS ("b1=2500000 b2=5000000
#      b3=8000000 r=2500000"), HW8_SOAK_B2_WINDOW_MS (10000), HW8_SOAK_B2_LEAD_MS (1200),
#      HW8_SOAK_EVENTS (none), HW8_SOAK_AWAY (30), HW8_SOAK_CLOSE (210: the seconds the end needs),
#      HW8_SOAK_MAX_FLOOR_PCT, HW8_SOAK_MAX_SURPLUS_MS_PER_S, HW8_SOAK_IDLE_MAX_B (1000000),
#      HW8_NEED_VARIANT (V0), HW8_BWAIT, HW8_RWAIT
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
AN=$R/tg-v2-hw-8h-e14-an.py
HAVE=$(cut -d' ' -f1 "$HW8_EXP/variant.txt" 2>/dev/null)
NEED=${HW8_NEED_VARIANT:-V0}
[ "$HAVE" = "$NEED" ] || hw8_setup_fail "variant ${HAVE:-unknown} — this experiment starts on $NEED (tg-v2-hw-8h.sh swap $NEED first)"
[ -s "$AN" ] || hw8_setup_fail "$AN is missing (the install puts it beside the library)"
SECS=${HW8_SOAK_SECS:-900}; EACH=${HW8_SOAK_PULL_SECS:-30}; STEPS=${HW8_SOAK_SAMPLE_SECS:-10}; GAP=${HW8_SOAK_MESH_SECS:-40}
AWAY=${HW8_SOAK_AWAY:-30}; EVENTS=${HW8_SOAK_EVENTS:-}; CLOSE=${HW8_SOAK_CLOSE:-210}
for n in "$SECS" "$EACH" "$STEPS" "$GAP" "$AWAY" "$CLOSE"; do
  case "$n" in ''|*[!0-9]*) hw8_setup_fail "the soak's seconds: '$n' is not a number" ;; esac
done
HZ=$(python3 -c 'import sys; print(f"{1 / int(sys.argv[1]):.6f}")' "$STEPS")   # the gateway's sampler: a sample every STEPS s
MAXFLOOR=${HW8_SOAK_MAX_FLOOR_PCT:-}; MAXSURPLUS=${HW8_SOAK_MAX_SURPLUS_MS_PER_S:-}
JUDGE=no; case "${MAXFLOOR}${MAXSURPLUS}" in '') ;; *) JUDGE=yes ;; esac
IDLEMAX=${HW8_SOAK_IDLE_MAX_B:-1000000}
case "$IDLEMAX" in ''|*[!0-9]*) hw8_setup_fail "HW8_SOAK_IDLE_MAX_B: '$IDLEMAX' is not a number" ;; esac
declare -A DEM=() CLS=()
DEMS=${HW8_SOAK_DEMANDS-b1=2500000 b2=5000000 b3=8000000 r=2500000}
for kv in $DEMS; do
  case "$kv" in b1=*|b2=*|b3=*|r=*) ;; *) hw8_setup_fail "HW8_SOAK_DEMANDS: '$kv' is not <payer>=<B/s>" ;; esac
  id=${kv%%=*}; d=${kv#*=}
  case "$d" in ''|*[!0-9]*) hw8_setup_fail "HW8_SOAK_DEMANDS: '$kv' is not <payer>=<B/s>" ;; esac
  DEM[$id]=$d; CLS[$id]=$(( d * 5 / 4 ))
done
for id in b1 b2 b3 r; do [ -n "${DEM[$id]:-}" ] || hw8_setup_fail "HW8_SOAK_DEMANDS names no demand for $id"; done
WIN=${HW8_SOAK_B2_WINDOW_MS:-10000}; LEAD=${HW8_SOAK_B2_LEAD_MS:-1200}
for n in "$WIN" "$LEAD"; do
  case "$n" in ''|*[!0-9]*) hw8_setup_fail "HW8_SOAK_B2_WINDOW_MS, HW8_SOAK_B2_LEAD_MS: '$n' is not a number of ms" ;; esac
done
EVMIN=() EVNAME=()
for ev in $EVENTS; do
  case $ev in *[!0-9:a-z]*) hw8_setup_fail "HW8_SOAK_EVENTS: '$ev' is not <minute>:<event>" ;; esac
  case $ev in *:b2restart|*:b3away|*:raway) ;; *) hw8_setup_fail "HW8_SOAK_EVENTS: '$ev' — b2restart, b3away or raway" ;; esac
  m=${ev%%:*}
  case $m in ''|0|*[!0-9]*) hw8_setup_fail "HW8_SOAK_EVENTS: '$ev' — the minute is not a number" ;; esac
  [ $(( m * 60 )) -lt "$SECS" ] || hw8_setup_fail "HW8_SOAK_EVENTS: '$ev' is past the end of the soak ($SECS s)"
  EVMIN+=("$m"); EVNAME+=("${ev#*:}")
done
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
over() {  # VALUE BASE → their ratio, '' when either is not a number
  case "${1:-x}${2:-x}" in *[!0-9]*) echo '' ;; *) python3 -c 'import sys; b = int(sys.argv[2]); print(f"{int(sys.argv[1]) / b:.4f}" if b else "")' "$1" "$2" ;; esac
}
nn() { hw8_num "$1" "${2:--}" ${3:+"$3"}; }   # a number of the digest, `-` when there is none
cnt() {  # out|retrans → one counter of the radio payer's /proc/net/snmp, as its sampler's `cnt` prints them
  local l
  l=$(rnc cnt </dev/null 2>/dev/null) || return 1
  awk -v k="$1" '{ for (i = 1; i < NF; i++) if ($i ~ /^T:[0-9]+$/) { if (k == "out") print substr($i, 3); else print $(i + 1); exit } }' <<<"$l"
}
GWLOGS='/tmp/tg-v2/log/tollgated.log /tmp/tg-v2/run/tollgated.log'
logmark() {  # the gateway's log, its lines so far (the first of its two places that exists)
  local m
  # shellcheck disable=SC2016   # $L is the portal's, inside the quotes
  m=$(gwr 'for L in /tmp/tg-v2/log/tollgated.log /tmp/tg-v2/run/tollgated.log; do [ -f "$L" ] || continue; wc -l < "$L"; exit; done; echo 0' 30 </dev/null | tail -n 1)
  case $m in ''|*[!0-9]*) echo 0 ;; *) echo "$m" ;; esac
}
gwlog() {  # FROM_LINE → raw/gw-link.log: the gateway's log from that line on
  gwr "for L in $GWLOGS; do [ -f \"\$L\" ] || continue; tail -n +$(( $1 + 1 )) \"\$L\"; break; done" 120 </dev/null > "$HW8_RAW/gw-link.log" 2>&1
  echo "lines $(wc -l < "$HW8_RAW/gw-link.log") from line $(( $1 + 1 ))"
}
hw8_require b1 b2 b3 r

# 1. b2 buys with the lead and window the product ships (the rail's stage writes 30 s and 300 ms)
hw8_props b2; Y=$HW8_DIR/tollgate.yaml
cp "$Y" "$HW8_RAW/buyer-b2-tollgate.yaml.before"
block() { awk '/^buying:/{on = 1; next} on && /^[^ \t]/{on = 0} on && NF' "$Y" | tr -s ' \t' ' ' | paste -sd';'; }
keyof() { awk -v k="$1" '/^buying:/{on = 1; next} on && /^[^ \t]/{on = 0} on && $1 == k {print $2; exit}' "$Y"; }
OLD=$(block); RES=$(keyof reserve:); BUD=$(keyof budget:)
B_WINDOW_MS=$WIN B_LEAD_MS=$LEAD ${RES:+B_RESERVE=$RES} ${BUD:+B_BUDGET=$BUD} hw8_by cfg b2 > "$HW8_RAW/cfg-b2.txt" 2>&1; rc=$?
hw8_rc "b2's buying block takes the lead and window the product ships ($LEAD ms, $WIN ms; before: $OLD)" "$rc" 0
hw8_has "… and its file says so" "$(block)" "window_ms: $WIN;.*renew_lead_ms: $LEAD"
restore_b2() { [ -e "$HW8_RAW/buyer-b2-tollgate.yaml.before" ] || return 0; cp "$HW8_RAW/buyer-b2-tollgate.yaml.before" "$Y" && rm -f "$HW8_RAW/buyer-b2-tollgate.yaml.before"; }   # whatever ends this script
trap 'restore_b2; hw8_finish' EXIT
# 2. the four payers at the plan's rates — three on the wire, the radio payer over the mesh
for id in b1 b2 b3; do
  hw8_buy "$id" "${DEM[$id]}"; rc=$?
  case $rc in 3|4) stop_on "$rc" ;; esac
  hw8_bool "$id: its stack is up and its class shows ($(( ${DEM[$id]} * 5 / 4 )) B/s)" "$rc" true
done
hw8_rstart "${DEM[r]}" > "$HW8_RAW/radio-start.out" 2>&1; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
cat "$HW8_RAW/radio-start.out"
rcls=${CLS[r]}
hw8_bool "r: its stack is up and its class shows ($rcls B/s)" "$rc" true

# 3. B2's rhythm — a download of EACH s, then EACH s without one — until its stop file
nap() {  # N STOPFILE: asleep N s, one at a time, until the file shows
  local i n=$1
  for ((i = 0; i < n; i++)); do [ -e "$2" ] && return 0; hw8_sleep 1 || return 1; done
  return 0
}
b2loop() {
  local n=0 ok=0 l
  : > "$HW8_RAW/pull-b2.log"; rm -f "$HW8_RAW/pull-b2.stop"
  while [ ! -e "$HW8_RAW/pull-b2.stop" ] && hw8_alive; do
# end= (the controller's clock): the analyzer tells by it the download that straddled an away event
    l=$(hw8_pull b2 b2 "$EACH"); echo "$l end=$(date +%s)" >> "$HW8_RAW/pull-b2.log"; n=$((n + 1))
    case "$l" in http=200*) ok=$((ok + 1)) ;; esac
    nap "$EACH" "$HW8_RAW/pull-b2.stop" || break
  done
  echo "pulls[b2]: $n downloads, $ok whole, $(awk '/^http=/{split($2, a, "="); b += a[2]} END{printf "%d", b}' "$HW8_RAW/pull-b2.log") bytes, in its rhythm of $EACH s on and $EACH s off"
}

# 4. the window: a mark pair of the four payers around it; inside it the gateway's sampler every STEPS s,
#    the portal's echoes to R and a heavy sample every GAP s (D4), B1 and R downloading back to back, B2
#    in its rhythm, B3 idle
hw8_meshpeers begin
out0=$(cnt out); ret0=$(cnt retrans)
l0=$(logmark)
HW8_MARK_WALLET=1 hw8_begin soak-a b1 b2 b3 r
hw8_gwsample_start soak "$HZ" 1
hw8_meshloop $(( SECS + 600 )) "$GAP"   # longer than the window (events stretch it): its stop file ends it
PTOTAL=$(( SECS + ${#EVMIN[@]} * (AWAY + ${HW8_BWAIT:-120} + EACH * 3 + 90) ))   # the events stretch the window: the downloads' bound with them
hw8_pullbg b1 b1 "$PTOTAL" "$EACH"
hw8_pullbg r r "$PTOTAL" "$EACH"
b2loop > "$HW8_RAW/pull-b2.out" 2>&1 &
HW8_JOBS["pull:b2"]=$!
SOAK0=$SECONDS
hw8_note "window: $SECS s from +$(( SOAK0 - HW8_T0 )) s — samples every $STEPS s, a mesh block every $(( GAP + 21 )) s, pulls of $EACH s, B2 $EACH s on and $EACH s off"

# 5. the events (E15's: none by default) and the window's clock: EVSECS is the time they took
EVSECS=0
listed() { tr -c '0-9.\n' ' ' <<<"$1" | grep -qwF -- "$2" && echo yes || echo no; }   # TEXT ADDRESS: an address among a set's elements
delta() {  # BASE NOW → NOW − BASE, `-` when either is not a number
  case "${1:-x}${2:-x}" in *[!0-9]*) echo - ;; *) echo $(( $2 - $1 )) ;; esac
}
ev_b2restart() {  # b2's node restarts under its rhythm (plan: its budget must survive)
  # A node that restarts keeps what a reboot leaves it: its budgets file under /var/lib. The rail's
  # stop for b2 removes it (every experiment starts clean), so it is put back while the node is
  # down; what lives under /run is gone, as after a reboot.
  local cls=${CLS[b2]} hold0='' hold1='' n0=0 n1=0 rc auth0='' auth1='' cons0='' cons1='' kept=no budf limit t0 t2
  budf=/var/lib/tollgate/budgets-prta-hw-b2.json; limit=$(( cls * (WIN / 1000 + LEAD / 1000 + 5) ))
  hw8_mark b2restart-a b2; hold0=$(hw8_holdings b2 2>/dev/null | hw8_held)
  n0=$(grep -c '^http=200' "$HW8_RAW/pull-b2.log")
  auth0=$(py field --peers "$PEERS" "$HW8_MARKS/b2restart-a.gw.json" b2 authorized)
  cons0=$(py field --peers "$PEERS" "$HW8_MARKS/b2restart-a.gw.json" b2 consumed)
  rm -f "$HW8_RAW/b2-budgets.json.before"
  if [ -s "$budf" ]; then cp -p "$budf" "$HW8_RAW/b2-budgets.json.before" && kept=yes
  else hw8_anomaly "b2restart: b2 keeps no budgets file at $budf — a restart's keep is not emulated"; fi
  hw8_by stop b2 >/dev/null 2>&1; rc=$?
  [ "$rc" = 0 ] || hw8_anomaly "b2restart: b2's stack did not stop cleanly (exit $rc)"
  t0=$(date +%s)
  [ "$kept" = yes ] && cp -p "$HW8_RAW/b2-budgets.json.before" "$budf"
  hw8_mark b2restart-down b2
  hw8_by start b2 "${DEM[b2]}" >/dev/null 2>&1; rc=$?
  [ "$rc" = 0 ] || hw8_anomaly "b2restart: the stack did not start (exit $rc)"
  gwait b2 shaped_rate "$cls" "${HW8_BWAIT:-120}" 3 </dev/null; rc=$?
  [ "$rc" = 0 ] || hw8_anomaly "b2restart: the class did not show within ${HW8_BWAIT:-120} s of the start (wait rc $rc)"
  t2=$(date +%s); echo "b2 $t0 $t2" >> "$HW8_RAW/away.txt"   # down from the stop to its class's return
  hw8_mark b2restart-b b2; hold1=$(hw8_holdings b2 2>/dev/null | hw8_held)
  auth1=$(py field --peers "$PEERS" "$HW8_MARKS/b2restart-b.gw.json" b2 authorized)
  cons1=$(py field --peers "$PEERS" "$HW8_MARKS/b2restart-b.gw.json" b2 consumed)
  hw8_bool "b2restart: the node is back and its class shows within ${HW8_BWAIT:-120} s" "$rc" true
  hw8_range "b2restart: the gateway keeps what b2 paid for — its authorized bytes at the return against before" "$(over "$auth1" "$auth0")" 1 1000
  hw8_range "b2restart: nothing is charged for its time down beyond the window it had paid for (bytes consumed from before the stop to the class's return: its window and lead, and 5 s more, of its class at most)" "$(delta "$cons0" "$cons1")" 0 "$limit"
  hw8_sleep $(( EACH * 3 + 10 )) || exit 2   # a pull in flight runs out, a pause, a whole pull
  n1=$(grep -c '^http=200' "$HW8_RAW/pull-b2.log")
  hw8_range "b2restart: its rhythm goes on — whole downloads of b2 in the $(( EACH * 3 + 10 )) s after the return" $(( n1 - n0 )) 1 100000
  py money --peers "$PEERS" "$HW8_MARKS/b2restart-a" "$HW8_MARKS/b2restart-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-b2restart.txt" 2>&1 </dev/null || true
  py money --peers "$PEERS" "$HW8_MARKS/b2restart-down" "$HW8_MARKS/b2restart-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-b2restart-down.txt" 2>&1 </dev/null || true
  hw8_note "b2restart: $(grep '^money b2' "$HW8_RAW/money-b2restart.txt" | cut -c1-330)"
  hw8_note "b2restart: while it was down the gateway said: $(grep '^money b2' "$HW8_RAW/money-b2restart-down.txt" | cut -c1-200)"
  nn b2restart_authorized_before_B "${auth0:--}"; nn b2restart_authorized_at_return_B "${auth1:--}"
  nn b2restart_consumed_over_the_restart_B "$(delta "$cons0" "$cons1")"
  nn b2restart_budget_before_B "$(py field --peers "$PEERS" "$HW8_MARKS/b2restart-a.gw.json" b2 budget)"
  nn b2restart_budget_at_return_B "$(py field --peers "$PEERS" "$HW8_MARKS/b2restart-b.gw.json" b2 budget)"
  nn b2restart_held_before_B "${hold0:--}"; nn b2restart_held_after_B "${hold1:--}"
}
ev_away() {  # NAME ID: the payer's node is away AWAY s — its address out of the gateway's allowed set
  local nm=$1 id=$2 cls=${CLS[$2]} addr sets rx0='' rx1='' rc t0 t1 t2   # meanwhile and still known; nothing delivered to it; its class back
  addr=$(awk -v n="$id" '$1 == n {print $3; exit}' "$PEERS")
  [ -n "$addr" ] || hw8_anomaly "$nm: $id has no address in the peers file — the sets cannot be read"
  hw8_note "$nm: before — $id ($addr): access $(gpeer "$id" access 2>/dev/null), $(gpeer "$id" shaped_rate 2>/dev/null) B/s shaped, budget $(gpeer "$id" budget 2>/dev/null) B"
  if [ "$id" = r ]; then rnc stop </dev/null >/dev/null; else hw8_by stop "$id" >/dev/null 2>&1; fi; rc=$?
  [ "$rc" = 0 ] || hw8_anomaly "$nm: $id's stack did not stop cleanly (exit $rc)"
  rx0=$(hw8_rx "$id" 2>/dev/null); t0=$(date +%s)
  hw8_sleep $(( AWAY / 2 )) || exit 2
  sets=''; gcap sets 'nft list set inet tollgate allowed 2>&1; echo "##"; nft list set inet tollgate known 2>&1' 30 </dev/null || hw8_anomaly "$nm: the gateway did not answer the sets (rc $?)"
  case $sets in *##*) ;; *) sets='' ;; esac
  case $sets in *'Error:'*|*'syntax error'*|*'not found'*|*'No such file'*|'')
    hw8_anomaly "$nm: the gateway's sets did not list: $(head -c 200 <<<"${sets:-no answer}" | tr '\n' ' ')"; sets="${addr:-none} ## ${addr:-none}" ;; esac   # no listing: both checks fail
  printf '%s\n' "$sets" > "$HW8_RAW/$nm-sets.txt"
  hw8_check "$nm: $id's address is out of the gateway's allowed set halfway through the $AWAY s" "$(listed "${sets%%##*}" "${addr:-none}")" no
  hw8_check "$nm: … and still in its known set — parked, not forgotten" "$(listed "${sets#*##}" "${addr:-none}")" yes
  hw8_sleep $(( AWAY - AWAY / 2 )) || exit 2
  rx1=$(hw8_rx "$id" 2>/dev/null); t1=$(date +%s)
  if [ "$id" = r ]; then
    rnc start "${DEM[r]}" </dev/null > "$HW8_RAW/$nm-start.out" 2>&1; rc=$?
    [ "$rc" = 0 ] || hw8_anomaly "$nm: the radio payer's stack did not start (exit $rc)"
  else
    hw8_by start "$id" "${DEM[$id]}" >/dev/null 2>&1; rc=$?
    [ "$rc" = 0 ] || hw8_anomaly "$nm: $id's stack did not start (exit $rc)"
  fi
  gwait "$id" shaped_rate "$cls" "${HW8_BWAIT:-120}" 3 </dev/null; rc=$?
  [ "$rc" = 0 ] || hw8_anomaly "$nm: the class did not show within ${HW8_BWAIT:-120} s of the start (wait rc $rc)"
  t2=$(date +%s); echo "$id $t0 $t2" >> "$HW8_RAW/away.txt"   # away from the stop to its class's return
  hw8_bool "$nm: $id's class is back after the $AWAY s away" "$rc" true
  hw8_num "${nm}_seconds_away" $(( t1 - t0 )) s
  hw8_num "${nm}_seconds_to_its_class" $(( $(date +%s) - t1 )) s
  hw8_range "$nm: nothing is delivered to $id's address while it is away (bytes its side received meanwhile; one second of its class at most)" "$(delta "$rx0" "$rx1")" 0 "$cls"
  hw8_num "${nm}_received_while_away_B" "$(delta "$rx0" "$rx1")" B
}
ev_b3away() { ev_away b3away b3; }
ev_raway() { ev_away raway r; }
fire() {  # EVENT NOW: one event at its minute of the window
  local rc t=$SECONDS
  case $1 in
    b2restart) hw8_note "event b2restart at +$(hw8_mmss "$2") of the window: b2's node restarts under its rhythm" ;;
    b3away)    hw8_note "event b3away at +$(hw8_mmss "$2") of the window: b3 is away $AWAY s, idle in its reserved class" ;;
    raway)     hw8_note "event raway at +$(hw8_mmss "$2") of the window: r is away $AWAY s, its download running on" ;;
  esac
  "ev_$1"; rc=$?
  EVSECS=$(( EVSECS + SECONDS - t ))
  case $rc in 3|4) stop_on "$rc" ;; esac
}
LIMIT=$(( ${HW8_BUDGET:-20} * 60 - CLOSE ))
while :; do
  now=$(( SECONDS - SOAK0 ))
  for n in "${!EVMIN[@]}"; do
    if [ -z "${EVMIN[$n]:-}" ] || [ "$now" -lt $(( EVMIN[n] * 60 )) ]; then continue; fi
    ev=${EVNAME[$n]}; EVMIN[n]=
    fire "$ev" "$now"
  done
  now=$(( SECONDS - SOAK0 ))
  [ "$now" -ge "$SECS" ] && break
  if [ $(( SECONDS - HW8_T0 - EVSECS )) -ge "$LIMIT" ]; then
    hw8_anomaly "the window ends at +$now s of $SECS ($EVSECS s of it in the events): the budget (${HW8_BUDGET:-20} min) leaves $CLOSE s for the end, no more"; break
  fi
  step=$(( SECS - now )); [ "$step" -gt 10 ] && step=10; [ "$step" -ge 1 ] || step=1
  hw8_sleep "$step" || exit 2
done
RAN=$(( SECONDS - SOAK0 ))
# 6. the end, in the order that keeps the window's numbers whole: the downloads stop (a pull in flight
#    runs out its seconds) while the sampler goes on, then the sampler, then the portal's echoes, the
#    last mark — the window for the numbers runs to the instant the downloads ended
anyjob() { local k; for k in "$@"; do [ -n "${HW8_JOBS[$k]:-}" ] && running "${HW8_JOBS[$k]}" && return 0; done; return 1; }
for id in b1 b2 r; do touch "$(hw8_stopfile "pull:$id")"; done
touch "$HW8_RAW/meshloop.stop"
i=0; while [ "$i" -lt $(( EACH * 2 + 20 )) ] && anyjob pull:b1 pull:b2 pull:r; do hw8_sleep 1 || break; i=$((i + 1)); done
for id in b1 b2 r; do hw8_waitjob "pull:$id" 5; tail -n 1 "$HW8_RAW/pull-$id.out"; done
TW=$(date +%s.%N)
hw8_gwsample_stop soak
hw8_waitjob meshloop $(( GAP + 45 ))
HW8_MARK_WALLET=1 hw8_end soak-b b1 b2 b3 r
hw8_note "the gateway's log of the window: $(gwlog "$l0")"
hw8_meshpeers end
out1=$(cnt out); ret1=$(cnt retrans)

# 7. the numbers, payer by payer (tg-v2-hw-8h-e14-an.py); then the checks that say the window is whole —
#    on V0 the findings are numbers (E14); with thresholds set they are checks too (E15 on V5)
python3 "$AN" "$HW8_RAW" "$PEERS" "$(cat "$HW8_MARKS/soak-a.time")" "$TW" > "$HW8_RAW/e14-an.txt" 2> "$HW8_RAW/e14-an.err" \
  || hw8_anomaly "the analyzer did not run: $(tail -n 1 "$HW8_RAW/e14-an.err")"
declare -A A=()
while IFS='=' read -r k v; do case $k in ''|*[!a-zA-Z0-9_]*) ;; *) A[$k]=$v ;; esac; done < "$HW8_RAW/e14-an.txt"
a() { local v=${A[$1]:-}; printf '%s' "${v:--}"; }   # KEY → its number, `-` when the analyzer gave none
hw8_range "the window ran its $SECS s ($EVSECS s more in the events)" "$RAN" "$SECS" $(( SECS + EVSECS + 30 ))
hw8_range "the gateway's samples: one every $STEPS s — at least 8 in 10 of them" "$(a samples)" "$(awk -v r="$RAN" -v s="$STEPS" 'BEGIN { printf "%d", 0.8 * r / s }')" 999999
hw8_range "… and they span the window (their first to their last, s)" "$(a samples_span_s)" "$(awk -v r="$RAN" 'BEGIN { printf "%d", 0.9 * r }')" 999999
hw8_range "the portal's echoes to R: a block every $(( GAP + 21 )) s — at least 8 in 10 of them" "$(a mesh_blocks)" "$(awk -v r="$RAN" -v g="$GAP" 'BEGIN { printf "%d", 0.8 * r / (g + 21) }')" 99999
hw8_range "… at least 10 of the 20 answered in every block" "$(a mesh_answered_min)" 10 20
declare -A AW=()   # the seconds of the window each payer was away by plan (none: 0)
for id in b1 b2 b3 r; do
  aw=$(a ${id}_away_s); [ "$aw" = - ] && aw=0; AW[$id]=$aw
done
for id in b1 b2 b3 r; do
  hw8_check "$id: the reserved rate the gateway shows is the demand x 5/4 (B/s)" "$(a ${id}_reserved_rate)" "${CLS[$id]}"
  na=$(printf '%s\n' "${EVNAME[@]}" | grep -c "^${id}")   # its events: a second away or restarting is not an active one
  hw8_range "$id: its access is active in 98 of 100 samples at least (share; ${na} event(s) of its own allowed for)" "$(a ${id}_access_active_share)" \
    "$(awk -v s="$SECS" -v w="$AWAY" -v n="$na" 'BEGIN { x = 1 - 0.02 - 3 * w * n / s; printf "%.3f", (x > 0.9 ? x : 0.9) }')" 1
done
for id in b1 r; do
  when="over the window"; [ "${AW[$id]:-0}" != 0 ] && when="over the window less the ${AW[$id]} s it was away"
  hw8_range "$id: its downloads run back to back (their seconds $when)" "$(a ${id}_duty)" 0.80 1.0
  hw8_range "$id: what they received, against its class" "$(a ${id}_rate_over_class)" 0.60 1.05
done
when="over the window"; [ "${AW[b2]:-0}" != 0 ] && when="over the window less the ${AW[b2]} s it was down"
hw8_range "b2: its rhythm holds (its downloads' seconds $when: 30 s on, 30 s off)" "$(a b2_duty)" 0.40 0.62
hw8_range "b2: what it received while downloading, against its class" "$(a b2_rate_over_class)" 0.45 1.05
for id in b1 b2 r; do
  hw8_range "$id: the gateway's counter over what its downloads received" "$(a ${id}_counter_over_received)" 0.95 1.15
done
if [ "$JUDGE" = yes ]; then   # E15 on V5: the plan's "floor ≈ 0, surplus ≈ 0" and an idle payer delivered nothing
  for id in b1 b2 r; do
    if [ -n "$MAXFLOOR" ]; then
      hw8_range "$id: the floor's share of its link seconds (per cent; at most $MAXFLOOR)" "$(a ${id}_floor_share)" 0 "$MAXFLOOR"
    fi
    if [ -n "$MAXSURPLUS" ]; then
      hw8_range "$id: the surplus — what the gateway offered above its class, in ms of budget per s (at most $MAXSURPLUS)" "$(a ${id}_surplus_ms_per_s)" 0 "$MAXSURPLUS"
    fi
  done
  hw8_range "b3: what the gateway says it delivered to the idle payer in its reserved class (bytes; at most $IDLEMAX)" "$(a b3_to_payer_B)" 0 "$IDLEMAX"
fi

# 8. the findings as numbers: per payer the lapses (6), the floor's share, the surplus, the counter over
#    what was received; b3 what it was delivered while idle (11); the gateway's growth; R's radio
nn soak_seconds_planned "$SECS" s
nn soak_seconds_run "$RAN" s
nn events_seconds "$EVSECS" s
for id in r b1 b2 b3; do
  nn ${id}_lapses "$(a ${id}_lapses)"
  nn ${id}_lapse_seconds "$(a ${id}_floor_s)" s
  nn ${id}_floor_s_not_a_lapse "$(a ${id}_floor_s_not_a_lapse)" s
  nn ${id}_away_s "${AW[$id]}" s
  nn ${id}_floor_share_pct "$(a ${id}_floor_share)" '%'
  nn ${id}_surplus_ms_per_s "$(a ${id}_surplus_ms_per_s)" 'ms/s'
  nn ${id}_counter_over_received "$(a ${id}_counter_over_received)"
done
for id in b1 b2 b3 r; do
  nn ${id}_link_seconds "$(a ${id}_link_seconds)" s
  nn ${id}_lapses_per_min "$(a ${id}_lapses_per_min)"
  nn ${id}_lapse_len_median_s "$(a ${id}_lapse_len_median_s)" s
  nn ${id}_lapse_len_max_s "$(a ${id}_lapse_len_max_s)" s
  nn ${id}_offered_share_pct "$(a ${id}_offered_share)" '%'
  nn ${id}_nothing_offered_s "$(a ${id}_nothing_offered_s)" s
  nn ${id}_surplus_MB "$(a ${id}_surplus_MB)" MB
  nn ${id}_budget_windows "$(a ${id}_budget_windows)"
  nn ${id}_budget_ms_max "$(a ${id}_budget_ms_max)" ms
  nn ${id}_to_payer_B "$(a ${id}_to_payer_B)" B
  nn ${id}_counter_B "$(a ${id}_counter_B)" B
done
for id in b1 b2 r; do
  nn ${id}_pulls "$(a ${id}_pulls)"
  nn ${id}_pull_failed "$(a ${id}_pull_failed)"
  nn ${id}_received_B "$(a ${id}_received_B)" B
  nn ${id}_duty "$(a ${id}_duty)"
  nn ${id}_rate_over_class "$(a ${id}_rate_over_class)"
  nn ${id}_pull_rate_over_class_min "$(a ${id}_pull_rate_over_class_min)"
  nn ${id}_pull_rate_over_class_median "$(a ${id}_pull_rate_over_class_median)"
done
for d in tollgated merchantd mintd; do
  nn gw_rss_${d}_first_kB "$(a gw_rss_${d}_first_kB)" kB
  nn gw_rss_${d}_last_kB "$(a gw_rss_${d}_last_kB)" kB
  nn gw_rss_${d}_growth_kB "$(a gw_rss_${d}_growth_kB)" kB
done
nn gw_heavy_samples "$(a gw_heavy_samples)"
nn gw_load1_max "$(a gw_load1_max)"
nn gw_memavail_min_kB "$(a gw_memavail_min_kB)" kB
nn gw_mint_quotes "$(delta "$(a gw_quotes_first)" "$(a gw_quotes_last)")"
nn gw_melts "$(delta "$(a gw_melts_first)" "$(a gw_melts_last)")"
nn mesh_blocks "$(a mesh_blocks)"
nn mesh_loss_blocks "$(a mesh_loss_blocks)"
nn mesh_p50_median_ms "$(a mesh_p50_median_ms)" ms
nn mesh_p95_median_ms "$(a mesh_p95_median_ms)" ms
nn mesh_p95_max_ms "$(a mesh_p95_max_ms)" ms
nn r_mesh_tx_MB "$(a r_mesh_tx_MB)" MB
nn r_mesh_tx_retries_per_MB "$(a r_mesh_tx_retries_per_MB)"
nn r_mesh_tx_failed "$(a r_mesh_tx_failed)"
nn r_mesh_signal_dbm "$(a r_mesh_signal_dbm)" dBm
nn r_tcp_segments_out "$(delta "$out0" "$out1")"
nn r_tcp_retransmission_share "$(over "$(delta "$ret0" "$ret1")" "$(delta "$out0" "$out1")")"
hw8_note "samples $(wc -l < "$HW8_RAW/gw-soak.log") lines of the gateway's sampler, mesh blocks $(a mesh_blocks) (p95 median $(a mesh_p95_median_ms) ms), R: $(tail -n 1 "$HW8_RAW/pull-r.out")"
hw8_note "R's mesh station: $(py meshpeers < "$HW8_RAW/meshpeers-end.txt" | head -n 1 | cut -c1-300)"

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="soak of $RAN s on $HAVE (events: ${EVENTS:-none}): r floor $(a r_floor_share) %, surplus $(a r_surplus_ms_per_s) ms/s, $(a r_lapses) lapses, counter/received $(a r_counter_over_received), mesh p95 median $(a mesh_p95_median_ms) ms | b1 floor $(a b1_floor_share) %, surplus $(a b1_surplus_ms_per_s) ms/s, $(a b1_lapses) lapses, counter/received $(a b1_counter_over_received) | b2 floor $(a b2_floor_share) %, surplus $(a b2_surplus_ms_per_s) ms/s, $(a b2_lapses) lapses, counter/received $(a b2_counter_over_received) | b3 idle: $(a b3_to_payer_B) B said delivered, $(a b3_surplus_ms_per_s) ms/s surplus | gateway tollgated +$(a gw_rss_tollgated_growth_kB) kB, merchantd +$(a gw_rss_merchantd_growth_kB) kB"
restore_b2
hw8_rc "b2's buying block is the rail's again (30 s and 300 ms)" "$?" 0
hw8_done
