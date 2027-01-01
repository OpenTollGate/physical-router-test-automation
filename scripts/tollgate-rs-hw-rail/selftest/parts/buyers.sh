# shellcheck shell=bash
# Part of selftest.sh: tg-v2-hw-buyers.sh — the three buyer stacks, the stranger and the clone, against
# the fake daemons (selftest/faked.c) on a dummy link. b1's files are what the real stage renders (its
# buyer half), so b2/b3 are derived from the genuine text.
# shellcheck source-path=scriptdir disable=SC1091
# shellcheck source=common.sh
. "$(dirname "${BASH_SOURCE[0]}")/common.sh"
# shellcheck disable=SC2034
ST_PART=buyers
export DEADMAN_SECS=900
mkdir -p "$T/tg-v2-hw/bin-x86"
render buyers clctl stage
cp "$RAIL/tg-v2-hw-8h-lib.py" "$T/tg-v2-hw-8h-lib.py"
gcc -O1 -Wall -o "$T/faked" "$RAIL/selftest/faked.c" || exit 1
for b in tollgated mintd merchantd; do cp "$T/faked" "$T/tg-v2-hw/bin-x86/$b"; done
sed -n '/^echo "== buyer/,$p' "$T/tg-v2-hw-stage.sh" > "$T/stage-buyer.sh"
eval "$(grep -E '^(GW|CLKEY|GWPUB)=' "$T/tg-v2-hw-stage.sh")"   # the fixture keys the rendered stage carries …
export GW CLKEY GWPUB   # … in its environment: the heredocs fill them in
ROOT="$T/tg-v2-hw" X86="$T/tg-v2-hw/bin-x86" bash "$T/stage-buyer.sh" | sed 's/^/stage: /'
ip link add st-dmy type dummy && ip link set st-dmy up
ip neigh replace 198.51.100.61 lladdr 02:00:00:00:00:61 dev st-dmy   # what the host knows of the gateway
later "systemctl stop tg-v2-buyers-deadman.timer; systemctl stop tg-v2-b2.scope tg-v2-b3.scope"
later "bash $T/tg-v2-hw-buyers.sh down all"
later "ip link del st-dmy"
B="bash $T/tg-v2-hw-buyers.sh"
LIB="python3 $T/tg-v2-hw-8h-lib.py"

step "list";       out=$($B list); echo "$out"; check "five stations listed" "$(grep -cE '^(b1|b2|b3|s|x) ' <<<"$out")" 5
CLIENT=198.51.100.251 $B list >/dev/null 2>&1; rc "no room for the stations" $? 2
$B status q >/dev/null 2>&1; rc "not a station" $? 2
$B stranger >/dev/null 2>&1; rc "the stranger's wire is not up" $? 2
step "up all";     out=$($B up all); echo "$out"
check "b2, b3 and s come up" "$(grep -cE '^(b2|b3|s): up ' <<<"$out")" 3
check "the deadman is armed" "$(systemctl is-active tg-v2-buyers-deadman.timer)" active
has "up again leaves a station alone" "$($B up b2)" '^b2: namespace tg-v2-b2 is up already'
check "the gateway's key is intact in b2's files" "$(grep -c "^  \"$GWPUB\":$" "$T/tg-v2-hw/buyer-b2/tollgate.yaml")" 1
check "b2 pays from a key of its own" "$(grep -c "^  secret_key: \"$($LIB keygen buyer-b2)\"$" "$T/tg-v2-hw/buyer-b2/tollgate.yaml")" 1
step "up x";       out=$($B up x); echo "$out"; has "the clone comes up" "$out" '^x: up \(tg-v2-x, tg-x0'
check "the clone never answers ARP" "$(ip netns exec tg-v2-x sysctl -n net.ipv4.conf.tg-x0.arp_ignore)" 8
check "the clone never asks for the gateway" "$(ip netns exec tg-v2-x ip neigh show dev tg-x0 | awk '{print $3, $4}')" "02:00:00:00:00:61 PERMANENT"   # no dev column: lladdr MAC STATE"
check "the clone keeps IPv6" "$(ip netns exec tg-v2-x sysctl -n net.ipv6.conf.all.disable_ipv6)" 0
step "status";     out=$($B status all); echo "$out"
check "four stations up, b1 not" "$(grep -c ' up ' <<<"$out") $(grep -c 'DOWN' <<<"$out")" "4 1"
step "start";      has "b2 starts" "$($B start b2 5000000)" 'started pids: [0-9]'
has "b2's daemons are in its own directory" "$($B status b2)" 'stack=[0-9]+ [0-9]+ [0-9]+ [0-9]+ '
has "b3 starts" "$($B start b3)" 'started pids: [0-9]'
check "each stack has its own unit" "$(systemctl is-active tg-v2-b2.scope) $(systemctl is-active tg-v2-b3.scope)" "active active"
n=0; for ns in tg-v2-b2 tg-v2-b3; do n=$((n + $(ip netns exec "$ns" ss -Hltn | grep -cE ':134[56]7 '))); done   # seen from inside
check "each mint answers on its own port" "$n" 2
step "peer, wait, rate, holdings"
check "peer" "$($B peer b2 access)" active   # the product's word: none, active or free
has "wait" "$($B wait b2 access active 10)" '^ok: access=active'
has "rate" "$($B rate b2)" "'access': 'active'"
check "holdings" "$($B holdings b2)" "http://198.51.100.61:3338 byte 123456 proof"
check "holdings by mint" "$($B holdings b3 http://198.51.100.61:3338)" "http://198.51.100.61:3338 byte 123456 proof"
step "pubkey";     for id in b2 b3; do
  check "pubkey $id" "$($B pubkey "$id" | awk '{print $1, $3}')" "$($LIB pubkey "$($LIB keygen "buyer-$id")") $id"; done
