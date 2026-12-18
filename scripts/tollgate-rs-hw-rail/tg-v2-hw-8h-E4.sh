#!/usr/bin/env bash
# BUDGET: 20
# EXPECT: exit 0 — four payers are downloading when the gateway crashes — b1, b2, b3 on the wire at 2.5, 5 and 8 MB/s, r on the radio at 2.5 MB/s — (a) killed with SIGKILL and started again 5 s later, the way the package's init respawns it; (b) stopped and started the clean way. In each: the gateway answers again within 60 s, its gate and its shaper are back within 30 s; b1, b2 and b3 are not held in between (faster than 1.5 times their class: at wire speed) for 0.5–15 s, at twice their class at least, and are back in their class within 30 s; r likewise, or carried with no rule while the gateway has none when the radio itself does not take it past 1.5 times its class; every payer is back in its class within 30 s; the budget the gateway's log gives each payer at its return is within 15 % of its last budget before the crash (kept from the file)
# E4 (plan v2 §6): the gateway crashes under four payers. V0.
#   The enforcer lives in the kernel — an nftables table (the gate: the counters the budgets are
#   drawn by) and an HTB qdisc (the shaper); the daemon sets them up, reads them and writes the
#   payers' budgets. What the payers get past them while the daemon is away, and what the daemon
#   remembers when it is back, is measured per payer from the payer's own receive counter (the radio
#   payer's: a lease contact per reading, so coarser) and from the gateway's sampler (its snapshot,
#   its classes, its counters, 5 Hz). Kernel state a down daemon left behind still holds the payers,
#   and nobody meters them: it is counted on its own (gw_stale_*). What a payer moved between the
#   gateway's last answer before the crash and its first after is its down_bytes, whoever limited it
#   then; what it comes back to is read from the gateway's own log ("a payer came back to its
#   budget … remaining=N", by the payer's key).
#   (a) kill: SIGKILL to every tollgated process; HW8_E4_RESPAWN s later (procd's respawn timeout in
#       the package's init: `respawn 3600 5 5`) tollgated is started as the portal's start.sh starts
#       it (mintd and merchantd are not touched). A start that dies (T0 §6, issue #35: the first
#       respawn dies on the state the killed daemon left, having torn it down) is recorded from the
#       gateway's log, and started again HW8_E4_RESPAWN s later.
#   (b) orderly: the portal's own stop.sh and start.sh (SIGTERM: each daemon drops what it set up).
# Env: HW8_E4_MODES ("kill orderly"), HW8_E4_PRE (15: seconds of downloads before the crash),
#      HW8_E4_POST (45: after the restart), HW8_E4_RESPAWN (5), HW8_E4_UPWAIT (45: about the seconds a
#      start gets to answer), HW8_E4_B1 (2500000), HW8_E4_B2 (5000000), HW8_E4_B3 (8000000), HW8_E4_R
#      (2500000): the payers' demands in B/s; HW8_BWAIT, HW8_RWAIT.
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1 b2 b3 r
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
MODES=${HW8_E4_MODES:-"kill orderly"}; PRE=${HW8_E4_PRE:-15}; POST=${HW8_E4_POST:-45}
RESPAWN=${HW8_E4_RESPAWN:-5}; UPWAIT=${HW8_E4_UPWAIT:-45}
D1=${HW8_E4_B1:-2500000}; D2=${HW8_E4_B2:-5000000}; D3=${HW8_E4_B3:-8000000}; DR=${HW8_E4_R:-2500000}
AN=${HW8_E4_AN:-$R/tg-v2-hw-8h-e4-an.py}
declare -A V=()
T0=""
now() { date +%s.%N; }
vals() { V=(); while IFS='=' read -r k v; do case $k in ''|*[!a-zA-Z0-9_]*) ;; *) V[$k]=$v ;; esac; done; }   # the analyzer's output → V[...]
over() {  # VALUE BASE → their ratio, '' when either is not a number
  case "${1:-x}${2:-x}" in *[!0-9.]*) echo '' ;; *) python3 -c 'import sys; b = float(sys.argv[2]); print(f"{float(sys.argv[1]) / b:.2f}" if b else "")' "$1" "$2" ;; esac
}
between() {  # FROM TO → their difference in seconds, '' when either is not a number
  case "${1:-x}${2:-x}" in *[!0-9.-]*) echo '' ;; *) awk -v a="$1" -v b="$2" 'BEGIN { printf "%.2f", b - a }' ;; esac
}
atleast() {  # VALUE LIMIT → 0 when both are numbers and VALUE is at least LIMIT
  awk -v a="${1:-x}" -v b="${2:-x}" 'BEGIN { exit !(a >= b) }'
}
gwkill() {  # SIGKILL to tollgated by its executable → the pids; by its name only when none has that executable
  local out
  # shellcheck disable=SC2016   # the portal's own shell expands this
  out=$(gwr 'for d in /proc/[0-9]*; do [ "$(readlink "$d/exe" 2>/dev/null)" = /tmp/tg-v2/tollgated ] && kill -9 "${d#/proc/}" && echo "${d#/proc/}"; done; true' 30 </dev/null)
  [ -n "$out" ] && { echo "$out"; return 0; }
  hw8_note "kill: no process has /tmp/tg-v2/tollgated as its executable: tollgated by its name"
  # shellcheck disable=SC2016   # the portal's own shell expands this
  gwr 'for p in $(pidof tollgated 2>/dev/null); do kill -9 "$p" && echo "$p"; done; true' 30 </dev/null
}
gwstart() {  # tollgated as the portal's start.sh starts it (mintd and merchantd are not touched)
  gwr 'cd /tmp/tg-v2 && RUST_LOG=info ./tollgated -c /tmp/tg-v2/tollgate.yaml >/tmp/tg-v2/run/tollgated.log 2>&1 </dev/null &' 60 </dev/null
}
gwstate() {  # one contact: tollgated's processes, and whether its control socket answers with its peers ("pids=N up=1|0", then the snapshot's head)
  # shellcheck disable=SC2016   # the portal's own shell expands this
  gwr 'p=0; for d in /proc/[0-9]*; do [ "$(readlink "$d/exe" 2>/dev/null)" = /tmp/tg-v2/tollgated ] && p=$((p+1)); done; a=$(socat -t 2 - UNIX-CONNECT:/tmp/tg-v2/run/control.sock 2>/dev/null | tr -d "\n"); case "$a" in *peers*) u=1;; *) u=0;; esac; echo "pids=$p up=$u $(echo "$a" | cut -c1-60)"; true' 30 </dev/null
}
waitgw() {  # TAG LIMIT → 0: the control socket answers; 1: no tollgated process is left, a start that died; 2: stopped, or not within about LIMIT s
  local i=0 st zero=0
  while [ "$i" -lt $(( $2 * 2 )) ]; do
    st=$(gwstate); echo "$(now) $st" >> "$HW8_RAW/gwstate-$1.log"
    case $st in *'up=1'*) return 0;; esac
    case $st in pids=0*) zero=$((zero + 1));; *) zero=0;; esac
    [ "$zero" -lt 2 ] || return 1
    hw8_alive || return 2
    sleep 0.5; i=$((i + 1))
  done
  return 2
}
gwlog() {  # NAME FILE [LINES]: the gateway's log, its last lines → raw/gwlog-NAME.txt
  gwr "tail -n ${3:-300} $2" 90 </dev/null > "$HW8_RAW/gwlog-$1.txt" 2>&1 || hw8_note "$1: the gateway's log $2 was not fetched"
  echo "$(grep -c . "$HW8_RAW/gwlog-$1.txt") lines, 'not supported' $(grep -c 'not supported' "$HW8_RAW/gwlog-$1.txt")"
}
logmark() { gwr 'wc -l < /tmp/tg-v2/log/tollgated.log' 30 </dev/null | tr -dc '0-9\n' | head -n 1; }   # the gateway's log, its line count
gwseg() {  # NAME MARK: the gateway's log from the mark on (its last 400 lines when the file began again) → raw/gwlog-NAME.txt
  local n; n=$(logmark); case "$n" in ''|*[!0-9]*) n=0;; esac
  if [ "$n" -gt "$2" ]; then gwr "sed -n '$(( $2 + 1)),\$p' /tmp/tg-v2/log/tollgated.log" 120 </dev/null > "$HW8_RAW/gwlog-$1.txt" 2>&1
  else gwr 'tail -n 400 /tmp/tg-v2/log/tollgated.log' 90 </dev/null > "$HW8_RAW/gwlog-$1.txt" 2>&1; fi
  echo "$(grep -c . "$HW8_RAW/gwlog-$1.txt") lines, 'came back' $(grep -c 'came back to its budget' "$HW8_RAW/gwlog-$1.txt"), 'dropping peer' $(grep -c 'dropping peer' "$HW8_RAW/gwlog-$1.txt")"
}
snapip() {  # IP… → each address's shaped_rate in the gateway's snapshot (0: the address is not a peer)
  gsnap | python3 -c 'import json, sys
try:
    peers = json.load(sys.stdin).get("peers") or []
except ValueError:
    peers = []
print(" ".join(str(next((p.get("shaped_rate") for p in peers if p.get("ip") == ip), 0)) for ip in sys.argv[1:]))' "$@"
}
ipof() {  # ID → the payer's address on the gateway's LAN
  if [ "$1" != r ]; then hw8_props "$1"; ip netns exec "$HW8_NS" ip -4 -o addr show dev "$HW8_LINK" 2>/dev/null </dev/null | awk '{print $4}' | cut -d/ -f1 | head -n 1; else echo "$RADIO"; fi
}
endmode() {  # MODE: the downloads and the logs of a mode — the stop files first, so that the downloads end together; the jobs are waited for here, in the main shell
  local p
  for p in b1 b2 b3 r; do touch "$(hw8_stopfile "pull:e4-$1-$p")"; done
  for p in b1 b2 b3 r; do
    hw8_pullend "e4-$1-$p" > "$HW8_RAW/pullend-e4-$1-$p.txt" 2>&1
    hw8_note "e4-$1-$p: $(tr '\n' ' ' < "$HW8_RAW/pullend-e4-$1-$p.txt")"
  done
  hw8_rxlog_stop "e4-$1-w" >/dev/null; hw8_rxlog_stop "e4-$1-r" >/dev/null; hw8_gwsample_stop "e4-$1" >/dev/null
}
nn() { hw8_num "$1" "${2:-?}" ${3:+$3}; }
one() { echo "$1 fast ${V[$1_fast_seconds]:-?} s in ${V[$1_fast_runs]:-?} run(s), ${V[$1_fast_bytes]:-?} B; while the gateway was away ${V[$1_down_bytes]:-?} B; back in class +${V[$1_back_at]:-?} s; its budget ${V[$1_budget_before]:-?} B before, ${V[$1_came_back_remaining]:-?} B at its return"; }
judge() {  # MODE: the analyzer's numbers into checks
  local m=$1 p c fast need
  vals < "$HW8_RAW/an-$m.txt"
  hw8_range "$m: the gateway answers again (seconds after the crash)" "${V[gw_back_at]:-x}" 0 60
  hw8_range "$m: the gate is back — its counters are listed (seconds after the crash)" "${V[gw_gate_back_at]:-x}" 0 30
  hw8_range "$m: the shaper is back — its classes are there (seconds after the crash)" "${V[gw_shaper_back_at]:-x}" 0 30
  nn "${m}_gw_down_s" "${V[gw_down_seconds]:-}"; nn "${m}_gw_starts" "${V[gw_starts]:-}"
  nn "${m}_gw_stale_from_s" "${V[gw_stale_from_at]:-}"; nn "${m}_gw_stale_until_s" "${V[gw_stale_until_at]:-}"
  nn "${m}_gw_stale_s" "$(between "${V[gw_stale_from_at]:-}" "${V[gw_stale_until_at]:-}")"
  nn "${m}_gw_unenforced_from_s" "${V[gw_unenforced_from_at]:-}"; nn "${m}_gw_unenforced_until_s" "${V[gw_unenforced_until_at]:-}"
  nn "${m}_gw_unenforced_s" "$(between "${V[gw_unenforced_from_at]:-}" "${V[gw_unenforced_until_at]:-}")"
  for p in b1 b2 b3 r; do
    case $p in b1) c=$C1;; b2) c=$C2;; b3) c=$C3;; *) c=$CR;; esac
    fast=${V[${p}_fast_seconds]:-}; need=""
    case "${V[gw_down_seconds]:-x}" in *[!0-9.]*) ;; *) need=$(awk -v c="$c" -v s="${V[gw_down_seconds]}" 'BEGIN { printf "%.0f", 0.3 * c * s }');; esac
    if [ "$p" = r ] && ! atleast "${fast:-x}" 0.5 && [ -n "${V[gw_unenforced_from_at]:-}" ] && atleast "${V[${p}_down_bytes]:-x}" "${need:-x}"; then
      hw8_bool "$m: r is carried with no rule while the gateway has none (it moves at least 0.3 times its class then; the radio itself does not take it past 1.5 times)" true true
    else
      hw8_range "$m: $p is not held after the crash (seconds faster than 1.5 times its class: at wire speed; on the radio at radio speed)" "${fast:-x}" 0.5 15
      [ "$p" = r ] || hw8_range "$m: $p's rate while it is not held is at least twice its class" "$(over "${V[${p}_fast_rate_max]:-}" "$c")" 2 100000
    fi
    hw8_range "$m: $p is back in its class (seconds after the crash)" "${V[${p}_back_at]:-x}" 0 30
    hw8_range "$m: $p's budget at its return, as the gateway's log tells it, over its last budget before the crash (kept from the file)" "$(over "${V[${p}_came_back_remaining]:-}" "${V[${p}_budget_before]:-}")" 0.85 1.15
    nn "${m}_${p}_rate_before_Bps" "${V[${p}_rate_before]:-}" B/s
    nn "${m}_${p}_fast_s" "${V[${p}_fast_seconds]:-}"; nn "${m}_${p}_fast_runs" "${V[${p}_fast_runs]:-}"; nn "${m}_${p}_fast_longest_run_s" "${V[${p}_fast_longest_run]:-}"
    nn "${m}_${p}_fast_B" "${V[${p}_fast_bytes]:-}"; nn "${m}_${p}_fast_rate_max_Bps" "${V[${p}_fast_rate_max]:-}" B/s
    nn "${m}_${p}_first_fast_s" "${V[${p}_first_fast_at]:-}"; nn "${m}_${p}_last_fast_s" "${V[${p}_last_fast_at]:-}"
    nn "${m}_${p}_down_s" "${V[${p}_down_seconds]:-}"; nn "${m}_${p}_down_B" "${V[${p}_down_bytes]:-}"
    nn "${m}_${p}_slow_s" "${V[${p}_slow_seconds]:-}"; nn "${m}_${p}_back_s" "${V[${p}_back_at]:-}"; nn "${m}_${p}_peer_back_s" "${V[${p}_peer_back_at]:-}"
    nn "${m}_${p}_budget_before_B" "${V[${p}_budget_before]:-}"; nn "${m}_${p}_came_back_B" "${V[${p}_came_back_remaining]:-}"
    nn "${m}_${p}_kept_ratio" "$(over "${V[${p}_came_back_remaining]:-}" "${V[${p}_budget_before]:-}")"
    nn "${m}_${p}_budget_after_B" "${V[${p}_budget_after]:-}"; nn "${m}_${p}_budget_ratio" "${V[${p}_budget_ratio]:-}"
    nn "${m}_${p}_consumed_before_B" "${V[${p}_consumed_before]:-}"; nn "${m}_${p}_consumed_after_B" "${V[${p}_consumed_after]:-}"
    hw8_note "$m $p: before the crash $(over "${V[${p}_rate_before]:-}" "$c") of its class; fast ${V[${p}_first_fast_at]:-?}–${V[${p}_last_fast_at]:-?} s (${V[${p}_fast_seconds]:-?} s in ${V[${p}_fast_runs]:-?} run(s), ${V[${p}_fast_bytes]:-?} B, at most ${V[${p}_fast_rate_max]:-?} B/s); while the gateway was away ${V[${p}_down_bytes]:-?} B; stopped ${V[${p}_slow_seconds]:-?} s; back in class +${V[${p}_back_at]:-?} s; its budget ${V[${p}_budget_before]:-?} B before the crash, ${V[${p}_came_back_remaining]:-?} B at its return (the first snapshot after it: ${V[${p}_budget_after]:-?} B), consumed ${V[${p}_consumed_before]:-?} → ${V[${p}_consumed_after]:-?} B"
  done
  # shellcheck disable=SC2034   # the conclusion below prints it
  P4="$P4 $m: gateway back +${V[gw_back_at]:-?} s (down ${V[gw_down_seconds]:-?} s, starts ${V[gw_starts]:-?}), gate +${V[gw_gate_back_at]:-?} s, shaper +${V[gw_shaper_back_at]:-?} s, stale ${V[gw_stale_from_at]:-?}–${V[gw_stale_until_at]:-?} s, unenforced ${V[gw_unenforced_from_at]:-?}–${V[gw_unenforced_until_at]:-?} s; $(one b1); $(one b2); $(one b3); $(one r);"
}

