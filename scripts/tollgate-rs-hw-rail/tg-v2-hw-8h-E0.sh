#!/usr/bin/env bash
# BUDGET: 20
# EXPECT: exit 0 — every tool of the rail answers on this portal: three buyer stacks pay and are shaped, the stranger and the clone come up, the policer holds a rate, the sampler and the tc output are read, all of it is down again
# E0 (plan v2 §6): does every tool work on this portal today? The first run of the session — a FAIL here
# is fixed before anything else starts. One check per tool, so the failing line names the tool. Nothing
# is measured beyond the tools: the numbers of the pulls are notes for E2.
# Env: HW8_PULL (seconds of one payer's pull, 10).
set -uo pipefail
# shellcheck source=/dev/null   # the rail's library, wherever the work directory is
. "${HW8_LIBSH:-${TG_HW_HOME:-/tmp/opencode}/tg-v2-hw-8h-lib.sh}"
hw8_exp_init
hw8_require b1 b2 b3 s

PULL=${HW8_PULL:-10}
declare -A DEM=([b1]=2500000 [b2]=5000000 [b3]=8000000)
# shellcheck disable=SC2034   # the library's EXIT trap reads HW8_LEASE_LOST
stop_on() { [ "$1" != 3 ] || HW8_LEASE_LOST=1; exit 2; }   # 3 the lease is gone, 4 the runner's stop: the trap writes the verdict
npull() {  # NAME ID SECS: a station without a stack (the stranger, the clone) pulls with a bare curl from its own namespace
  local out
  hw8_props "$2"
  out=$(ip netns exec "$HW8_NS" curl -s --max-time "$3" -o /dev/null -w 'http=%{http_code} bytes=%{size_download} speed_Bps=%{speed_download} time=%{time_total}\n' "$ORIGIN" </dev/null 2>&1)
  printf '%s\n' "$out" > "$HW8_RAW/pull-$1.txt"
  head -n 1 "$HW8_RAW/pull-$1.txt"
}

# 1. three stacks: each pays, is shaped to 125 percent of its demand, and pulls through the gateway
hw8_begin tools b1 b2 b3; hw8_rc "a mark of the three payers is taken" "$?" 0
for id in b1 b2 b3; do
  d=${DEM[$id]}
  hw8_buy "$id" "$d"; rc=$?
  case $rc in 3|4) stop_on "$rc" ;; esac
  hw8_bool "$id: its stack starts and its class shows" "$rc" true
  hw8_check "$id: the class is 125 percent of its demand" "$(gpeer "$id" shaped_rate)" $(( d * 5 / 4 ))
  l=$(hw8_pull "E0-$id" "$id" "$PULL")
  hw8_has "$id: a pull through the gateway" "$l" '^http=200 bytes=[1-9][0-9]* speed_Bps=[0-9]+'
  hw8_num "${id}_pull_Bps" "$(sed -n 's/.*speed_Bps=\([0-9]*\).*/\1/p' <<<"$l" | head -n 1)" B/s
done

