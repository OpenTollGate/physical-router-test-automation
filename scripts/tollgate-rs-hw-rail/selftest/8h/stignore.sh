#!/usr/bin/env bash
# BUDGET: 2
# EXPECT: no verdict — SIGKILL ends it and SIGKILL lets no trap run: exit.txt and DIGEST.txt stay missing
# The dry run's "no verdict" (selftest/parts/8h.sh): an experiment that ignores TERM. Only KILL ends
# it, and KILL leaves the EXIT trap no time — the runner's `wait` says NO VERDICT (and exits 0: a
# missing verdict is not a pass), its deadman would have stopped it at budget + 15 min.
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1 b2 b3
trap '' TERM   # children inherit it (sleep included): systemctl kill --signal=TERM reaches nothing
hw8_note "an experiment that ignores TERM: only KILL ends it, and KILL leaves no verdict"
hw8_sleep 600 || exit 2
hw8_done