# 0. the four payers, each at its class — and the gateway's view of them, by address
hw8_buy b1 "$D1"; rc=$?; case $rc in 3|4) stop_on "$rc" ;; esac; hw8_bool "0: b1 has its class at $(( D1 * 5 / 4 )) B/s" "$rc" true
hw8_buy b2 "$D2"; rc=$?; case $rc in 3|4) stop_on "$rc" ;; esac; hw8_bool "0: b2 has its class at $(( D2 * 5 / 4 )) B/s" "$rc" true
hw8_buy b3 "$D3"; rc=$?; case $rc in 3|4) stop_on "$rc" ;; esac; hw8_bool "0: b3 has its class at $(( D3 * 5 / 4 )) B/s" "$rc" true
hw8_rstart "$DR"; rc=$?; case $rc in 3|4) stop_on "$rc" ;; esac; hw8_bool "0: r has its class at $(( DR * 5 / 4 )) B/s" "$rc" true
C1=$(( D1 * 5 / 4 )); C2=$(( D2 * 5 / 4 )); C3=$(( D3 * 5 / 4 )); CR=$(( DR * 5 / 4 ))
IP1=$(ipof b1); IP2=$(ipof b2); IP3=$(ipof b3)
hw8_sanity "0: the gateway's snapshot has each payer at its address (their classes, b1 b2 b3 r)" "$(snapip "$IP1" "$IP2" "$IP3" "$RADIO")" "$C1 $C2 $C3 $CR"

