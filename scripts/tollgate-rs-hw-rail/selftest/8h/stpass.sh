#!/usr/bin/env bash
# BUDGET: 2
# EXPECT: exit 0 — the four payers known to the gateway, b1 and b2 shaped to 125 percent of their demands, two marks and one pull in the record
# The dry run's "it all works" (selftest/parts/8h.sh): one experiment through the whole library on
# the stand-ins, the steps a real one takes — require the payers, buy, marks before and after, a
# pull — ending PASS. Run once before `radio lease` it ends SETUP instead (r is not leased): that is
# the second check of it. Env: HW8_WANT_VARIANT (the variant line the run expects).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1 b2 b3 r
if [ -n "${HW8_WANT_VARIANT:-}" ]; then hw8_check "the variant of this run" "$(cat "$HW8_EXP/variant.txt")" "$HW8_WANT_VARIANT"; fi
hw8_check "b1's wire address" "$(ip netns exec tg-v2-buyer ip -4 -br addr show tg-b0 | awk '{print $3}' | cut -d/ -f1)" "$CLIENT"
hw8_num payers "${#HW8_PAYERS[@]}"
hw8_buy b1 4000000 || exit 3
hw8_check "b1 is shaped to 125 percent of its demand" "$(gpeer b1 shaped_rate)" 5000000
hw8_buy b2 5000000 || exit 3
hw8_check "b2 is shaped to 125 percent of its demand" "$(gpeer b2 shaped_rate)" 6250000
hw8_begin base b1 b2 b3 r || exit 3
hw8_sleep 3 || exit 2
hw8_end after b1 b2 b3 r
hw8_num marks "$(find "$HW8_MARKS" -name '*.gw.json' | wc -l)"
hw8_pull once b1 2
hw8_has "the pull went through the gateway" "$(cat "$HW8_RAW/pull-once.txt")" '^http=200 bytes=[1-9][0-9]* '
hw8_done