check "pubkey b1 is the stage's fixture" "$($B pubkey b1 | awk '{print $1}')" "$($LIB pubkey "$CLKEY")"
step "cfg"
B_WINDOW_MS=10000 B_LEAD_MS=1200 $B cfg b2 | sed 's/ (previous.*//'
has "E14's window" "$(sed -n '/^buying:/,/^peers:/p' "$T/tg-v2-hw/buyer-b2/tollgate.yaml")" 'window_ms: 10000'
B_RESERVE=false B_BUDGET=75000000 $B cfg b3 | sed 's/ (previous.*//'
has "pay per use" "$(sed -n '/^buying:/,/^peers:/p' "$T/tg-v2-hw/buyer-b3/tollgate.yaml")" 'reserve: false'
n=0; for f in "$T/tg-v2-hw/buyer-b2/"tollgate.yaml.prev-*; do [ -e "$f" ] && n=$((n + 1)); done
check "the previous file is kept" "$n" 1
B_WINDOW_MS=1000 B_LEAD_MS=1000 $B cfg b2 >/dev/null; rc "lead not shorter than window" $? 2
B_RESERVE=false $B cfg b3 >/dev/null 2>&1; rc "pay per use needs a budget" $? 2
B_WINDOW_MS=abc $B cfg b2 >/dev/null 2>&1; rc "not a number" $? 2
python3 -c 'import sys, yaml; yaml.safe_load(open(sys.argv[1]))' "$T/tg-v2-hw/buyer-b2/tollgate.yaml" && ok "cfg leaves valid yaml"
step "policer";    $B policer b2 6mbit
has "installed" "$(ip netns exec tg-v2-b2 tc filter show dev tg-b20 ingress)" 'police 0x1 rate 6Mbit burst 100Kb mtu 2Kb action drop'
$B policer b2 off; check "off" "$(ip netns exec tg-v2-b2 tc qdisc show dev tg-b20 ingress)" ""
$B policer b2 6mbit >/dev/null; $B policer b2 6mbit >/dev/null; ok "idempotent"
$B policer b2 off
$B policer s 6mbit >/dev/null 2>&1; rc "only a station with a stack" $? 2
$B policer b2 "6 mbit" >/dev/null 2>&1; rc "a tc rate" $? 2
step "rx tx";      has "rx" "$($B rx b2)" '^rx=[0-9]+$'; has "tx" "$($B tx x)" '^tx=[0-9]+$'
step "stranger";   $B stranger 198.51.100.199
has "another address" "$(ip netns exec tg-v2-s ip -br addr show tg-s0)" '198\.51\.100\.199/24'
$B stranger; has "home" "$(ip netns exec tg-v2-s ip -br addr show tg-s0)" '198\.51\.100\.253/24'
$B stranger off; check "no address" "$(ip netns exec tg-v2-s ip -br addr show tg-s0 | awk '{print $3}')" ""
$B stranger 300.0.2.1 >/dev/null 2>&1; rc "an IPv4 address" $? 2
step "addr x";     has "IPv6 on the clone" "$($B addr x add 2001:db8::6/64)" '2001:db8::6/64'
step "route, logs"; has "route: the origin is off the wire's subnet, through the gateway" "$($B route b2)" '^192\.0\.2\.10 via 198\.51\.100\.61 dev tg-b20 src 198\.51\.100\.251'; has "logs" "$($B logs b2)" '^--- merchantd'
step "freeze thaw"; has "freeze" "$($B freeze b2)" '^frozen [0-9]+'; has "thaw" "$($B thaw b2)" '^thawed [0-9]+'
step "wallet";     $B wallet b2 "$T/out" >/dev/null 2>&1; rc "no database yet" $? 2
python3 - "$T/tg-v2-hw/buyer-b2/state/wallet.sqlite" <<'PY'   # what merchantd's wallet looks like: proofs per mint and state
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
con.execute("CREATE TABLE proof (id TEXT, mint_url TEXT, state TEXT, amount INTEGER, unit TEXT)")
a, b = "http://198.51.100.61:3338", "http://198.51.100.99:3338"
con.executemany("INSERT INTO proof VALUES (?, ?, ?, ?, 'byte')",
                [(f"p{n}", m, s, v) for n, (m, s, v) in enumerate([(a, "UNSPENT", 12), (a, "RESERVED", 3), (a, "SPENT", 5), (b, "UNSPENT", 7)])])
