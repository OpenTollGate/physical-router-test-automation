# shellcheck shell=bash
# Part of selftest.sh: tg-v2-hw-8h.sh — the dry run of the 8-hour session on stand-ins: the runner from
# `lock` to `close`, every command once, with the safety chain driven by hand where it needs a hand.
# The stand-ins: selftest/fakenet.sh (the bench LAN in namespaces), selftest/fake-ssh.sh (the door into
# the nodes), selftest/faked.c (the daemons), selftest/fake-t1.sh and selftest/fake-teardown.sh (t1's
# preflight is real, and so are its stage and teardown against the stand-ins, with the packages step
# replaced), the scoped bench lease (selftest/lease-scoped.sh) and the labgrid shim. What has to hold:
# every command's lines and exit code; a pass, a fail and an unsure verdict; TERM, the stop file, a signal
# ignored; the deadman of an experiment that did not end; a lease that loses its controller; the deadman
# of a lease whose node does not put itself back; the watchdog; a session closed and staged again;
# nothing of the lane left on the host. About 17 minutes; root, systemd, gcc, python3, nft and tc.
# shellcheck source-path=scriptdir disable=SC1091
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# shellcheck disable=SC2034
ST_PART=8h

PFX=tg-v2-st8h                          # the runner's unit prefix: nothing it starts is named tg-v2-8h-*
GW=198.51.100.61 RADIO=198.51.100.199
W=$T/tg-v2-hw-node.sh                   # the lease script by hand: what the runner's `radio …` wraps
S8RUN=$T/tg-v2-hw/evidence/8h/selftest  # what `init selftest` makes
SNAP=(python3 "$RAIL/selftest/fakesnap.py")   # the fixture maker
KP=tg-v2-lease-keeper-8hportal.service  # the keepers' units are the lease script's own, not the prefix's
KR=tg-v2-lease-keeper-8hradio.service

lane_units() { systemctl list-units --all --no-legend --plain 'tg-v2-*' 2>/dev/null | awk '{print $1}'; }
lane_netns() { ip netns list | awk '{print $1}' | grep -E '^(tg-v2|st8h)'; }
lane_links() {  # the lane's links on the host: the network's (st-*) and the stations' (a veth's @ifN is not a name)
  ip -o link show | awk -F': ' '{print $2}' | sed 's/@.*//' | grep -E '^(st-|tg-(b[0-9]+|o0|s0|x0))' | sort -u
}
leftovers() {  # the processes of the lane that are still alive, by their program: a file of ours, or a daemon's
  local p
  for p in /proc/[0-9]*; do readlink "$p/exe" 2>/dev/null | grep -qE "^($T/|/tmp/tg-v2/)" && echo "${p#/proc/}"; done |
    sort -n | tr '\n' ' '
}
evlist() { find /tmp/opencode/tg-v2-hw/evidence -maxdepth 3 2>/dev/null | sort | tr '\n' ' '; }   # the real install's

clean_host() {  # 0: nothing of an earlier run, and the tools of the stand-ins
  local bad=0 m
  [ -z "$(lane_units)" ] || { echo "   units of an earlier run: $(lane_units | tr '\n' ' ')"; bad=1; }
  [ -z "$(lane_netns)" ] || { echo "   namespaces of an earlier run: $(lane_netns | tr '\n' ' ')"; bad=1; }
  [ -z "$(lane_links)" ] || { echo "   links of an earlier run: $(lane_links | tr '\n' ' ')"; bad=1; }
  [ ! -e /etc/config ] || { echo "   /etc/config: this host is a router, not a stand-in"; bad=1; }
  for m in sch_htb cls_fw; do
    modprobe -q "$m" 2>/dev/null
    if ! lsmod | awk '{print $1}' | grep -qx "$m" && [ ! -d "/sys/module/$m" ]; then
      echo "   module $m: not loaded"; bad=1
    fi
  done
  for m in /usr/bin/systemd-run /usr/bin/nsenter gcc python3 nft tc; do
    command -v "$m" >/dev/null || { echo "   $m: missing"; bad=1; }
  done
  return "$bad"
}

cleanup_8h() {  # the lane's, whatever happened: the units first (a unit's end takes its processes with it)
  local u n
  for u in $(lane_units); do systemctl stop "$u" 2>/dev/null; done
  [ -f "$T/tg-v2-hw-buyers.sh" ] && bash "$T/tg-v2-hw-buyers.sh" down all >/dev/null 2>&1
  [ -f "$T/tg-v2-hw-stations.sh" ] && bash "$T/tg-v2-hw-stations.sh" down >/dev/null 2>&1
  for u in $(lane_units); do systemctl stop "$u" 2>/dev/null; done
  [ -d "$T/n" ] && bash "$RAIL/selftest/fakenet.sh" net down >/dev/null 2>&1
  for n in $(lane_netns); do ip netns del "$n" 2>/dev/null; done
  for u in $(lane_units); do systemctl reset-failed "$u" 2>/dev/null; done
  for u in $(lane_links); do ip link del "$u" 2>/dev/null; done
  return 0
}
later cleanup_8h

step "the host"
out=$(clean_host); r=$?
echo "${out:-   clean: no unit, namespace or link of the lane; the tools are there}"
[ "$r" = 0 ] || exit 1
EV0=$(evlist); PROCS0=$(leftovers)
export PATH="$T/bin:$PATH"   # from here on ssh, systemd-run and labgrid-client are the stand-ins'
mkdir -p "$T/bin" "$T/tg-v2-hw/evidence"

