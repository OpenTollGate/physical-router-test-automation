#!/usr/bin/env bash
# BUDGET: 25
# EXPECT: exit 0 — while a payer's node is away its pull runs on, unshaped, and nothing of it is metered (finding 8) on the wire and on the radio; back, the class shows within 60 s and the old flow then stands still about 12 s (finding 10); the gateway's log of every return is kept for finding 9
# E5 (plan v2 §6): what happens while a payer's node is away, and how long a session resumes. V0 — the
# baseline that E7 (V2) and B2 (V5) are read against. The wire payer b1 is stopped under load for 20, 45,
# 75 and 100 s (the grace is 60 s on both sides) while its pull runs on; then the radio payer, away 30 s.
# Per case: the bytes received while away and their rate against the demand; the money line of the away
# interval (drawn against received); the seconds until the class is back; the seconds the old flow stands
# still once it is; the gateway's view every 0.5 s (absent while away, consumed and budget at the return).
# The harness is E7's and B2's as well: HW8_AWAY_MODE=parked reads the same numbers against V2 / V5
# (plan v2 §4a: a payer that goes away is parked — its address stays shut; after 120 s it is a stranger's
# again). E7.sh and B2.sh exec this file with the mode and their lists set.
# Env: HW8_AWAY_MODE (baseline), HW8_AWAYS ("20 45 75 100"), HW8_DEMAND (10000000 B/s), HW8_LEAD (10 s of
#      pull before the stop), HW8_TAIL (45 s of pull after the start), HW8_RADIO_AWAYS ("30"),
#      HW8_RDEMAND (2500000), HW8_RTAIL (the radio's TAIL; = HW8_TAIL), HW8_NO_RADIO (1);
#      parked: HW8_HOLD (118 s — up to here a parked address is still shut), HW8_LATE (125 s — from here
#      it may be a stranger's: a second pull starts), HW8_LATE_MIN_OVER (2: that pull's rate over the
#      demand), HW8_BACK_MAX (2 s until the class is back); HW8_NEED_VARIANT (a wrapper's: the variant the
#      experiment is read against — another one is a setup failure, not a result)
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
AN=$R/tg-v2-hw-8h-e5-an.py
HAVE=$(cut -d' ' -f1 "$HW8_EXP/variant.txt" 2>/dev/null)
if [ -n "${HW8_NEED_VARIANT:-}" ] && [ "$HAVE" != "$HW8_NEED_VARIANT" ]; then
  hw8_setup_fail "variant ${HAVE:-unknown} — this experiment is read against $HW8_NEED_VARIANT (tg-v2-hw-8h.sh swap $HW8_NEED_VARIANT first)"
