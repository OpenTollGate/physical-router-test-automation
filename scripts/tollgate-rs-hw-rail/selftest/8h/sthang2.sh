#!/usr/bin/env bash
# BUDGET: 1
# EXPECT: exit 2 — by the experiment deadman: DEADMAN.txt, the unit stopped, the stations down, the leases kept
# The dry run's "the budget is over" (selftest/parts/8h.sh): an experiment past its budget, with the
# deadman timer re-armed by the part to a few seconds (the runner arms it at budget + 15 min).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1 b2 b3
hw8_buy b2 5000000 || exit 3
hw8_note "past its budget: the deadman stops it"
hw8_sleep 600 || exit 2
hw8_done