con.commit()
PY
check "wallet: what is held, spent aside" "$($B wallet b2 "$T/out" | head -1)" "held 22 total 22"
check "wallet by mint" "$($B wallet b2 "$T/out" http://198.51.100.61:3338 | head -1)" "held 15 total 22"
check "the copy travels as one archive" "$(cd "$T/out" && printf '%s ' *)" "b2-wallet b2-wallet.tgz "
step "reset";      has "the state is kept" "$($B reset b2)" "kept as $T/tg-v2-hw/keep/b2-state-"
check "the stack is stopped" "$($B status b2 | grep -c 'stack=stopped')" 1
n=0; for f in "$T"/tg-v2-hw/keep/b2-state-*; do [ -e "$f" ] && n=$((n + 1)); done
check "kept once" "$n" 1
step "stop, then start at once"
out=$($B stop b2; $B start b2 3000000); echo "$out"; has "starts right after a stop" "$out" 'started pids: [0-9]'
step "restart";    $B restart b2 3000000; has "restarts" "$($B status b2)" 'stack=[0-9]+ [0-9]+ '
step "down all";   out=$($B down all); echo "$out"
check "no namespace left" "$(ip netns list | grep -c '^tg-v2-')" 0
check "the deadman is off" "$(systemctl is-active tg-v2-buyers-deadman.timer 2>/dev/null)" inactive
n=0; for f in /run/tollgate-prta-hw-b[23] /var/lib/tollgate/budgets-prta-hw-b[23].json; do [ -e "$f" ] && n=$((n + 1)); done
check "no trace of b2/b3 outside their directories" "$n" 0
step "the derived stacks"
python3 - "$T/tg-v2-hw" <<'PY'
import sys, yaml
from pathlib import Path
for d, x in (("buyer-b2", "5"), ("buyer-b3", "6")):
    y = yaml.safe_load((Path(sys.argv[1]) / d / "tollgate.yaml").read_text())
    m = yaml.safe_load((Path(sys.argv[1]) / d / "merchant.yaml").read_text())
    print(f"{d}: instance {y['instance']}, node {y['network']['listen']}, control {y['control_socket']}, "
          f"mint {m['mint']['url']} private, merchant {m['listen']}, key {len(y['identity']['secret_key'])} hex, buying {y['buying']}")
PY
n=0; for e in /proc/[0-9]*/exe; do case "$(readlink "$e" 2>/dev/null)" in "$T"/tg-v2-hw/buyer*) n=$((n + 1)) ;; esac; done
check "no stand-in daemon is left" "$n" 0
step "fresh";      out=$($B fresh); echo "$out"
check "b2 and b3 have no stack any more" "$(for d in "$T"/tg-v2-hw/buyer-b2 "$T"/tg-v2-hw/buyer-b3; do [ -e "$d" ] && echo "$d"; done | wc -l)" 0
has "made again from b1's files" "$($B up b2)" '^b2: stack made from b1.s files'
$B down all >/dev/null; check "the deadman is off" "$(systemctl is-active tg-v2-buyers-deadman.timer 2>/dev/null)" inactive
step "the guard";   $B fresh >/dev/null   # so that b2 has to be made again, from a b1 file of a shape the rewrite does not know
cp "$T/tg-v2-hw/buyer/tollgate.yaml" "$T/b1-tollgate.yaml"
sed -i 's/^  secret_key:/    secret_key:/' "$T/tg-v2-hw/buyer/tollgate.yaml"   # a shape the rewrite does not know
out=$($B up b2 2>&1); rc "a stack that did not rewrite is refused" $? 2; echo "$out" | sed -E 's/[0-9a-f]{64}/<key>/g'
has "it says why, and that it removed the stack" "$out" "did not rewrite into this stack's \\(key\\); stack removed"
check "nothing half-made is left" "$(for d in "$T/tg-v2-hw/buyer-b2" /run/netns/tg-v2-b2; do [ -e "$d" ] && echo "$d"; done | wc -l)" 0
cp "$T/b1-tollgate.yaml" "$T/tg-v2-hw/buyer/tollgate.yaml"