step "the rail, rendered, with its stand-ins"
render --all || exit 1
for f in tg-v2-hw-8h.sh tg-v2-hw-8h-lib.sh tg-v2-hw-8h-lib.py tg-v2-hw-node.sh tg-v2-hw-lease-node.sh \
  tg-v2-hw-nclctl.sh tg-v2-hw-t1.sh tg-v2-hw-stage.sh tg-v2-hw-buyers.sh tg-v2-hw-stations.sh \
  tg-v2-hw-bench-lease tg-v2-hw-teardown.sh; do
  [ -s "$T/$f" ] || { bad "render: $f is missing"; exit 1; }
done
cp "$RAIL/selftest/fake-ssh.sh" "$T/bin/ssh"   # the door: its nodes table is $T/nodes (its default from $T/bin)
install -m 755 "$RAIL/selftest/shims/systemd-run" "$RAIL/selftest/shims/labgrid-client" "$T/bin/"
install -m 755 "$RAIL/selftest/shims/node-lost.sh" "$T/tg-v2-hw-node-lost.sh"
install -m 755 "$RAIL/selftest/lease-scoped.sh" "$T/tg-v2-hw-bench-lease-scoped"
install -m 755 "$RAIL/selftest/fake-t1.sh" "$T/t1.sh"
install -m 755 "$RAIL/selftest/fake-teardown.sh" "$T/teardown.sh"
for f in "$RAIL"/selftest/8h/st*.sh; do install -m 755 "$f" "$T/tg-v2-hw-8h-$(basename "$f" .sh).sh"; done
check "the eight experiments are in place" "$(find "$T" -maxdepth 1 -name 'tg-v2-hw-8h-st*.sh' | wc -l)" 8
gcc -O1 -Wall -o "$T/faked" "$RAIL/selftest/faked.c" 2>&1 | sed 's/^/   gcc: /'
[ -x "$T/faked" ] || { bad "faked.c does not build"; exit 1; }
for v in bin-x86 bin-arm bin-arm-v3 bin-mipsel; do   # one program for every target and every variant …
  mkdir -p "$T/tg-v2-hw/$v"
  for b in tollgated mintd merchantd; do cp "$T/faked" "$T/tg-v2-hw/$v/$b"; done
done
printf '\n# the stand-ins: variant V3\n' >> "$T/tg-v2-hw/bin-arm-v3/tollgated"   # … but V3 another sha256
check "V3 differs from V0 by its sha256" "$([ "$(sha256sum "$T/tg-v2-hw/bin-arm/tollgated" | cut -c1-64)" != \
  "$(sha256sum "$T/tg-v2-hw/bin-arm-v3/tollgated" | cut -c1-64)" ] && echo differs)" differs

step "the network of the stand-ins"
bash "$RAIL/selftest/fakenet.sh" net up || exit 1
bash "$RAIL/selftest/fakenet.sh" node up gw "$GW" 02:00:00:00:00:61 || exit 1
bash "$RAIL/selftest/fakenet.sh" node up radio "$RADIO" 02:00:00:aa:bb:99 || exit 1

R8=(env -u T TG_HW_HOME="$T" HW8_UNITPFX="$PFX" HW8_RUN="$S8RUN" HW8_T1="$T/t1.sh" HW8_STAGE="$T/tg-v2-hw-stage.sh"
  HW8_LEASE="$T/tg-v2-hw-bench-lease-scoped" HW8_LABGRID="$T/bin/labgrid-client" HW8_EVID="$T/evidence-copy"
  HW8_READY_TRIES=5 HW8_HOST_DEADMAN_SECS=1800 TD="$T/teardown.sh")
