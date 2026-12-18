#!/usr/bin/env bash
# BUDGET: 18
# EXPECT: exit 0 — on V5 a radio payer whose node went away is parked as a wire payer is: while it is away (20, 45, 75, 100 s) nothing is delivered to its address and nothing is drawn; back, its class is there within 2 s; after the 120 s park the address is a stranger's again — a new pull at radio speed, unmetered. The baseline is E5's radio part on V0
# B2 (plan v2 §6): finding 8 A/B on the radio — E5's harness in the parked mode: the radio payer's node
# away 20, 45, 75, 100 and 150 s, its pull running on; its receive counter read by hand at the stop, at
# 118 s, before the second pull (125 s) and at the return. Env as E5's (HW8_RADIO_AWAYS, HW8_RDEMAND,
# HW8_RTAIL, HW8_HOLD, HW8_LATE, HW8_LATE_MIN_OVER …).
set -uo pipefail
HW8_AWAY_MODE=parked
HW8_AWAYS="" HW8_RADIO_AWAYS=${HW8_RADIO_AWAYS-"20 45 75 100 150"} HW8_RTAIL=${HW8_RTAIL:-30} HW8_LATE_MIN_OVER=${HW8_LATE_MIN_OVER:-1.5}
HW8_NEED_VARIANT=${HW8_NEED_VARIANT-V5}
export HW8_AWAY_MODE HW8_AWAYS HW8_RADIO_AWAYS HW8_RTAIL HW8_LATE_MIN_OVER HW8_NEED_VARIANT
exec bash "$(dirname "$(readlink -f "$0")")/tg-v2-hw-8h-E5.sh" "$@"
