#!/usr/bin/env bash
# BUDGET: 12
# EXPECT: exit 0 — on V1 a payer that comes back after its node restarted is charged nothing of its nft counter's history: event D (a 25 s download before the restart) comes out KEPT — nothing consumed at the gateway's first reading of it, the budget it came back to still whole, afterwards no more drawn than its class carried — and event C (no download before) is the control; read against V0, D comes out DRAWN (finding 9)
# E6 (plan v2 §6): finding 9 on V1 (plan v2 §4a: the counter of an address is reset when the address is
# registered and deleted when it is forgotten — upstream 57da292). T1-wire's x8
# (tg-v2-hw-t1-x8-restore.sh) runs unchanged, as a child process, with this experiment's directory as its
# run dir: C — the wire payer b1's node restarted with nothing downloaded before it; D — a 25 s download
# first. Around each restart the gateway's view is sampled on the portal twice a second; x8's analyzer
# (tg-v2-hw-x8-analyze.py) reads the snapshots and the gateway's log into VERDICT lines, and those become
# this experiment's checks. The money line is the mark pair's.
# Env: HW8_DEMAND (10000000 B/s), HW8_X8_PULL (25 s), HW8_X8_NS (48 samples, half a second apart),
#      HW8_NEED_VARIANT (V1)
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
HAVE=$(cut -d' ' -f1 "$HW8_EXP/variant.txt" 2>/dev/null)
NEED=${HW8_NEED_VARIANT:-V1}
[ "$HAVE" = "$NEED" ] || hw8_setup_fail "variant ${HAVE:-unknown} — this experiment is read against $NEED (tg-v2-hw-8h.sh swap $NEED first)"
DEMAND=${HW8_DEMAND:-10000000}; PULL=${HW8_X8_PULL:-25}; NS=${HW8_X8_NS:-48}
CLS=$(( DEMAND * 5 / 4 ))   # the class a window at DEMAND buys
X8=$R/tg-v2-hw-t1-x8-restore.sh; XAN=$R/tg-v2-hw-x8-analyze.py
[ -x "$X8" ] || hw8_setup_fail "$X8 is missing or not executable"
[ -x "$XAN" ] || hw8_setup_fail "$XAN is missing or not executable"
hw8_require b1
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
O=$HW8_EXP/x8   # x8's run directory: its files stay with this experiment's evidence
S=$O/summary.txt
# shellcheck disable=SC2034,SC2154   # the library's cleanup reads HW8_STARTED
HW8_STARTED[b1]=1   # x8 starts b1's stack itself; the cleanup ends it as every experiment does
ratio() { python3 -c 'import sys; a, b = float(sys.argv[1] or 0), float(sys.argv[2] or 0); print(f"{a / b:.3f}" if b else "0.000")' "$1" "$2"; }
count() { local n; n=$(grep -c -- "$1" "$2" 2>/dev/null); case $n in ''|*[!0-9]*) echo 0 ;; *) echo "$n" ;; esac; }
verdict() {  # EV: what x8's analyzer concluded — KEPT, DRAWN, DRAWN IN FULL, NOBUDGET (no "came back" line), NOSAMPLE, NONE
  local l
  l=$(awk -v e="$1" 'index($0, "VERDICT " e ":") == 1 { f = 1; next } f && /^VERDICT / { exit } f && /^  -> / { sub(/^  -> /, ""); print; exit }' "$S" 2>/dev/null)
  case $l in
    KEPT:*) echo KEPT ;;
    "DRAWN IN FULL:"*) echo "DRAWN IN FULL" ;;
    DRAWN:*) echo DRAWN ;;
    *)
      l=$(grep -m1 "^VERDICT $1:" "$S" 2>/dev/null)
      case $l in *'no "came back to its budget" line'*) echo NOBUDGET ;; *'no sample caught'*) echo NOSAMPLE ;; *) echo NONE ;; esac ;;
  esac
}
held_ok() { case "$(verdict "$1")" in NONE|NOBUDGET|NOSAMPLE) return 1 ;; esac; }   # a budget was kept and a sample caught the return
kept() { [ "$(verdict "$1")" = KEPT ]; }
firsts() {  # EV: the analyzer's numbers at the first reading of the returned payer — KEPT CONSUMED BUDGET MIN MAX TO_PAYER ('' when there was no such reading)
  awk -v e="$1" 'index($0, "VERDICT " e ":") == 1 { f = 1; next } f && /^VERDICT / { exit } f && /^  first: authorized / { print $3, $5, $7, $16, $18, $24; exit }' "$S" 2>/dev/null | tr -d ';'
}
spanof() {  # EV: seconds between the first and the last sample that show the kept budget (NS / 2 when the line is not there)
  local s
  s=$(sed -nE "s/^VERDICT $1: the payer came back to [0-9]+; [0-9]+ sample\(s\) show that budget before the next top-up \(t=\+[0-9.]+ \.\. t=\+([0-9.]+)\):?\$/\1/p" "$S" 2>/dev/null | head -n 1)
  case $s in ''|*[!0-9.]*) s=$(( NS / 2 )) ;; esac
  awk -v s="$s" 'BEGIN { printf "%d", s + 0.999 }'
}