# The runner's environment as the session passes it: without NOLOCK, and without the part's T (a directory
# here, a timeout in the rail; R8 drops it with env -u T).
N8() { "${R8[@]}" bash "$T/tg-v2-hw-8h.sh" "$@"; }
# N8 under a clock: timeout runs commands, never functions
n8to() { timeout 900 "${R8[@]}" bash "$T/tg-v2-hw-8h.sh" "$@"; }
S8() { "${R8[@]}" HW8_NOLOCK=1 bash "$T/tg-v2-hw-8h.sh" "$@"; }   # a rehearsal: without the bench lease and the place
nd() { bash "$W" "$RADIO" "$@"; }    # the lease script by hand, on the radio payer …
gwn() { bash "$W" "$GW" "$@"; }      # … and on the portal
ndphase() { nd status 2>/dev/null | head -n 1; }
NOLEASE='^(phase: not armed)?$'   # no lease on a node: nothing armed, or the record purged (then status says nothing)
door() { timeout "${3:-60}" ssh "root@$1" "$2" </dev/null; }   # one command in a node: no /tmp/tg-v2/ in its text
# ADDR SCRIPT [SECS]: a script goes in on stdin, where the payload's path may be named
doorin() { timeout "${3:-60}" ssh "root@$1" 'sh -s' <<<"$2"; }
t1s() { sed -E 's/^([0-9]{2}:){2}[0-9]{2} //' "$1"; }   # t1 prefixes each of its own lines with the time
sincelast() {  # FILE RE: the lines from the last one that matches RE on (a keeper's log holds every start of it)
  RE="$2" awk 'BEGIN {n = 1} $0 ~ ENVIRON["RE"] {n = NR} {l[NR] = $0} END {for (i = n; i <= NR; i++) print l[i]}' "$1"
}
latest() { local d best=''; for d in "$S8RUN"/[0-9][0-9]-"$1"; do [ -d "$d" ] && best=$d; done; echo "$best"; }
hasq() {  # NAME TEXT RE: has, with the text's head when it does not hold
  if grep -qE -- "$3" <<<"$2"; then ok "$1"; else
    bad "$1"; echo "      want /$3/"; echo "      got: $(head -c 700 <<<"$2" | tr '\n' '|')"
  fi
}
pos() { if [ "${2:-0}" -gt 0 ] 2>/dev/null; then ok "$1 ($2)"; else bad "$1 ($2)"; fi; }
lt() { if [ "${2:-x}" -le "${3:-0}" ] 2>/dev/null; then ok "$1 ($2)"; else bad "$1 ($2)"; fi; }
runok() {  # NAME CMD…: CMD's exit 0 is the pass
  local n=$1 r; shift
  if "$@"; then ok "$n"; else r=$?; bad "$n (exit $r)"; fi
}
waitok() {  # NAME SECS FILE [RE]: waitfile, named
  local n=$1; shift
  if waitfile "$@"; then ok "$n"; else bad "$n"; fi
}
waitfile() {  # SECS FILE [RE]: the file holds RE within SECS (rc 1 when it does not; the caller names the check)
  local i re=${3:-.}
  for ((i = 0; i < $1 * 5; i++)); do grep -qE -- "$re" "$2" 2>/dev/null && return 0; sleep 0.2; done
  return 1
}
waitline() {  # SECS RE CMD…: CMD every 0.5 s until one of its lines matches RE; prints the last output; rc 1 on timeout
  local i n=$1 re=$2 out=''; shift 2
  for ((i = 0; i < n * 2; i++)); do
    out=$("$@" 2>/dev/null); grep -qE -- "$re" <<<"$out" && { echo "$out"; return 0; }; sleep 0.5
  done
  echo "$out"; return 1
}
ctrbytes() {  # NAME: the bytes of one of the gateway's nft counters (the list normalised to a counter a line)
  doorin "$GW" 'nft list counters table inet tollgate' | tr -d '\n\t' | sed 's/  */ /g; s/counter /\ncounter /g' |
    grep -E "counter $1 " | sed 's/ }* *$//' | grep -oE 'bytes [0-9]+' | cut -d' ' -f2
}
clsbytes() {  # CLASS: the bytes its tc class sent (the Sent line's second field, while that class is shown)
  doorin "$GW" 'tc -s class show dev br-lan' | awk -v c="$1" '/^class htb /{on=($3==c)}
    on && /^ Sent [0-9]+ bytes /{print $2; exit}'
}
gcfg() { door "$GW" 'md5sum /tmp/tg-v2/tollgate.yaml' | cut -d' ' -f1; }   # the gateway's config, its md5 read back
braddr() { door "$1" 'ip -4 -br addr show br-lan' | awk '{print $1, $2, $3}'; }
doorbr() {  # NAME ADDR: the node's br-lan, seen through the door (which does not enter the UTS namespace: no hostname)
  check "$1 answers through the door, in its network" "$(braddr "$2")" "br-lan UP $2/24"
}
doorbr "the portal" "$GW"
doorbr "the radio payer" "$RADIO"

step "init, lock, unlock"
out=$(N8 init selftest); r=$?; echo "$out"
rc "init: exit 0" "$r" 0
hasq "init names the session" "$out" "^session: $S8RUN\$"
hasq "session.txt carries the rail's fingerprint" "$(cat "$S8RUN/session.txt" 2>/dev/null)" \
  '^rail [0-9a-f]{12} [0-9a-f]{12} [0-9a-f]{12}'
out=$(S8 lock); r=$?; echo "$out"
rc "lock without the bench lease (a rehearsal): exit 0" "$r" 0
hasq "lock says it is a rehearsal" "$out" '^lock: HW8_NOLOCK=1 \(rehearsal\): no bench lease, no place$'
check "a rehearsal starts no lock unit" "$(systemctl is-active "$PFX-benchlock.service")" inactive
out=$(S8 unlock); r=$?; echo "$out"
rc "unlock after a rehearsal: exit 0" "$r" 0
hasq "unlock has nothing to release" "$out" '^unlock: rehearsal: nothing to release$'
out=$(N8 lock); r=$?; echo "$out"
rc "lock: exit 0" "$r" 0
hasq "the bench lease is held" "$out" '^bench lease: held \('
hasq "the place is held" "$out" '^place ap-lan2: held$'
check "the bench lease has its unit" "$(systemctl is-active "$PFX-benchlock.service")" active
check "the session is marked locked" "$(ls "$S8RUN/locked" 2>/dev/null)" "$S8RUN/locked"

step "preflight"
out=$(N8 preflight); r=$?; echo "$out"
rc "preflight: exit 0" "$r" 0
hasq "the portal passes t1's preflight" "$out" '^portal: PASS \(t1 preflight\)$'
hasq "the radio payer's probe ran" "$out" '^radio: PASS \(probe ran, fingerprint [0-9a-f]{12}\)$'
PL=$S8RUN/preflight/t1-preflight.log
check "no FAIL in t1's own lines" "$(grep -cE '^FAIL ' <(t1s "$PL"))" 0
hasq "t1's summary" "$(t1s "$PL" 2>/dev/null | tail -n 1)" '^== preflight: [0-9]+ passed, 0 failed; evidence '
if [ "$r" != 0 ] || grep -qE '^FAIL ' <(t1s "$PL"); then
  echo "-- t1's preflight, its FAIL lines:"; t1s "$PL" | grep -E '^FAIL' | tail -n 25; exit 1
fi

step "stage: the portal's lease, the gateway, the keepers, the stations"
N8 stage > "$T/stage.out" 2>&1; r=$?; cat "$T/stage.out"
rc "stage: exit 0" "$r" 0
check "no FAIL in t1's stage" "$(grep -cE '^FAIL ' <(t1s "$S8RUN/stage.log" 2>/dev/null))" 0
if [ "$r" != 0 ] || grep -qE '^FAIL ' <(t1s "$S8RUN/stage.log" 2>/dev/null); then   # the rest needs a stage
  echo "-- t1's stage, its tail:"; t1s "$S8RUN/stage.log" 2>/dev/null | tail -n 40; exit 1