fi
MODE=${HW8_AWAY_MODE:-baseline}
case $MODE in baseline|parked) ;; *) hw8_setup_fail "HW8_AWAY_MODE=$MODE — baseline or parked" ;; esac
AWAYS=${HW8_AWAYS-"20 45 75 100"}; RAWAYS=${HW8_RADIO_AWAYS-"30"}
DEMAND=${HW8_DEMAND:-10000000}; LEAD=${HW8_LEAD:-10}; TAIL=${HW8_TAIL:-45}
HOLD=${HW8_HOLD:-118}; LATE=${HW8_LATE:-125}; LATE_MIN_OVER=${HW8_LATE_MIN_OVER:-2}; BACK_MAX=${HW8_BACK_MAX:-2}
if [ "${HW8_NO_RADIO:-0}" = 1 ]; then RAWAYS=""; fi
if [ -n "$AWAYS" ]; then hw8_require b1; fi
if [ -n "$RAWAYS" ]; then hw8_require r; fi
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
now() { date +%s.%N; }
ratio() { python3 -c 'import sys; a, b = float(sys.argv[1] or 0), float(sys.argv[2] or 0); print(f"{a / b:.3f}" if b else "0.000")' "$1" "$2"; }
mn() { sed -n "s/^money $2: .*$3 \([+-][0-9]*\).*/\1/p" "$HW8_RAW/money-$1.txt" | head -n 1; }   # TAG PAYER FIELD: one number of a money line
over() { python3 -c 'import sys; a, b = float(sys.argv[1]), float(sys.argv[2]); print(f"{a / b:.2f}" if b else "x")' "$1" "$2"; }   # BYTES RATE: in seconds of that rate
wake() {  # EPOCH: asleep until the controller's clock is there
  local r
  r=$(awk -v w="$1" -v n="$(now)" 'BEGIN { d = w - n; printf "%d", (d > 0 ? d + 0.999 : 0) }')
  hw8_sleep "$r"
}
declare -A V=()
WIRE=""   # the wire cases' numbers, for the conclusion
RAD=""    # the radio cases' numbers
vals() {  # DIR PAYER_IP DEMAND [RX_LOG]: the analyzer's numbers of one case → V[...]
  local k v
  V=()
  python3 "$AN" "$1/times.txt" "${4:-${1}/rx.log}" "${1}/gw.log" "$2" "$3" "hold=$HOLD" > "$1/an.txt" 2> "$1/an.err" \
    || hw8_anomaly "$1: the analyzer did not run: $(tail -n 1 "$1/an.err")"
  while IFS='=' read -r k v; do case $k in ''|*[!a-zA-Z0-9_]*) ;; *) V[$k]=$v ;; esac; done < "$1/an.txt"
}
logmark() { local m; m=$(gwr 'wc -l < /tmp/tg-v2/log/tollgated.log 2>/dev/null' </dev/null | tail -n 1); case $m in ''|*[!0-9]*) echo 0 ;; *) echo "$m" ;; esac; }
gwlog() {  # NAME FROM_LINE: the gateway's log from a line on → raw/gwlog-NAME.txt
  [ "$2" -gt 0 ] || return 0
  gwr "sed -n '$(( $2 + 1)),\$p' /tmp/tg-v2/log/tollgated.log" 90 </dev/null > "$HW8_RAW/gwlog-$1.txt" 2>&1 || hw8_note "$1: the gateway's log was not fetched (rc $?)"
  echo "dropping_peer=$(grep -c 'dropping peer' "$HW8_RAW/gwlog-$1.txt") came_back=$(grep -c 'came back' "$HW8_RAW/gwlog-$1.txt") lines=$(wc -l < "$HW8_RAW/gwlog-$1.txt")"
}
rxread() {  # TIMES KEY: the radio payer's receive counter by hand, with the moment of the reading
  local x t; x=$(hw8_rx r); t=$(now); echo "rx_$2 ${x:--} rx_$2_t $t" >> "$1"
}

