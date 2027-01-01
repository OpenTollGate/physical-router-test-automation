#!/usr/bin/env bash
# The bench lease of the selftest (the dry run of the 8-hour rail, selftest/parts/8h.sh): the genuine
# CLI, every call on the selftest's own lock file. scripts/hw-bench-lease is machine-global by default
# (~/.hermes/state/bench-mt3000.lock, the one mutex of the bench): the dry run must neither wait on it
# nor hold it, so it takes the lock file as an argument wherever it is called. The runner's lock, status
# and require go through this wrapper (HW8_LEASE of tg-v2-hw-8h.sh); the commands, the lock itself and
# the output are the real ones.
# Installed as $T/tg-v2-hw-bench-lease-scoped beside the rendered tg-v2-hw-bench-lease and its
# lib/bench_lock.py; the lock file is bench.lock in the same directory.
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
cmd=${1:-status}; [ $# -gt 0 ] && shift
exec /usr/bin/python3 "$here/tg-v2-hw-bench-lease" "$cmd" --lock "$here/bench.lock" "$@"
