#!/usr/bin/env bash
# BUDGET: 25
# EXPECT: exit 0 — b1 in reserve mode: charged the reserved rate while idle (drawn ÷ (reserved × time) 0.97–1.06) and 0–6 percent over what it received in the download; in pay-per-use: under 1 percent of the reserved rate while idle, drawn ÷ received 0.98–1.02 in the download, no second at the floor
# E1 (plan v2 §6): what does each accounting mode cost the payer? One payer (b1, 2.5 MB/s, the rail's
# config) and two modes with the same workload: idle 60 s, then a 5-minute download.
#   reserve       the rail's `buying:` block (no reserve key: the product's reserve mode). The gateway
#                 charges every second the larger of the bytes offered and the reserved rate (3.125 MB/s):
#                 the idle minute is paid in full.
#   pay-per-use   `reserve: false` with a budget for the same 30 s: nothing flows, nothing is drawn.
# The money line of each phase is the measure (marks r0, r1, r2 and u0, u1, u2); the numbers are the
# digest's. The checks hold the plan's expected values with a tolerance: outside them is a finding to
# report, not a fault of the rail. b1's config is the rail's again at the end, whatever happens.
# Env: HW8_IDLE (60), HW8_DL (300), HW8_DEMAND (2500000 B/s).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1

IDLE=${HW8_IDLE:-60}
DL=${HW8_DL:-300}
DEMAND=${HW8_DEMAND:-2500000}
RES=$(( DEMAND * 5 / 4 ))   # the reserved rate: the demand x 1.25
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
mline() { py money --peers "$PEERS" "$HW8_MARKS/$1" "$HW8_MARKS/$2" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-$1-$2.txt" 2>&1 </dev/null; }   # BEGIN END
num() { sed -n "s/^money b1: .*$2 \([+-][0-9]*\).*/\1/p" "$HW8_RAW/money-$1.txt" | head -n 1; }   # TAG FIELD: one number of b1's money line
div() { awk -v a="${1:-0}" -v b="${2:-0}" 'BEGIN { printf "%.3f", (b + 0 != 0) ? (a + 0) / (b + 0) : 0 }'; }   # A ÷ B
restore_cfg() { [ -e "$HW8_RAW/cfg-per-use.txt" ] || return 0; B_RESERVE='' B_BUDGET='' hw8_by cfg b1 >/dev/null 2>&1; rm -f "$HW8_RAW/cfg-per-use.txt"; }   # whatever ends this script
trap 'restore_cfg; hw8_finish' EXIT
# shellcheck disable=SC2016   # the portal's shell expands this one
floor() { gwr 'n=0; for L in /tmp/tg-v2/log/tollgated.log /tmp/tg-v2/run/tollgated.log; do [ -f "$L" ] || continue; n=$(grep -c "shaped=4096" "$L" 2>/dev/null); break; done; echo "${n:-0}"' 30 </dev/null | tail -n 1; }   # the gateway's logged seconds at the floor (4096 B/s), counted so far

# ---------------------------------------------------------------- A. reserve mode, the rail's config
hw8_buy b1 "$DEMAND"; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_rc "A: b1's stack starts and its class shows" "$rc" 0
hw8_check "A: the class is 125 percent of the demand" "$(gpeer b1 shaped_rate)" "$RES"
hw8_sleep 5 || exit 2
hw8_begin r0 b1
hw8_sleep "$IDLE" || exit 2
hw8_begin r1 b1
hw8_pullbg dl b1 "$DL" 25
hw8_sleep "$DL" || exit 2
hw8_pullend dl > "$HW8_RAW/pull-dl.sum"
hw8_end r2 b1
mline r0 r1; hw8_rc "A: the idle minute's money line is computed" "$?" 0
mline r1 r2; hw8_rc "A: the download's money line is computed" "$?" 0
d=$(num r0-r1 drawn)
hw8_num A_reserve_idle_drawn_Bps "$(div "$d" "$IDLE")" B/s
hw8_range "A reserve, idle: drawn is the reserved rate (within 3 percent)" "$(div "$d" $(( RES * IDLE )))" 0.97 1.06
d=$(num r1-r2 drawn); rx=$(num r1-r2 rx)
hw8_num A_reserve_dl_Bps "$(div "$rx" "$DL")" B/s
hw8_num A_reserve_dl_drawn_over_rx "$(div "$d" "$rx")"
hw8_range "A reserve, download: charged 0–6 percent over what b1 received" "$(div "$d" "$rx")" 1.00 1.06
hw8_num A_reserve_dl_rx_MB "$(( ${rx:-0} / 1000000 ))" MB
hw8_note "A: $(grep '^money b1' "$HW8_RAW/money-r1-r2.txt" | cut -c1-260)"

# ---------------------------------------------------------------- B. pay-per-use: reserve off, a budget for the same window
B_RESERVE=false B_BUDGET=$(( DEMAND * 30 )) hw8_by cfg b1 > "$HW8_RAW/cfg-per-use.txt" 2>&1; hw8_rc "B: b1's buying block is rewritten" "$?" 0
hw8_note "B: $(tail -n 1 "$HW8_RAW/cfg-per-use.txt" | cut -c1-200)"
hw8_buy b1 "$DEMAND"; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_rc "B: b1's stack restarts and its class shows" "$rc" 0
hw8_num B_reserved_rate_on_the_gateway "$(gpeer b1 reserved_rate)" B/s
hw8_sleep 5 || exit 2
hw8_begin u0 b1
hw8_sleep "$IDLE" || exit 2
hw8_begin u1 b1
f0=$(floor)
hw8_pullbg dl2 b1 "$DL" 25
hw8_sleep "$DL" || exit 2
hw8_pullend dl2 > "$HW8_RAW/pull-dl2.sum"
f1=$(floor)
hw8_end u2 b1
mline u0 u1; hw8_rc "B: the idle minute's money line is computed" "$?" 0
mline u1 u2; hw8_rc "B: the download's money line is computed" "$?" 0
d=$(num u0-u1 drawn)
hw8_num B_peruse_idle_drawn_Bps "$(div "$d" "$IDLE")" B/s
hw8_range "B per-use, idle: nothing is drawn (under 1 percent of the reserved rate)" "$(div "$d" $(( RES * IDLE )))" 0 0.01
d=$(num u1-u2 drawn); rx=$(num u1-u2 rx)
hw8_num B_peruse_dl_Bps "$(div "$rx" "$DL")" B/s
hw8_num B_peruse_dl_drawn_over_rx "$(div "$d" "$rx")"
hw8_range "B per-use, download: drawn is what b1 received (within 2 percent)" "$(div "$d" "$rx")" 0.98 1.02
fl=$(( ${f1:-0} - ${f0:-0} ))
hw8_num B_peruse_floor_s "$fl" s
hw8_range "B per-use: no second at the floor (a window that ran out)" "$fl" 0 0
hw8_note "B: $(grep '^money b1' "$HW8_RAW/money-u1-u2.txt" | cut -c1-260)"

# ---------------------------------------------------------------- the rail's config again
restore_cfg; hw8_rc "b1's buying block is the rail's again" "$?" 0
numv() { sed -n "s/^num $1=//p" "$HW8_EXP/numbers.txt" | head -n 1; }
a_idle=$(numv A_reserve_idle_drawn_Bps); a_idle=${a_idle% *}; a_dl=$(numv A_reserve_dl_drawn_over_rx); a_dl=${a_dl% *}
b_idle=$(numv B_peruse_idle_drawn_Bps); b_idle=${b_idle% *}; b_dl=$(numv B_peruse_dl_drawn_over_rx); b_dl=${b_dl% *}
# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="reserve: idle ${a_idle:-?} B/s, ${a_dl:-?} x received | per-use: idle ${b_idle:-?} B/s, ${b_dl:-?} x received, $fl s at the floor"
hw8_done
