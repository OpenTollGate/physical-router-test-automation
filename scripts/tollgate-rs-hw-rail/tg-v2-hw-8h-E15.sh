#!/usr/bin/env bash
# BUDGET: 60
# EXPECT: exit 0 — on V5 the session's workload holds for the hour with what happens in it: every downloading payer's floor is under 0.5 per cent of its link seconds and its surplus under 3 ms of budget per second (the plan's "floor ≈ 0, surplus ≈ 0"; V0's numbers are E14's), the idle payer in its reserved class is delivered nothing; b2's node restarts under its rhythm and the gateway keeps what b2 paid for, nothing is charged for its time down, its downloads are whole after it; b3 and r away 30 s are out of the gateway's allowed set and still known, nothing is delivered to them meanwhile, their classes are back at the return
# E15 (plan v2 §6): the soak of the session's workload with its events, on V5 — E14's engine (the
# four payers, the sampler, the portal's echoes, the analyzer) for 54 min of window inside the hour
# the session gives it, with the plan's events at their minutes: b2's node restarts at 20 min (its
# budget must survive), b3 is away 30 s at 40 min and r at 50 min (out of the gateway's allowed set
# while away, nothing delivered meanwhile). E14's numbers are checks here, at the plan's thresholds;
# its own rows say the window is whole. The baseline is E14 on V0.
# Env as E14's (HW8_SOAK_EVENTS, HW8_SOAK_AWAY, HW8_SOAK_PULL_SECS, HW8_SOAK_SAMPLE_SECS,
#      HW8_SOAK_MESH_SECS, HW8_SOAK_MAX_FLOOR_PCT, HW8_SOAK_MAX_SURPLUS_MS_PER_S,
#      HW8_SOAK_IDLE_MAX_B, HW8_SOAK_CLOSE …).
set -uo pipefail
HW8_NEED_VARIANT=${HW8_NEED_VARIANT-V5} HW8_SOAK_SECS=${HW8_SOAK_SECS-3240}
HW8_SOAK_EVENTS=${HW8_SOAK_EVENTS-"20:b2restart 40:b3away 50:raway"} HW8_SOAK_MAX_FLOOR_PCT=${HW8_SOAK_MAX_FLOOR_PCT-0.5} HW8_SOAK_MAX_SURPLUS_MS_PER_S=${HW8_SOAK_MAX_SURPLUS_MS_PER_S-3}
export HW8_NEED_VARIANT HW8_SOAK_SECS HW8_SOAK_EVENTS HW8_SOAK_MAX_FLOOR_PCT HW8_SOAK_MAX_SURPLUS_MS_PER_S
exec bash "$(dirname "$(readlink -f "$0")")/tg-v2-hw-8h-E14.sh" "$@"
