#!/usr/bin/env bash
# BUDGET: 15
# EXPECT: exit 0 — on V5 the check suite of T0 passes as on master: every row that passed on master passes — the purchase, the shaping, a download metered, the budget across the gateway's restart, the floor, the crash and the respawn, the uplink, the bystander — and section 7 is read in the parked mode (out of the allowed set at once, still known for the park, a stranger's again after it); the row that fails on master (the first respawn after a SIGKILL) is on record, not judged
# E17 (plan v2 §6): do the four fixes break anything? The check suite of T0/T1-wire (tg-v2-hw-checks.sh:
# sections 1–8; 59 rows on master — 58 passed and 1 failed there on 12-15, "the FIRST respawn attempt
# installs the enforcer again", issue #35's class) runs on V5, in the background behind hw8_sleep (its
# waits are T0's own), its output kept whole. Every row of the suite is a row here, by its text. On a
# gateway that parks a departed payer (V2, V5) section 7 is read in the parked mode (STRANGER_WAIT 125:
# the address stays shut for 120 s — plan v2 §4a), two rows more. The row that fails on master may pass
# or fail here: a number, not a check.
# The suite reads the gateway's first peer and drives the buyer of T0 — here b1, whose namespace,
# directory and unit are that buyer's. b1's session must be the gateway's only one, or nothing is run.
# Env: HW8_E17_SECTIONS ("1 2 3 4 5 6 7 8"), HW8_E17_STRANGER_WAIT (125 on a parking variant, else 0),
#      HW8_E17_SECS (840: the suite's own limit — a wait that times out costs it 60 to 90 s), HW8_E17_DEMAND
#      (2000000: T0's buyer, B/s), HW8_NEED_VARIANT (V5), HW8_BWAIT
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
S=$R/tg-v2-hw-checks.sh
HAVE=$(cut -d' ' -f1 "$HW8_EXP/variant.txt" 2>/dev/null)
NEED=${HW8_NEED_VARIANT:-V5}
[ "$HAVE" = "$NEED" ] || hw8_setup_fail "variant ${HAVE:-unknown} — this experiment runs on $NEED (tg-v2-hw-8h.sh swap $NEED first)"
[ -s "$S" ] || hw8_setup_fail "$S is missing (the install puts it beside the library)"
SECS=${HW8_E17_SECS:-840}; SECTIONS=${HW8_E17_SECTIONS-"1 2 3 4 5 6 7 8"}; DEMAND=${HW8_E17_DEMAND:-2000000}
case "$NEED" in V2|V5) WAIT=${HW8_E17_STRANGER_WAIT-125} ;; *) WAIT=${HW8_E17_STRANGER_WAIT-0} ;; esac   # a stranger at once where nothing parks
case "${SECS}${WAIT}${DEMAND}" in ''|*[!0-9]*) hw8_setup_fail "HW8_E17_SECS, HW8_E17_STRANGER_WAIT, HW8_E17_DEMAND: a number is wanted" ;; esac
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
hw8_require b1

# 1. the buyer at T0's demand — section 1 waits for its class (the demand x 5/4)
hw8_buy b1 "$DEMAND"; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_bool "b1: its stack is up and its class shows ($(( DEMAND * 5 / 4 )) B/s)" "$rc" true
# 1b. the suite reads the gateway's FIRST peer: b1's session must be the gateway's only one
others=""
for id in "${HW8_PAYERS[@]}"; do
  [ "$id" = b1 ] && continue
  v=$(gpeer "$id" pubkey); rc=$?
  [ "$rc" != 3 ] || stop_on 3
  [ -z "$v" ] || others="$others $id"
done
hw8_check "b1's session is the gateway's only one (the suite reads the gateway's first peer)" "${others:-none}" none
[ -z "$others" ] || hw8_setup_fail "the gateway still holds a session of$others: the suite reads its first peer — their stacks go down first"
hw8_begin t0-a b1

