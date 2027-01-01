#!/usr/bin/env bash
# BUDGET: 2
# EXPECT: exit 1 — the check that fails on purpose is the only failure
# The dry run's "a finding" (selftest/parts/8h.sh): a check that does not hold ends the experiment
# FAIL (exit 1); the marks are there all the same and the station is cleaned.
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1 b2 b3
hw8_check "a check that fails on purpose" 1 2
hw8_begin base b1 || exit 3
hw8_end after b1
hw8_done
