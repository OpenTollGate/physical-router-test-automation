#!/usr/bin/env bash
# BUDGET: 20
# EXPECT: exit 0 — on V2 a payer whose node went away is parked, not forgotten: while it is away nothing is delivered to its address (restarted at once, away 30 s, away 150 s) and nothing is drawn; back, its class is there within 2 s and no second runs without shape; after the 120 s park the address is a stranger's again — a new pull at wire speed, unmetered (finding 8 bounded, not closed)
# E7 (plan v2 §6): finding 8 A/B on V2 — E5's harness in the parked mode: b1's node restarted at once,
# away 30 s, away 150 s (past the 120 s park); from 125 s a second pull (the rail rule of plan v2 §4a: a
# departed payer's address stays shut for 120 s — a check that expects a stranger waits 125 s or more).
# The baseline is E5 on V0. Env as E5's (HW8_AWAYS, HW8_LEAD, HW8_TAIL, HW8_HOLD, HW8_LATE, …).
set -uo pipefail
HW8_AWAY_MODE=parked
HW8_AWAYS=${HW8_AWAYS-"0 30 150"} HW8_NO_RADIO=${HW8_NO_RADIO:-1} HW8_NEED_VARIANT=${HW8_NEED_VARIANT-V2}
export HW8_AWAY_MODE HW8_AWAYS HW8_NO_RADIO HW8_NEED_VARIANT
exec bash "$(dirname "$(readlink -f "$0")")/tg-v2-hw-8h-E5.sh" "$@"