fi
out=$(cat "$T/stage.out")
hasq "the portal is leased and its gateway answers" "$out" \
  '^portal: phase ARMED; gateway: answers its control socket; session: '
hasq "the watchdog is armed" "$out" "^watchdog: $PFX-heartbeat\.timer \(every 60 s; "
hasq "V0 is the gateway's variant" "$out" '^variant: V0 [0-9a-f]{12}$'
hasq "the stations are up" "$out" '^stations: '
hasq "the peers are listed" "$out" '^peers: '
PEERS='^(b[123]|r) [0-9a-f]+ [^ ]+ (wire|radio)$'   # a line of the gateway's peer list: name, key, address, kind
check "four peers in the file" "$(grep -cE "$PEERS" "$T/tg-v2-hw/peers" 2>/dev/null)" 4
check "the heartbeat timer is active" "$(systemctl is-active "$PFX-heartbeat.timer")" active
check "the portal's keeper is up" "$(systemctl is-active "$KP")" active
if [ -s "$T/tg-v2-hw/evidence/keeper-8hportal.log" ]; then
  pos "the keeper's log has its first contact" "$(wc -l < "$T/tg-v2-hw/evidence/keeper-8hportal.log")"
else bad "the keeper's log has its first contact (no keeper log)"; fi

step "the fixture of four payers, and variant V3 (a restart loads the fixture)"
out=$("${SNAP[@]}" make "$T/tg-v2-hw/peers" "$T/n/gw" b1=4000000 b2=5000000 b3=1000000 r=2500000); r=$?; echo "$out"
rc "fakesnap make: exit 0" "$r" 0
hasq "four payers, b1 shaped at demand * 5/4" "$out" '^fakesnap: 4 payer\(s\) in .*: b1=5000000 '
out=$(N8 swap v3); r=$?; echo "$out"
rc "swap 3: exit 0" "$r" 0
hasq "V3 is the gateway's variant" "$out" '^variant: V3 [0-9a-f]{12}$'
V3=$(sed -n 's/^variant: //p' <<<"$out" | awk '{print $2}')
check "V3 is the sha256 of the variant's file" "$V3" "$(sha256sum "$T/tg-v2-hw/bin-arm-v3/tollgated" | cut -c1-12)"
check "the gateway runs that file" "$(door "$GW" 'sha256sum /tmp/tg-v2/tollgated' | cut -c1-12)" "$V3"
TAG1=$(awk '$1 == "b1" {print $2}' "$T/tg-v2-hw/peers" | cut -c3-14)
check "the fixture is loaded: four downlink counters" \
  "$(doorin "$GW" 'nft list counters table inet tollgate' | grep -cE 'counter d[0-9a-f]{12} ')" 4
check "… and four classes" "$(doorin "$GW" 'tc class show dev br-lan' | grep -cE '^class htb 1:[2-5] ')" 4

step "an experiment before the radio payer is leased"
out=$(n8to go stpass); r=$?; echo "$out" | tail -n 12
rc "stpass without the radio payer: exit 3 (SETUP)" "$r" 3
hasq "its verdict is SETUP" "$out" '^== [0-9]{2}-stpass: SETUP \(exit 3\)$'
exp=$(latest stpass)
hasq "it says what was missing" "$(cat "$exp/setup-failed.txt" 2>/dev/null)" 'r\(not leased\)'

step "the radio payer: lease, push, wallet, memory, a pull, its stack"
out=$(N8 radio lease); r=$?; echo "$out"
rc "radio lease: exit 0" "$r" 0
hasq "the lease script is on the node" "$out" '^pushed lease\.sh md5 [0-9a-f]{32}'
hasq "the lease is armed" "$out" '^armed: lease 1200s on contact, cap 34200s from now, 2 deadmen alive$'
hasq "the keeper is started" "$out" '^keeper tg-v2-lease-keeper-8hradio started'
check "the keeper's unit is active" "$(systemctl is-active "$KR")" active
out=$(N8 radio push); r=$?; echo "$out"
rc "radio push: exit 0" "$r" 0
hasq "the binaries are on the node, read back" "$out" '^binaries on the node \(sha256 read back\): ([0-9a-f]{12} ?)+$'
mkdir -p "$T/n/radio/tmp/tg-v2/state"   # after the lease and the push: the lease wants the payload dir absent till then
runok "the wallet fixture is planted" "${SNAP[@]}" wallet "$T/n/radio/tmp/tg-v2/state/wallet.sqlite" 3000000
out=$(N8 radio wallet "$T/radio-wallet"); r=$?; echo "$out"
rc "radio wallet: exit 0" "$r" 0
hasq "the wallet holds what was planted" "$out" '^held 3000000 total 3000000$'
hasq "… at the gateway's mint" "$out" '^http://198\.51\.100\.61:3338 UNSPENT 3000000$'
out=$(N8 radio status); r=$?; echo "$out" | head -n 8
rc "radio status: exit 0" "$r" 0
hasq "the lease is ARMED" "$out" '^phase: ARMED$'
out=$(N8 radio mem); r=$?; echo "$out"
rc "radio mem: exit 0" "$r" 0
hasq "its memory is read" "$out" 'MemAvailable[^0-9]*[0-9]+'
out=$(N8 radio pull 2); r=$?; echo "$out"
rc "radio pull: exit 0" "$r" 0
hasq "the pull moved bytes" "$out" '^http=200 bytes=[1-9][0-9]* '
out=$(N8 radio start 2500000); r=$?; echo "$out"
rc "radio start: exit 0" "$r" 0
hasq "its class takes the demand" "$out" '^radio: demand 2500000 B/s, shaped_rate 3125000 \(wait rc 0\)$'
out=$(N8 radio stop); r=$?; echo "$out"
rc "radio stop: exit 0" "$r" 0