# 2. the suite, in the background behind hw8_sleep; its output kept whole
rm -f "$HW8_RAW/checks.rc"
( DEMAND="$DEMAND" RESERVED=$(( DEMAND * 5 / 4 )) STRANGER_WAIT="$WAIT" bash "$S" "$SECTIONS" </dev/null > "$HW8_RAW/checks.out" 2>&1
  echo "$?" > "$HW8_RAW/checks.rc" ) &
HW8_JOBS["checks"]=$!
hw8_note "the suite: sections $SECTIONS on $HAVE, T0's buyer at $DEMAND B/s (reserved $(( DEMAND * 5 / 4 ))), a stopped client's address a stranger's after $WAIT s"
i=0
while [ ! -e "$HW8_RAW/checks.rc" ] && [ "$i" -lt "$SECS" ]; do hw8_sleep 5 || exit 2; i=$(( i + 5 )); done
if [ ! -e "$HW8_RAW/checks.rc" ]; then
  hw8_anomaly "the suite did not end within $SECS s: $(tail -n 2 "$HW8_RAW/checks.out" 2>/dev/null | tr '\n' ' ' | cut -c1-200)"
  killtree "${HW8_JOBS[checks]}"
fi
hw8_sleep 1
rc=$(cat "$HW8_RAW/checks.rc" 2>/dev/null || echo -)
hw8_note "the suite: $(tail -n 1 "$HW8_RAW/checks.out" 2>/dev/null) — exit $rc, waited $i s"

# 3. its rows are this experiment's rows, by their text; the row that fails on master is a number
np=$(grep -c '^PASS: ' "$HW8_RAW/checks.out"); nf=$(grep -c '^FAIL: ' "$HW8_RAW/checks.out")
known=-
while IFS= read -r line; do
  case "$line" in PASS:*) v=PASS; t=${line#PASS: } ;; FAIL:*) v=FAIL; t=${line#FAIL: } ;; *) continue ;; esac
  case "$t" in
    "the FIRST respawn attempt installs the enforcer again"*)
      known=$v; hw8_note "on record, not judged — it fails on master too (issue #35's class): $line" ;;
    *) hw8_check "T0: ${t:0:170}" "$v" PASS ;;
  esac
done < "$HW8_RAW/checks.out"
hw8_has "the suite ran to its end (its last line counts)" "$(tail -n 1 "$HW8_RAW/checks.out" 2>/dev/null)" '^== [0-9]+ passed, [0-9]+ failed$'
if [ "$SECTIONS" = "1 2 3 4 5 6 7 8" ]; then   # the rows of the whole suite (a node that never came back leaves five out)
  most=59; [ "$WAIT" -gt 0 ] && most=61
  least=$most
  grep -q '^PASS: node back within' "$HW8_RAW/checks.out" 2>/dev/null || most=$(( least - 5 ))
  hw8_range "the suite's rows: master's 59, and the park's two when section 7 reads it" $(( np + nf )) "$most" "$least"
else hw8_note "sections $SECTIONS: the row count is not checked (the whole suite has 59, 61 in the park)"; fi
sha=$(gwr 'sha256sum /tmp/tg-v2/tollgated | cut -c1-12' 30 </dev/null | tail -n 1)
hw8_check "the gateway's file is still the variant's after the suite's restarts" "${sha:-none}" "$(cut -d' ' -f2 "$HW8_EXP/variant.txt")"

hw8_num t0_rows_passed "$np"
hw8_num t0_rows_failed "$nf"
hw8_num t0_master_fail_row_passed "$known"
hw8_num t0_seconds "$i" s
hw8_note "the suite's own lines: $(grep -c '^PASS: \|^FAIL: ' "$HW8_RAW/checks.out") rows in $HW8_RAW/checks.out"
hw8_by thaw b1 >/dev/null 2>&1   # the suite's freeze, when its thaw did not come

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="the check suite of T0 on $HAVE: $np passed, $nf failed (master on 12-15: 58 passed, 1 failed); the row that fails on master read $known here"
hw8_done