# 1. the crash, once each way
P4=""
for m in $MODES; do
  case $m in kill|orderly) ;; *) hw8_setup_fail "E4: a mode is kill or orderly, not $m" ;; esac
  hw8_begin "$m-a" b1 b2 b3 r   # the money line of the mode: from before its downloads to after the restart
  for p in b1 b2 b3 r; do hw8_pullbg "e4-$m-$p" "$p" "$(( PRE + 130 + POST ))" >/dev/null; done   # downloading before, during and after
  hw8_rxlog_start "e4-$m-w" b1 b2 b3 >/dev/null; hw8_rxlog_start "e4-$m-r" r >/dev/null
  hw8_gwsample_start "e4-$m" 5 10 >/dev/null
  hw8_sleep "$PRE" || exit 2
  mark=$(logmark); a=$(now)
  case $m in
    kill)
      pids=$(gwkill); b=$(now)
      T0=$(python3 -c 'import sys; print(f"{(float(sys.argv[1]) + float(sys.argv[2])) / 2:.3f}")' "$a" "$b")   # the kill lands within its contact
      n=$(sort -u <<<"$pids" | grep -c .)
      if [ "$n" -lt 1 ]; then endmode "$m"; hw8_anomaly "kill: no tollgated process on the portal to kill (none by its executable, none by its name): the mode is not run"; continue; fi
      hw8_note "kill: SIGKILL to tollgated, pid(s) $(tr '\n' ' ' <<<"$pids") (the controller's clock at the kill: $T0)"
      hw8_sleep "$RESPAWN" || exit 2   # what procd waits before it respawns a daemon that died (respawn 3600 5 5)
      gwstart; waitgw "$m-1" "$UPWAIT"; rc=$?
      if [ $rc -eq 1 ]; then   # the start died: T0's issue #35 — its log first, then a second start
        hw8_anomaly "kill: the first start died — no tollgated process is left; T0 §6, issue #35: a start on the state the killed daemon left, having torn it down (raw/gwstate-kill-1.log). Its log: $(gwlog kill-first /tmp/tg-v2/run/tollgated.log)"
        hw8_sleep "$RESPAWN" || exit 2
        gwstart; waitgw "$m-2" "$UPWAIT"; rc=$?
        [ $rc -eq 0 ] || hw8_anomaly "kill: the second start did not answer within ${UPWAIT} s either (rc $rc; raw/gwstate-kill-2.log)"
      elif [ $rc -eq 2 ]; then hw8_anomaly "kill: the started gateway did not answer its control socket within ${UPWAIT} s (raw/gwstate-kill-1.log)"; fi
      ;;
    orderly)
      T0=$(python3 -c 'import sys; print(f"{float(sys.argv[1]) + 0.3:.3f}")' "$a")   # the stop lands a third of a second after its command left
      gwr 'cd /tmp/tg-v2 && ./stop.sh && ./start.sh' 220 </dev/null > "$HW8_RAW/restart-$m.txt" 2>&1; rc=$?
      [ $rc -eq 0 ] || hw8_anomaly "orderly: the portal's stop.sh and start.sh ended with rc $rc: $(tail -n 3 "$HW8_RAW/restart-$m.txt" | tr '\n' ' ')"
      hw8_note "orderly: $(tail -n 2 "$HW8_RAW/restart-$m.txt" | tr '\n' ' ')"
      ;;
  esac
  echo "T0 $T0" > "$HW8_RAW/t0-$m.txt"
  hw8_sleep "$POST" || exit 2
  hw8_end "$m-b" b1 b2 b3 r
  endmode "$m"
  py money --peers "$PEERS" "$HW8_MARKS/$m-a" "$HW8_MARKS/$m-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$m.txt" 2>&1 </dev/null || true
  hw8_note "$m: money, from before its downloads to after the restart: $(tr '\n' ' ' < "$HW8_RAW/money-$m.txt" | cut -c1-700)"
  hw8_note "$m: the gateway's log: $(gwseg "$m" "${mark:-0}")"
  python3 "$AN" "$HW8_RAW/rx-e4-$m-w.log,$HW8_RAW/rx-e4-$m-r.log" "$HW8_RAW/gw-e4-$m.log" "$T0" "b1:$C1:$IP1" "b2:$C2:$IP2" "b3:$C3:$IP3" "r:$CR:$RADIO" "log=$HW8_RAW/gwlog-$m.txt" > "$HW8_RAW/an-$m.txt" 2> "$HW8_RAW/an-$m.err"
  arc=$?; [ $arc -eq 0 ] || hw8_anomaly "$m: the analyzer did not run (rc $arc): $(tail -n 1 "$HW8_RAW/an-$m.err")"
  while IFS= read -r l; do hw8_anomaly "$m: ${l#E4-ANOMALY }"; done < <(grep '^E4-ANOMALY' "$HW8_RAW/an-$m.err")
  judge "$m"
done

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="E4:$P4"
hw8_done
