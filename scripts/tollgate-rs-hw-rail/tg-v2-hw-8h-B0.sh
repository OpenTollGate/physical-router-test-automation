#!/usr/bin/env bash
# BUDGET: 15
# EXPECT: exit 0 — on the radio payer: MemAvailable ≈ 78 MB after the push; the capacity probe (30 s, before paying) gives the radio's raw goodput; with the stack up ≥ 35 MB; r is a peer with its class, pays and pulls 10 s; the stack is down again
# B0 (plan v2 §6): does the radio buyer work on this node today? Lane B's first run, after the runner's
# `radio lease` and `radio push` (C0, its sha256 read back by the push). It ends with the stack's decision
# as the plan's rule says: ≥ 35 MB with the stack up → the full stack (PASS); 25–35 MB → the lean stack
# (FAIL: the runs after it start the stack without the local mintd); under 25 MB → B-lite (FAIL: R never
# pays from here; only the capacity probe and the D4 probes).
# Env: HW8_CAP (seconds of the capacity probe, 30), HW8_DEMAND (B/s, 2500000), HW8_PULL (seconds, 10).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require r

CAP=${HW8_CAP:-30}
DEMAND=${HW8_DEMAND:-2500000}
PULL=${HW8_PULL:-10}
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
mem() { rnc mem </dev/null 2>&1 | sed -n 's/.*MemAvailable=\([0-9]*\).*/\1/p' | head -n 1; }   # kB
bps() { sed -n 's/.*speed_Bps=\([0-9]*\).*/\1/p' <<<"$1" | head -n 1; }

# 1. the node after the push: its memory, and the portal's mesh stations with their byte counters
kb=$(mem); hw8_num mem_after_push_MB "$(( ${kb:-0} / 1000 ))" MB
hw8_range "MemAvailable after the push (the plan expects ≈ 78 MB)" "${kb:-x}" 60000 120000
hw8_meshpeers B0-before > "$HW8_RAW/meshpeers-B0-before.rows"; hw8_rc "the portal's mesh stations are read" "$?" 0
hw8_range "the portal's mesh has stations" "$(grep -c . "$HW8_RAW/meshpeers-B0-before.rows")" 1 8
hw8_note "mesh before: $(cut -c1-110 "$HW8_RAW/meshpeers-B0-before.rows" | tr '\n' ';')"

# 2. the capacity probe: 30 s of download BEFORE paying (a stranger rides free: the radio's raw goodput)
hw8_begin cap r; hw8_rc "the begin mark is taken" "$?" 0
l=$(hw8_pull B0-cap r "$CAP"); cap=$(bps "$l")
hw8_has "the capacity probe answers" "$l" '^http=[0-9]{3} bytes=[0-9]+ speed_Bps=[0-9]+'
hw8_num capacity_Bps "${cap:-0}" B/s
hw8_range "the radio's raw goodput is not zero (a stranger rides the radio too)" "${cap:-x}" 10000 200000000
hw8_note "capacity probe: $l"

# 3. the stack up with its demand, and its class on the gateway
hw8_rstart "$DEMAND"; rc=$?
case $rc in 3|4) stop_on "$rc" ;; esac
hw8_bool "the stack comes up and its class shows" "$rc" true
up=$(( 1 - rc ))   # 1 when its class showed
st=$(rnc status </dev/null 2>&1)
hw8_has "the node runs the stack (processes under the payload)" "$st" '^procs: [0-9]'
hw8_has "r is a peer of the gateway" "$(gpeer r pubkey)" '^[0-9a-f]{66}$'
hw8_check "r: the class is 125 percent of its demand" "$(gpeer r shaped_rate)" $(( DEMAND * 5 / 4 ))
oom=$(rnc oom </dev/null 2>&1); hw8_note "oom_score_adj: $(head -c 200 <<<"$oom")"
procs=$(tr ' ' '\n' <<<"$oom" | grep -c '='); adj=$(tr ' ' '\n' <<<"$oom" | grep -c '=1000$')
hw8_range "the payload runs its three daemons (a process count under the payload)" "$procs" 3 10
hw8_check "every daemon of the payload loses the memory race first (oom_score_adj 1000)" "$adj" "$procs"