step "stpass: a pass, on variant V3"
out=$(n8to go stpass "HW8_WANT_VARIANT=$(cat "$S8RUN/variant")"); r=$?; echo "$out" | tail -n 16
rc "go stpass: exit 0" "$r" 0
hasq "its verdict is PASS" "$out" '^== [0-9]{2}-stpass: PASS \(exit 0\)$'
exp=$(latest stpass)
hasq "four payers paid" "$(cat "$exp/log.txt" "$exp/DIGEST.txt" 2>/dev/null)" 'money summary: payers=4'
hasq "the radio payer is in the numbers" "$(cat "$exp/log.txt" 2>/dev/null)" '^ *r rx=[0-9]+ '
check "two number lines" "$(grep -c '^num ' "$exp/numbers.txt" 2>/dev/null)" 2
hasq "its exit line" "$(cat "$exp/exit.txt" 2>/dev/null)" '^PASS exit=0 started=[0-9]+ ended=[0-9]+ seconds=[0-9]+$'
hasq "its verdict file" "$(cat "$exp/verdict.txt" 2>/dev/null)" '^VERDICT PASS$'  # the lib's format: VERDICT <verdict>
pos "b1's packets crossed the gateway's counter" "$(ctrbytes "d$TAG1")"
pos "… and its class" "$(clsbytes 1:2)"

step "a fail, an unsure"
out=$(n8to go stfail); r=$?; echo "$out" | tail -n 6
rc "go stfail: exit 1" "$r" 1
hasq "its verdict is FAIL" "$out" '^== [0-9]{2}-stfail: FAIL \(exit 1\)$'
out=$(n8to go stunsure); r=$?; echo "$out" | tail -n 6
rc "go stunsure: exit 4" "$r" 4
hasq "its verdict is UNSURE" "$out" '^== [0-9]{2}-stunsure: UNSURE \(exit 4\)$'

step "TERM to a running experiment"
out=$(N8 run sthang); r=$?; echo "$out"
rc "run sthang: exit 0" "$r" 0
hasq "started under a unit of its own, with its deadman" "$out" \
  "^started [0-9]{2}-sthang \\(unit $PFX-exp-sthang, budget [0-9]+ min, deadman $PFX-dm-sthang at "
exp=$(latest sthang)
waitok "sthang is running" 60 "$exp/log.txt" '^note '
systemctl kill -s TERM --kill-who=all "$PFX-exp-sthang.service"
out=$(n8to wait sthang); r=$?; echo "$out" | tail -n 8
rc "wait sthang: exit 2 (ABORTED)" "$r" 2
hasq "its verdict is ABORTED" "$out" '^== [0-9]{2}-sthang: ABORTED \(exit 2\)$'
hasq "… by TERM" "$(cat "$exp/exit.txt" 2>/dev/null)" '^ABORTED exit=2 .*signal=TERM$'
check "its deadman is disarmed" "$(systemctl is-active "$PFX-dm-sthang.timer")" inactive

step "the stop file"
out=$(N8 run ststop); r=$?; echo "$out"
rc "run ststop: exit 0" "$r" 0
exp=$(latest ststop)
waitok "ststop is running" 60 "$exp/log.txt" '^note '
out=$(N8 abort); r=$?; echo "$out"
rc "abort: exit 0" "$r" 0
hasq "abort says what stays" "$out" '^aborted: the experiments are stopped, the leases and the keepers stay\. '
check "the stop file is there" "$(ls "$S8RUN/stop" 2>/dev/null)" "$S8RUN/stop"
out=$(n8to wait ststop); r=$?; echo "$out" | tail -n 6
rc "wait ststop: exit 2 (ABORTED)" "$r" 2
hasq "its verdict is ABORTED" "$out" '^== [0-9]{2}-ststop: ABORTED \(exit 2\)$'
check "the keepers stayed" "$(systemctl is-active "$KP" "$KR" | sort | xargs)" "active active"
out=$(N8 run stpass 2>&1); r=$?
rc "run is refused while the session is stopped" "$r" 1
hasq "… and says why" "$out" 'the session is stopped'
rm -f "$S8RUN/stop"

step "a signal ignored: KILL leaves no verdict"
out=$(N8 run stignore); r=$?; echo "$out"
rc "run stignore: exit 0" "$r" 0
exp=$(latest stignore)
waitok "stignore is running" 60 "$exp/log.txt" '^note '
systemctl kill -s TERM --kill-who=all "$PFX-exp-stignore.service"; sleep 4
check "TERM did not end it" "$(systemctl is-active "$PFX-exp-stignore.service")" active
systemctl kill -s KILL --kill-who=all "$PFX-exp-stignore.service"
out=$(n8to wait stignore); r=$?; echo "$out" | tail -n 6
rc "wait stignore: exit 0 (no verdict)" "$r" 0
hasq "it says NO VERDICT" "$out" '^== [0-9]{2}-stignore: NO VERDICT after [0-9]+ s'
check "no exit line was written" "$(ls "$exp/exit.txt" 2>/dev/null)" ""
if systemctl is-active --quiet "$PFX-dm-stignore.timer"; then
  bad "the deadman of a vanished experiment stays armed"; systemctl stop "$PFX-dm-stignore.timer"
else ok "its deadman is disarmed"; fi

