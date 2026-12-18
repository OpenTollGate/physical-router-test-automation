#!/usr/bin/env bash
# BUDGET: 2
# EXPECT: exit 2 — three lease polls without an answer end the experiment ABORTED; the portal's lease itself stays ARMED
# The dry run's "the portal goes silent" (selftest/parts/8h.sh): run with HW8_W=…/tg-v2-hw-node-lost.sh
# (selftest/shims/node-lost.sh: `status` answers nothing, exit 255) and HW8_LEASE_POLL=1, so that
# hw8_sleep meets the unanswered poll on its first second. The lease is not lost in fact — the
# runner's own node.sh still sees it ARMED — only the experiment's view of it is.
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_note "the experiment whose portal goes silent: HW8_W is a door that answers nothing"
hw8_sleep 120 || exit 2
hw8_done