# 2. the gateway's eye: the sampler at 2 Hz, and the tc output the parsers read (the JSON's shape for V3)
hw8_gwsample_start E0 2; hw8_rc "the gateway's sampler starts" "$?" 0
hw8_sleep 10 || exit 2
hw8_gwsample_stop E0 >/dev/null
py sampler --peers "$PEERS" "$HW8_RAW/gw-E0.log" > "$HW8_RAW/gw-E0.csv" 2> "$HW8_RAW/gw-E0.err"; rc=$?
hw8_rc "the gateway's sampler log parses" "$rc" 0
hw8_range "the sampler's rows (2 Hz for 10 s)" "$(($(wc -l < "$HW8_RAW/gw-E0.csv") - 1))" 12 60
gwr 'tc -s class show dev br-lan' 30 </dev/null > "$HW8_RAW/tc-class.txt"
py parse-classes < "$HW8_RAW/tc-class.txt" > "$HW8_RAW/tc-class.rows" 2>&1; rc=$?
hw8_rc "tc -s class show parses into rows" "$rc" 0
hw8_range "one class row per paying station" "$(wc -l < "$HW8_RAW/tc-class.rows")" 3 40
gwr 'tc -j -s class show dev br-lan 2>&1' 30 </dev/null > "$HW8_RAW/tc-class.json"
shape=$(python3 -c 'import json, sys
try:
    d = json.load(open(sys.argv[1]))
    e = d[0] if isinstance(d, list) and d and isinstance(d[0], dict) else {}
    print("list", len(d) if isinstance(d, list) else 0, "keys", ",".join(sorted(e)))
except Exception as ex:
    print("unparsable:", ex)' "$HW8_RAW/tc-class.json")
hw8_has "tc -j -s class show is a list of class objects" "$shape" '^list [1-9][0-9]* keys [a-z]'
hw8_note "tc -j -s class shape: $shape"

# 3. the money line of the three payers over their pulls
hw8_end toole b1 b2 b3; hw8_rc "the end mark is taken" "$?" 0
py money --peers "$PEERS" "$HW8_MARKS/tools" "$HW8_MARKS/toole" "${HW8_MAXRATIO:-0.02}" > "$HW8_RAW/money-E0.txt" 2>&1 </dev/null; rc=$?
hw8_rc "the money line is computed" "$rc" 0
hw8_has "the money line: its summary ends without an anomaly" "$(cat "$HW8_RAW/money-E0.txt")" '^money summary: payers=[0-9]+ clean=[0-9]+ noted=[0-9]+ anomaly=0$'
hw8_range "the three payers paid (a money line with a payment each)" "$(grep -cE '^money b[123]: paid \+[1-9][0-9]* ' "$HW8_RAW/money-E0.txt")" 3 3
hw8_check "the money line: no anomaly" "$(grep -c '^MONEY-ANOMALY' "$HW8_RAW/money-E0.txt")" 0

# 4. the stranger: an address nobody paid from; one pull (its speed is E2's number); no peer of the gateway
out=$(hw8_by stranger); hw8_rc "the stranger's address is set" "$?" 0
l=$(npull E0-s s 5)
hw8_has "the stranger's pull answers" "$l" '^http=[0-9]{3} bytes=[0-9]+ speed_Bps=[0-9]+'
hw8_num stranger_pull_Bps "$(sed -n 's/.*speed_Bps=\([0-9]*\).*/\1/p' <<<"$l" | head -n 1)" B/s
ips=$(gsnap </dev/null | python3 -c 'import json, sys
try:
    print(" ".join(str(p.get("ip")) for p in json.load(sys.stdin).get("peers") or []))
except Exception:
    print("unparsable")')
hw8_check "the stranger is no peer of the gateway" "$(tr ' ' '\n' <<<"$ips" | grep -cx -- "${CLIENT%.*}.253")" 0

# 5. the clone: b1's address on another MAC; up, one pull (recorded: E12 is not in this session), down
out=$(hw8_by up x); hw8_has "the clone's wire comes up" "$out" '^x: up '
l=$(npull E0-x x 5)
hw8_has "the clone's pull answers" "$l" '^http=[0-9]{3} bytes=[0-9]+ speed_Bps=[0-9]+'
hw8_num clone_pull_Bps "$(sed -n 's/.*speed_Bps=\([0-9]*\).*/\1/p' <<<"$l" | head -n 1)" B/s
out=$(hw8_by down x); hw8_has "the clone's wire goes down" "$out" '^x: down'

# 6. the policer at b1's door: a class of 3.1 MB/s over a 6 mbit wire, then off
pol() { hw8_props b1; ip netns exec "$HW8_NS" tc filter show dev "$HW8_LINK" ingress 2>/dev/null | grep -c police; }
out=$(hw8_by policer b1 6mbit); hw8_rc "the policer is set" "$?" 0
hw8_check "the policer's filter is on b1's wire" "$(pol)" 1
l=$(hw8_pull E0-pol b1 8)
rate=$(sed -n 's/.*speed_Bps=\([0-9]*\).*/\1/p' <<<"$l" | head -n 1)
hw8_num b1_polled_Bps "${rate:-0}" B/s
hw8_range "b1's pull is held at the policer's rate (6 mbit = 750 kB/s)" "${rate:-x}" 1 800000
out=$(hw8_by policer b1 off); hw8_rc "the policer is off" "$?" 0
hw8_check "no policer is left on b1's wire" "$(pol)" 0

# 7. everything down again
out=$(hw8_by down all); hw8_rc "down all" "$?" 0
left=0
for id in b2 b3 s x; do hw8_props "$id"; [ -e "/run/netns/$HW8_NS" ] && left=$((left + 1)); done
hw8_check "no station of the buyers script is left" "$left" 0
out=$(hw8_by status b1); hw8_has "b1's stack is down" "$out" 'stack=stopped'
hw8_note "portal: $(gwload </dev/null | tr '\n' ' ')"

# shellcheck disable=SC2034   # hw8_digest prints it
HW8_CONCLUSION="$HW8_NFAIL of $(( HW8_NPASS + HW8_NFAIL )) tool check(s) failed"
hw8_done