step "the deadman of an experiment that did not end (its timer moved up to 5 s)"
out=$(N8 run sthang2); r=$?; echo "$out"
rc "run sthang2: exit 0" "$r" 0
exp=$(latest sthang2); name=$(basename "$exp")
waitok "sthang2 is past its second buyer" 120 "$exp/log.txt" '^buy\[b2\]'
systemctl stop "$PFX-dm-sthang2.timer" "$PFX-dm-sthang2.service" 2>/dev/null
systemctl reset-failed "$PFX-dm-sthang2.service" 2>/dev/null
if systemd-run --quiet --on-active=5s --unit="$PFX-dm-sthang2" --collect /usr/bin/env TG_HW_HOME="$T" \
  HW8_UNITPFX="$PFX" HW8_RUN="$S8RUN" "$T/tg-v2-hw-8h.sh" expdeadman "$name" "$exp"; then
  ok "the deadman's timer, armed again at 5 s"; else bad "the deadman's timer, armed again"; fi
waitok "the deadman wrote its note" 60 "$exp/DEADMAN.txt"
hasq "the deadman's note" "$(cat "$exp/DEADMAN.txt" 2>/dev/null)" \
  "deadman: $name has no verdict at budget \\+ 15 min: experiment stopped, stations cleaned, leases kept"
# the deadman stops the experiment first (systemctl stop waits for it), then cleans the stations: its unit
# is gone when all of that is done
if waitline 120 '^(inactive|failed)$' systemctl is-active "$PFX-dm-sthang2.service" >/dev/null; then
  ok "the deadman's work is done"; else bad "the deadman's work is done"; fi
check "the experiment's unit is gone" "$(systemctl is-active "$PFX-exp-sthang2.service")" inactive
check "the stations are down" "$(ip netns list | grep -cE '^tg-v2-(b[23]|s|x)')" 0
check "the keepers stayed" "$(systemctl is-active "$KP" "$KR" | sort | xargs)" "active active"
out=$(N8 status); r=$?; echo "$out"
rc "status: exit 0" "$r" 0
hasq "both leases are ARMED" "$out" '^-- portal lease: ARMED  radio lease: ARMED  variant: '
out=$(n8to wait sthang2); r=$?; echo "$out" | tail -n 6
rc "wait sthang2: exit 2 (ABORTED)" "$r" 2
hasq "… by the deadman's TERM" "$(cat "$exp/exit.txt" 2>/dev/null)" '^ABORTED exit=2 .*signal=TERM$'

step "a lease whose controller is gone (the portal does not answer for three polls)"
out=$(n8to go stlost "HW8_W=$T/tg-v2-hw-node-lost.sh" HW8_LEASE_POLL=1); r=$?; echo "$out" | tail -n 8
rc "go stlost: exit 2 (ABORTED)" "$r" 2
hasq "its verdict is ABORTED" "$out" '^== [0-9]{2}-stlost: ABORTED \(exit 2\)$'
exp=$(latest stlost)
hasq "the anomaly is noted" "$(cat "$exp/anomalies.txt" 2>/dev/null)" \
  'ANOMALY lease: the portal did not answer its lease three times in a row'
check "the portal's lease itself is untouched" "$(gwn status | head -n 1)" "phase: ARMED"

step "a variant that does not exist; a config the gateway cannot answer with"
out=$(N8 swap 9 2>&1); r=$?
rc "swap 9: exit 1" "$r" 1
hasq "…: there is no such variant" "$out" 'no such variant directory: '
md5=$(gcfg)
doorin "$GW" 'cat /tmp/tg-v2/tollgate.yaml' > "$T/cfg-ok.yaml"
grep -v '^control_socket:' "$T/cfg-ok.yaml" > "$T/cfg-bad.yaml"   # without it the stand-in's gateway cannot answer
out=$(N8 cfg "$T/cfg-bad.yaml" 2>&1); r=$?; echo "$out"
rc "cfg without the control socket: exit 1" "$r" 1
hasq "it is rolled back" "$out" '^cfg: rolled back to the previous config$'
check "…: the gateway's config is the old one again" "$(gcfg)" "$md5"
check "…: nothing of the change is left on the node" \
  "$(door "$GW" 'ls /tmp/tg-v2/tollgate.yaml.prev /tmp/tg-v2/tollgate.yaml.new 2>/dev/null | wc -l')" 0
printf '\n# the dry run: a change that holds\n' >> "$T/cfg-ok.yaml"
new=$(md5sum < "$T/cfg-ok.yaml" | cut -d' ' -f1)
out=$(N8 cfg "$T/cfg-ok.yaml" 2>&1); r=$?; echo "$out"
rc "cfg with a change that holds: exit 0" "$r" 0
hasq "it is the gateway's config now" "$out" "^cfg: [^ ]+ \\(md5 $new\\) is the gateway's config; gateway restarted$"
check "…: read back from the node" "$(gcfg)" "$new"
kept="$T/n/gw/tmp/tg-v2/tollgate.yaml.prev"   # what the runner keeps beside the config, on the node
check "the config before the change is the kept one" "$(md5sum < "$kept" | cut -d' ' -f1)" "$md5"

step "the lease by hand: its keeper stopped, reverted by hand, purged"
out=$(nd keeper stop 8hradio); r=$?; echo "$out"
rc "keeper stop 8hradio: exit 0" "$r" 0
hasq "… says so" "$out" '^keeper tg-v2-lease-keeper-8hradio stopped'
check "the keeper's unit is gone" "$(systemctl is-active "$KR")" inactive
out=$(nd revert); r=$?; echo "$out"
rc "revert by hand: exit 0" "$r" 0
check "the lease is REVERTED" "$(ndphase)" "phase: REVERTED"
out=$(nd fetch "$T/drill1"); r=$?; echo "$out"
rc "fetch: exit 0" "$r" 0
v=$(find "$T/drill1" -name verify.txt | head -n 1)
hasq "the node has nothing of the experiment" "$(cat "$v" 2>/dev/null)" '^VERDICT OK: nothing of the experiment left'
check "…: nothing of ours on its list" "$(grep -c '^OURS' "$v" 2>/dev/null)" 0
check "the planted wallet went with the payload" "$(ls -d "$T/n/radio/tmp/tg-v2" 2>/dev/null)" ""
out=$(nd purge); r=$?; echo "$out"
rc "purge: exit 0" "$r" 0
hasq "the lease is gone" "$(ndphase)" "$NOLEASE"