hw8_begin e6 b1
t0=$SECONDS
EVIDENCE="$HW8_EXP" GW="$GW" DEMAND="$DEMAND" PULL="$PULL" NS="$NS" bash "$X8" > "$HW8_RAW/x8.log" 2>&1; rc=$?
hw8_num x8_seconds $(( SECONDS - t0 )) s
hw8_rc "x8 ran to its end" "$rc"
[ -s "$S" ] || hw8_note "x8 wrote no summary: $(tail -n 2 "$HW8_RAW/x8.log" | tr '\n' ' ' | cut -c1-240)"
CONC=""
for ev in C D; do
  case $ev in C) lbl="C (the control: no download before the restart)";; D) lbl="D (a download before the restart)";; esac
  CONC="$CONC$ev=$(verdict "$ev") "
  held_ok "$ev"; hw8_bool "$lbl: the gateway kept a budget and a sample caught the return" "$?" true
  kept "$ev"; hw8_bool "$lbl: nothing drawn at the reconnect (KEPT)" "$?" true
  hw8_num "verdict_$ev" "$(verdict "$ev")"
  hw8_range "$lbl: snapshots around the restart" "$(count . "$O/snap-$ev.log")" $(( NS / 2 )) "$NS"
  hw8_range "$lbl: the gateway logged the return (came back)" "$(count 'came back' "$O/gw-$ev.log")" 1 999
  if read -r _ ta _ _ _ tc _ < "$O/events-$ev.txt" 2>/dev/null; then
    hw8_range "$lbl: carried at its class again after the restart began (s)" "$(awk -v a="$ta" -v b="$tc" 'BEGIN { printf "%.1f", b - a }')" 0 60
  else
    hw8_bool "$lbl: x8 wrote the restart's times (its events file is readable)" 1 true
  fi
  f=$(firsts "$ev")
  if [ -n "$f" ]; then
    read -r k c b mn mx hist <<<"$f"
    case "$k$c$b$mn$mx$hist" in *[!0-9]*) hw8_anomaly "$ev: the analyzer's first line is not all numbers: [$f]"; f= ;; esac
  fi
  if [ -n "$f" ]; then
    bound=$(awk -v s="$(spanof "$ev")" -v c="$CLS" 'BEGIN { printf "%d", c * (s + 1.5) }')   # the class, over the held samples and the sampling's slack
    hw8_num "${ev}_came_back_to" "$k" B
    hw8_num "${ev}_consumed_at_first_reading" "$c" B
    hw8_num "${ev}_to_payer_at_first_reading" "$hist" B
    hw8_check "$lbl: nothing consumed at the gateway's first reading after the return" "$c" 0
    hw8_range "$lbl: the budget it came back to, still whole at that reading (share)" "$(ratio "$b" "$k")" 0.95 1.0001
    hw8_range "$lbl: drawn over the samples that show the kept budget, at most what its class carried (B)" "$mx" 0 "$bound"
    hw8_range "$lbl: the gateway's to_payer for the payer at that reading, at most what its class carried since the return (B)" "$hist" 0 $(( CLS * 2 ))
  else
    hw8_note "$ev: no first reading of the returned payer in $S"
  fi
done
# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="E6 on $HAVE: $CONC— D KEPT = finding 9 gone on V1; DRAWN = still there"
hw8_done
