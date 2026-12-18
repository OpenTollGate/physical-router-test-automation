#!/usr/bin/env bash
# BUDGET: 2
# EXPECT: exit 4 — a sanity check of the rail itself failed: nothing was measured, the run is UNSURE, not FAIL
# The dry run's "the rail cannot tell" (selftest/parts/8h.sh).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1
hw8_sanity "the rail against itself" yes no
hw8_begin base b1 || exit 3
hw8_end after b1
hw8_done
