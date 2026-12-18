#!/usr/bin/env bash
# BUDGET: 2
# EXPECT: exit 2 — stopped by a signal (systemctl kill): ABORTED; exit.txt and DIGEST.txt are the EXIT trap's
# The dry run's "it does not end by itself" (selftest/parts/8h.sh): the experiment sleeps under its
# budget until something stops it. hw8_sleep returns 1 on the runner's stop file, a signal or a lease
# that is gone; `|| exit 2` keeps that from falling through to hw8_done and a PASS over nothing.
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1 b2 b3
hw8_note "the experiment that does not end by itself: it sleeps until something stops it"
hw8_sleep 600 || exit 2
hw8_done