away_case() {  # WHO N: WHO's node (b1 on the wire, r on the radio) stopped under load for N seconds, its pull running on
  local who=$1 n=$2 d cls tail c dir lbl t x rc late=0 drawn rx sum=0
  if [ "$who" = r ]; then d=${HW8_RDEMAND:-2500000}; tail=${HW8_RTAIL:-$TAIL}; lbl="radio $n"
  else d=$DEMAND; tail=$TAIL; lbl=$n; fi
  cls=$(( d * 5 / 4 )); c=e5-$who-$n; dir=$HW8_RAW/$c; mkdir -p "$dir"
  if [ "$who" = r ]; then HW8_MARK_WALLET=1 hw8_begin "$c-a" r; else hw8_begin "$c-a" b1; fi
  if [ "$who" = r ]; then hw8_gwsample_start "$c" 2 10 >/dev/null; ln -sfn "$HW8_RAW/gw-$c.log" "$dir/gw.log"
  else hw8_rxlog_start "$c" b1 >/dev/null; ln -sfn "$HW8_RAW/rx-$c.log" "$dir/rx.log"
       hw8_gwsample_start "$c" 2 10 >/dev/null; ln -sfn "$HW8_RAW/gw-$c.log" "$dir/gw.log"; fi
  m0=$(logmark)
  hw8_pullbg "$c" "$who" $(( LEAD + n + tail ))
  hw8_sleep "$LEAD" || exit 2
  if [ "$who" = r ]; then HW8_MARK_WALLET=1 hw8_begin "$c-away-a" r; else hw8_begin "$c-away-a" b1; fi
  t=$(now); echo "stop_begin $t" >> "$dir/times.txt"
  if [ "$who" = r ]; then rnc stop </dev/null >/dev/null; else hw8_by stop b1 >/dev/null; fi
  t=$(now); echo "stop_done $t" >> "$dir/times.txt"
  if [ "$who" = r ]; then rxread "$dir/times.txt" stop_done; fi
  if [ "$MODE" = parked ] && [ "$n" -gt "$LATE" ]; then   # past the park: from LATE s a second pull — the address may be a stranger's again
    wake "$(awk -v a="$t" -v b="$HOLD" 'BEGIN { printf "%.3f", a + b }')" || exit 2
    if [ "$who" = r ]; then rxread "$dir/times.txt" held_end; fi
    wake "$(awk -v a="$t" -v b="$LATE" 'BEGIN { printf "%.3f", a + b }')" || exit 2
    hw8_pullbg "$c-late" "$who" $(( n - LATE + 8 ))
    x=$(now); echo "late_begin $x" >> "$dir/times.txt"
    if [ "$who" = r ]; then rxread "$dir/times.txt" late_begin; fi
    wake "$(awk -v a="$t" -v b="$n" 'BEGIN { printf "%.3f", a + b }')" || exit 2
    late=1
  else
    hw8_sleep "$n" || exit 2
  fi
  if [ "$who" = r ]; then rxread "$dir/times.txt" start_begin; fi
  t=$(now); echo "start_begin $t" >> "$dir/times.txt"
  if [ "$who" = r ]; then rnc start "$d" </dev/null >/dev/null; else hw8_by start b1 "$d" >/dev/null; fi
  t=$(now); echo "start_done $t" >> "$dir/times.txt"
  if [ "$who" = r ]; then HW8_MARK_WALLET=1 hw8_end "$c-away-b" r; else hw8_end "$c-away-b" b1; fi
  gwait "$who" shaped_rate "$cls" 60 3 </dev/null; rc=$?; t=$(now); echo "shaped $t" >> "$dir/times.txt"
  case $rc in 3|4) stop_on "$rc" ;; esac
  hw8_bool "$lbl: the class is back within 60 s" "$rc" true
  hw8_waitjob "pull:$c" $(( tail + 40 )); hw8_pullend "$c" >/dev/null
  if [ "$late" = 1 ]; then hw8_pullend "$c-late" >/dev/null; fi
  hw8_rxlog_stop "$c" >/dev/null; hw8_gwsample_stop "$c" >/dev/null
  if [ "$who" = r ]; then HW8_MARK_WALLET=1 hw8_end "$c-b" r; else hw8_end "$c-b" b1; fi
  hw8_note "$lbl: the gateway's log: $(gwlog "$c" "$m0")"
  if [ "$who" = r ]; then vals "$dir" "$RADIO" "$d" -; else vals "$dir" "$CLIENT" "$d"; fi
  py money --peers "$PEERS" "$HW8_MARKS/$c-away-a" "$HW8_MARKS/$c-away-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$c-away.txt" 2>&1 </dev/null
  py money --peers "$PEERS" "$HW8_MARKS/$c-a" "$HW8_MARKS/$c-b" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$c.txt" 2>&1 </dev/null
  hw8_note "$lbl: $(grep "^money $who" "$HW8_RAW/money-$c.txt" | cut -c1-300)"
  drawn=$(mn "$c-away" "$who" drawn); rx=$(mn "$c-away" "$who" rx)
  hw8_range "$lbl: the node is away about $n s" "${V[away_s]:-x}" $(( n - 2 )) $(( n + 12 ))
  hw8_num "${who}_${n}_away_s" "${V[away_s]:-?}" s
  hw8_check "$lbl: the gateway shapes nothing while the payer is away (samples with a class)" "${V[gw_away_shaped]:-x}" 0
  hw8_num "${who}_${n}_away_absent_samples" "${V[gw_away_absent]:-?}/${V[gw_away_samples]:-?}"
  hw8_num "${who}_${n}_gw_consumed_at_return" "${V[gw_ret_consumed]:-?}" B
  hw8_num "${who}_${n}_gw_budget_at_return" "${V[gw_ret_budget]:-?}" B
  hw8_note "$lbl: the gateway before the stop: ${V[gw_pre_phase]:-?}, consumed ${V[gw_pre_consumed]:-?}, budget ${V[gw_pre_budget]:-?}; at the return: ${V[gw_ret_phase]:-?}, consumed ${V[gw_ret_consumed]:-?}, budget ${V[gw_ret_budget]:-?}"
  if [ "$MODE" = parked ]; then
    hw8_range "$lbl: while the node is away nothing is delivered to its address (what it received up to $HOLD s, in seconds of its class)" "$(over "${V[rx_held_B]:-}" "$cls")" 0 2.5
    hw8_num "${who}_${n}_held_B" "${V[rx_held_B]:-?}" B
    if [ "$late" = 1 ]; then
      hw8_range "$lbl: after $LATE s the address is a stranger's again — a new pull runs free (its rate over the demand)" "${V[rate_late_over_demand]:-x}" "$LATE_MIN_OVER" 1000
      hw8_num "${who}_${n}_late_rate_over_demand" "${V[rate_late_over_demand]:-?}"
      hw8_range "$lbl: finding 8, bounded — what the address received after the park is not metered (drawn over received, the whole absence)" "$(ratio "$drawn" "$rx")" 0 0.02
    else
      hw8_range "$lbl: nothing is drawn while the node is away (bytes)" "${drawn:-x}" 0 $(( d * 3 ))
    fi
    hw8_range "$lbl: the class is back within $BACK_MAX s of the return" "${V[back_in_shape_s]:-x}" 0 "$BACK_MAX"
    if [ "$who" = r ]; then
      sum="$lbl away ${V[away_s]:-?} s, received while held ${V[rx_held_B]:-?} B, late rate ${V[rate_late_over_demand]:-x}, back in class ${V[back_in_shape_s]:-?} s;"
    else
      hw8_check "$lbl: no second without shape after the return (faster than 1.5 times the demand)" "${V[unshaped_after_s]:-x}" 0
      hw8_num "${who}_${n}_still_from_s" "${V[still_from_s]:-?}" s
      sum="$lbl away ${V[away_s]:-?} s, received while held ${V[rx_held_B]:-?} B, still from ${V[still_from_s]:-?} s, late rate ${V[rate_late_over_demand]:-x}, back in class ${V[back_in_shape_s]:-?} s, unshaped after ${V[unshaped_after_s]:-?} s;"
    fi
  else
    hw8_range "$lbl: the pull runs on while the node is away (bytes received)" "${V[rx_away_B]:-x}" $(( n * d / 5 )) 999999999999
    hw8_range "$lbl: while away the pull is not held at its class (its rate over the demand)" "${V[rate_away_over_demand]:-x}" 1.3 100
    hw8_num "${who}_${n}_away_rate_over_demand" "${V[rate_away_over_demand]:-?}"
    hw8_range "$lbl: finding 8 — nothing of it is metered (drawn over received)" "$(ratio "$drawn" "$rx")" 0 0.02
    hw8_num "${who}_${n}_away_drawn_over_rx" "$(ratio "$drawn" "$rx")"
    hw8_range "$lbl: seconds until the class is back" "${V[back_in_shape_s]:-x}" 0 60
    sum="$lbl away ${V[away_s]:-?} s, received ${V[rx_away_B]:-?} B, metered $(ratio "$drawn" "$rx"), back in class ${V[back_in_shape_s]:-?} s"
    if [ "$who" != r ]; then
      hw8_range "$lbl: finding 10 — the old flow stands still once the class is back (seconds)" "${V[stall_after_class_s]:-x}" 3 30
      hw8_num "${who}_${n}_stall_after_class_s" "${V[stall_after_class_s]:-?}" s
      sum="$sum, old flow still ${V[stall_after_class_s]:-?} s"
    fi
    sum="$sum;"
  fi
  case $who in r) RAD="$RAD $sum" ;; *) WIRE="$WIRE $sum" ;; esac
}

# 1. the wire payer: stopped under load for N seconds, its pull running on
for n in $AWAYS; do
  hw8_buy b1 "$DEMAND"; rc=$?
  case $rc in 3|4) stop_on "$rc" ;; esac
  hw8_bool "$n: a fresh window at $DEMAND B/s" "$rc" true
  away_case b1 "$n"
done

# 2. the radio payer: away for N seconds each, its pull running on
if [ -n "$RAWAYS" ]; then
  hw8_rstart "${HW8_RDEMAND:-2500000}"; rc=$?
  case $rc in 3|4) stop_on "$rc" ;; esac
  hw8_bool "radio: the stack is up and its class shows" "$rc" true
  for n in $RAWAYS; do away_case r "$n"; done
  hw8_rstop
fi

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="$MODE. wire:$WIRE | radio:$RAD"
hw8_done