step "a lease that runs down: 12 s without a contact"
out=$(nd arm-drill 12 60 "$GW"); r=$?; echo "$out"
rc "arm-drill: exit 0" "$r" 0
hasq "armed: its lease, its cap, its two deadmen" "$out" \
  '^armed: lease 12s on contact, cap 60s from now, 2 deadmen alive$'
check "… ARMED" "$(ndphase)" "phase: ARMED"
t0=$(date +%s)
runok "a contact" nd run true
out=$(waitline 60 '^phase: REVERTED$' ndphase); r=$?
if [ "$r" = 0 ]; then ok "the node put itself back ($(( $(date +%s) - t0 )) s after the contact)"; else
  bad "the node did not put itself back"; echo "      got: $(head -n 3 <<<"$out" | tr '\n' '|')"; fi
lt "…: the lease ran down first (at most 30 s)" "$(( $(date +%s) - t0 ))" 30
out=$(nd fetch "$T/drill2"); r=$?; echo "$out"
rc "fetch: exit 0" "$r" 0
v=$(find "$T/drill2" -name verify.txt | head -n 1)
hasq "the node has nothing of the experiment" "$(cat "$v" 2>/dev/null)" '^VERDICT OK: nothing of the experiment left'
out=$(nd purge); r=$?; echo "$out"
rc "purge: exit 0" "$r" 0
hasq "the lease is gone" "$(ndphase)" "$NOLEASE"

step "a node that does not put itself back: the deadman reboots it (the stand-in only says so)"
out=$(nd arm-drill 15 600 "$GW"); r=$?; echo "$out"
rc "arm-drill: exit 0" "$r" 0
hasq "armed: 15 s, a cap far out" "$out" '^armed: lease 15s on contact, cap 600s from now, 2 deadmen alive$'
runok "a link of ours is left on the node" nd run 'ip link add tg-v2-left type dummy'
out=$(waitline 60 '^phase: REVERT_FAIL_REBOOT$' ndphase); r=$?
if [ "$r" = 0 ]; then ok "the revert failed: the deadman is rebooting"; else
  bad "no REVERT_FAIL_REBOOT"; echo "      got: $(head -n 3 <<<"$out" | tr '\n' '|')"; fi
out=$(waitline 200 '^phase: REVERT_FAIL$' ndphase); r=$?
if [ "$r" = 0 ]; then ok "… and it holds its verdict after the reboot that did not happen"; else
  bad "no REVERT_FAIL"; echo "      got: $(head -n 3 <<<"$out" | tr '\n' '|')"; fi
out=$(nd fetch "$T/drill3"); r=$?; echo "$out"
rc "fetch: exit 0" "$r" 0
v=$(find "$T/drill3" -name verify.txt | head -n 1)
hasq "the verdict is FAIL" "$(cat "$v" 2>/dev/null)" '^VERDICT FAIL: experiment leftovers after the revert$'
hasq "…: the link" "$(cat "$v" 2>/dev/null)" '^OURS links of ours left: tg-v2-left$'
check "the deadman logged the reboot it ordered" "$(grep -rlE 'RESULT: FAIL: .* -- rebooting' "$T/drill3" | wc -l)" 1
pos "the stand-in's reboot command ran" "$(grep -rl 'WOULD-REBOOT' "$T/drill3" | wc -l)"
echo "      WOULD-REBOOT is in: $(grep -rl 'WOULD-REBOOT' "$T/drill3" | sed "s|$T/||" | tr '\n' ' ')"
out=$(nd purge 2>&1); r=$?; echo "$out"
rc "purge over a failed revert: exit 1" "$r" 1
hasq "…: it wants a look by hand first" "$out" 'last revert failed: inspect with status, fix by hand, then purge force'
runok "the link, removed by hand" door "$RADIO" 'ip link del tg-v2-left'
out=$(nd purge force 2>&1); r=$?; echo "$out"
rc "purge force: exit 0" "$r" 0
hasq "…: nothing of the lease is left" "$out" '^purged: nothing of the lease left on the node$'
hasq "the lease is gone" "$(ndphase)" "$NOLEASE"

step "the radio payer, leased again for the rest of the run"
out=$(N8 radio lease); r=$?; echo "$out"
rc "radio lease again: exit 0" "$r" 0
check "… ARMED" "$(ndphase)" "phase: ARMED"
check "its keeper is up again" "$(systemctl is-active "$KR")" active
out=$(N8 radio push); r=$?; echo "$out"
rc "radio push again: exit 0" "$r" 0

step "the watchdog: a controller that died"
rm -f "$S8RUN/gap-until"; touch -d '1300 seconds ago' "$S8RUN/heartbeat"   # stale past the 1200 s …
out=$(N8 heartbeat); r=$?; echo "$out"
rc "heartbeat: exit 0" "$r" 0
check "… the portal's keeper is stopped" "$(systemctl is-active "$KP")" inactive
check "… the radio's keeper is stopped" "$(systemctl is-active "$KR")" inactive
hasq "… and it left its note" "$(cat "$S8RUN/watchdog-fired" 2>/dev/null)" 'heartbeat [0-9]+ s old: keepers stopped'
out=$(N8 run stpass 2>&1); r=$?
rc "run is refused after the watchdog" "$r" 1
hasq "… and says why" "$out" 'the watchdog stopped the keepers'
out=$(N8 status); r=$?; echo "$out"
rc "status: exit 0" "$r" 0
hasq "status reports the watchdog" "$out" '^-- WATCHDOG FIRED: '