# 4. the plan's rule: the memory with the stack up
kbup=$(mem); hw8_num mem_with_stack_MB "$(( ${kbup:-0} / 1000 ))" MB
hw8_range "MemAvailable with the stack up: the full stack needs ≥ 35 MB" "${kbup:-x}" 35000 400000

# 5. r pays and pulls; the money line from the wallet copy too (the node's own view of what it paid)
HW8_MARK_WALLET=1 hw8_begin paid r; hw8_rc "the begin mark of the paid pull is taken" "$?" 0
l=$(hw8_pull B0-paid r "$PULL"); rate=$(bps "$l")
hw8_has "r pays and pulls through the gateway" "$l" '^http=200 bytes=[1-9][0-9]* speed_Bps=[1-9][0-9]*'
hw8_num r_pull_Bps "${rate:-0}" B/s
hw8_num r_pull_over_capacity "$(awk -v r="${rate:-0}" -v c="${cap:-0}" 'BEGIN { printf "%.2f", (c > 0) ? r / c : 0 }')"
hw8_range "r's pull is shaped to its class (demand x 1.25, 4 percent over at most)" "${rate:-x}" 1 $(( DEMAND * 13 / 10 ))
mp=$(hw8_meshping B0); hw8_note "mesh ping, stack up: $mp"
hw8_meshpeers B0-after > "$HW8_RAW/meshpeers-B0-after.rows"
hw8_note "mesh after: $(cut -c1-110 "$HW8_RAW/meshpeers-B0-after.rows" | tr '\n' ';')"
HW8_MARK_WALLET=1 hw8_end paide r; hw8_rc "the end mark of the paid pull is taken" "$?" 0
py money --peers "$PEERS" "$HW8_MARKS/paid" "$HW8_MARKS/paide" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-B0.txt" 2>&1 </dev/null; rc=$?
hw8_rc "the money line is computed" "$rc" 0
hw8_has "the money line holds r's wallet" "$(cat "$HW8_RAW/money-B0.txt")" '^money r: .* wallet [+-][0-9]+ '
hw8_check "the money line: no anomaly" "$(grep -c '^MONEY-ANOMALY' "$HW8_RAW/money-B0.txt")" 0
hw8_note "money: $(grep '^money r:' "$HW8_RAW/money-B0.txt" | cut -c1-300)"

# 6. the stack down, and the node's memory without it
hw8_rstop; hw8_rc "the stack goes down" "$?" 0
st=$(rnc status </dev/null 2>&1)
hw8_has "no process of the payload is left on the node" "$st" '^procs: *$'
kb=$(mem); hw8_num mem_after_stack_MB "$(( ${kb:-0} / 1000 ))" MB
hw8_note "node after: $(head -c 300 <<<"$st" | tr '\n' ';')"

# 7. the plan's rule, in the conclusion: the stack lane B runs from here
# shellcheck disable=SC2034   # hw8_digest prints it
if [ "${up:-0}" != 1 ]; then HW8_CONCLUSION="the stack did not come up on this node: lane B ends here as a finding (the mipsel client C0)"
elif [ "${kbup:-0}" -ge 35000 ]; then HW8_CONCLUSION="the full stack stays: MemAvailable ${kbup} kB with it up, capacity ${cap:-0} B/s — lane B runs B1–B5 as planned"
elif [ "${kbup:-0}" -ge 25000 ]; then HW8_CONCLUSION="the lean stack: MemAvailable ${kbup} kB with the stack up (25–35 MB) — the runs after it start it without the local mintd"
else HW8_CONCLUSION="B-lite: MemAvailable ${kbup} kB with the stack up (under 25 MB) — R never pays; only the capacity probe and the D4 probes"
fi
hw8_done