step "close after the watchdog"
n8to close > "$T/close1.out" 2>&1; r=$?; tail -n 30 "$T/close1.out"
rc "close: exit 0" "$r" 0
out=$(cat "$T/close1.out")
hasq "the radio payer is put back" "$out" '^radio: VERDICT OK'
hasq "the portal is put back" "$out" '^portal: teardown done$'
hasq "… and has no lease" "$out" '^portal: phase none$'
hasq "the place and the lease are released" "$out" '^place ap-lan2: released; bench lease: released$'
hasq "the session is copied" "$out" "^evidence: $T/evidence-copy \\([0-9.]+[KMG]?, [0-9]+ files\\)$"
hasq "closed" "$out" "^closed: $S8RUN\$"
check "no FAIL in t1's teardown" "$(grep -cE '^(FAIL|   FAIL) ' <(t1s "$S8RUN/close.log"))" 0
hasq "t1's teardown summary" "$(t1s "$S8RUN/close.log" | grep -E '^== teardown: ')" \
  '^== teardown: done on the stand-ins; 0 leftover\(s\) \(the place stays held\)$'
check "the heartbeat timer is gone" "$(systemctl is-active "$PFX-heartbeat.timer")" inactive
check "the lock unit is gone" "$(systemctl is-active "$PFX-benchlock.service")" inactive
hasq "the radio has no lease" "$(ndphase)" "$NOLEASE"
hasq "the portal has no lease" "$(gwn status 2>/dev/null | head -n 1)" "$NOLEASE"

step "the session goes on: lock, stage again, with a lease shorter than the keeper's interval"
out=$(N8 lock); r=$?; echo "$out"
rc "lock again: exit 0" "$r" 0
hasq "the bench lease is held again" "$out" '^bench lease: held \('
out=$("${R8[@]}" HW8_LEASE_SECS=90 HW8_MAX_SECS=900 HW8_KEEP=120 bash "$T/tg-v2-hw-8h.sh" stage 2>&1); r=$?
echo "$out" | tail -n 6
rc "stage again: exit 0" "$r" 0
check "the watchdog's note is gone" "$(ls "$S8RUN/watchdog-fired" 2>/dev/null)" ""
check "the portal is leased again" "$(gwn status | head -n 1)" "phase: ARMED"
check "the portal's keeper is up again" "$(systemctl is-active "$KP")" active
lt "the heartbeat is fresh again" "$(( $(date +%s) - $(stat -c %Y "$S8RUN/heartbeat") ))" 60
i=0   # the keeper's first contact is at its start, its next 120 s later: the lease (90 s) ends in between
while systemctl is-active --quiet "$KP" && [ "$i" -lt 150 ]; do sleep 2; i=$((i + 1)); done
check "the keeper stops once the portal has put itself back ($((i * 2)) s)" "$(systemctl is-active "$KP")" inactive
hasq "… saying so" "$(sincelast "$T/tg-v2-hw/evidence/keeper-8hportal.log" 'keeper\[8hportal\] start:')" \
  'keeper\[8hportal\] node reports REVERTED:'
check "the payload is gone from the portal" "$(ls -d "$T/n/gw/tmp/tg-v2" 2>/dev/null)" ""
out=$(N8 status); r=$?; echo "$out"
rc "status: exit 0" "$r" 0
hasq "the portal's lease is REVERTED, the radio's is gone" "$out" '^-- portal lease: REVERTED  radio lease: none'

step "close again, with the portal's lease reverted already"
n8to close > "$T/close2.out" 2>&1; r=$?; tail -n 24 "$T/close2.out"
rc "close: exit 0" "$r" 0
out=$(cat "$T/close2.out")
hasq "the radio payer has nothing to revert" "$out" '^radio: no lease \(phase none\): nothing to revert$'
hasq "the portal is put back" "$out" '^portal: teardown done$'
hasq "… and has no lease" "$out" '^portal: phase none$'
hasq "the place and the lease are released" "$out" '^place ap-lan2: released; bench lease: released$'
check "no FAIL in t1's teardown" "$(grep -cE '^(FAIL|   FAIL) ' <(t1s "$S8RUN/close.log"))" 0
hasq "t1's teardown summary" "$(t1s "$S8RUN/close.log" | grep -E '^== teardown: ')" \
  '^== teardown: done on the stand-ins; 0 leftover\(s\) \(the place stays held\)$'
check "no keeper is left" "$(systemctl is-active "$KP" "$KR" | sort | xargs)" "inactive inactive"

step "the evidence, and the host after the run"
out=$(N8 evidence); r=$?; echo "$out"
rc "evidence: exit 0" "$r" 0
hasq "the session is copied again" "$out" "^evidence: $T/evidence-copy \\([0-9.]+[KMG]?, [0-9]+ files\\)$"
pos "the copy holds the experiments' exit lines" "$(find "$T/evidence-copy" -name exit.txt | wc -l)"
check "… their verdicts' notes" "$(find "$T/evidence-copy" -name DEADMAN.txt | wc -l)" 1
cleanup_8h >/dev/null 2>&1
check "no unit of the lane is left" "$(lane_units | wc -l)" 0
check "no namespace of the lane is left" "$(lane_netns | wc -l)" 0
check "no link of the lane is left" "$(lane_links | wc -l)" 0
check "no process of the lane is left" "$(leftovers)" "$PROCS0"
check "the real install's evidence is untouched" "$(evlist)" "$EV0"
bash "$T/tg-v2-hw-bench-lease-scoped" require >/dev/null 2>&1; rc "the bench lease is free again" $? 1
