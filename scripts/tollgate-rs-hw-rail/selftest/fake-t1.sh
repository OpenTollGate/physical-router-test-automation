#!/usr/bin/env bash
# The stand-in for tg-v2-hw-t1.sh's preflight in the dry run of the 8-hour rail (selftest/parts/8h.sh).
# The genuine preflight asks the two routers for what only the bench has — the portal's packages and
# their modules, the config fingerprints it recorded by hand, the radio payer's applets — so on the
# stand-ins it fails. This one is read-only like the genuine one, checks what the stand-ins can answer
# (the rail's files and their syntax, nothing of the lane on this host before the run, the portal at its
# baseline with no lease, the radio payer's way out and its probe), writes the same kind of evidence
# and ends with the same line, so that the runner's `portal: PASS (t1 preflight)` means the same.
# Every other command (stage, status, teardown) goes to the genuine script beside it, unaltered.
# Installed as $T/t1.sh (HW8_T1 of tg-v2-hw-8h.sh).
# Env: TG_HW_HOME (the work directory), GW, RADIO (the rendered addresses unless set), EVIDENCE (the
#      runner passes the session's preflight directory).
set -u
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
[ "${1:-}" = preflight ] || exec bash "$here/tg-v2-hw-t1.sh" "$@"
R=${TG_HW_HOME:-/tmp/opencode}
GW=${GW:-$(grep -m1 '^GW=' "$here/tg-v2-hw-t1.sh" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+')}           # the rendered address …
RADIO=${RADIO:-$(grep -m1 '^RADIO=' "$here/tg-v2-hw-8h-lib.sh" | grep -oE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+')}   # … on the line that defines it
if [ -z "$GW" ] || [ -z "$RADIO" ]; then
  echo "preflight stand-in: cannot read the rendered addresses (GW, RADIO)" >&2; exit 1
fi
W=$R/tg-v2-hw-node.sh
TD=${TD:-$here/tg-v2-hw-teardown.sh}
EV=${EVIDENCE:-$R/tg-v2-hw/evidence/t1/run-$(date +%m%d-%H%M)-preflight}; mkdir -p "$EV"
SSHO=(-o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR -o UserKnownHostsFile=/dev/null -o StrictHostKeyChecking=no)
psyn() { timeout "${T:-30}" ssh "${SSHO[@]}" "root@$1" "$2" </dev/null 2>&1; }   # read-only: no lease, no touch
pfile() { timeout "${T:-90}" ssh "${SSHO[@]}" "root@$1" 'sh -s' < "$2" 2>&1; }   # a read-only probe script
ok=0; bad=0
say() { echo "$(date +%T) $*"; }
ck() {  # NAME WANT GOT
  if [ "$2" = "$3" ]; then say "PASS $1 [$3]"; ok=$((ok + 1)); else say "FAIL $1: expected [$2] got [$(head -c 300 <<<"$3" | tr '\n' '|')]"; bad=$((bad + 1)); fi; }
has() {  # NAME TEXT REGEX
  if [ -n "$2" ] && grep -q -- "$3" <<<"$2"; then say "PASS $1"; ok=$((ok + 1)); else say "FAIL $1: [$3] not found in: $(head -c 300 <<<"$2" | tr '\n' '|')"; bad=$((bad + 1)); fi; }
none() {  # NAME OUTPUT: nothing listed
  if [ -n "$2" ]; then say "FAIL $1: left: $(head -c 300 <<<"$2" | tr '\n' ' ')"; bad=$((bad + 1)); else say "PASS $1"; ok=$((ok + 1)); fi; }

say "== 1. the rail's files"
for f in "$W" "$R/tg-v2-hw-nclctl.sh" "$R/tg-v2-hw-clctl.sh" "$R/tg-v2-hw-gwctl.sh" "$R/tg-v2-hw-stations.sh" "$TD" \
         "$R/tg-v2-hw-lease-node.sh" "$R/tg-v2-hw-buyers.sh" "$R/tg-v2-hw-stage.sh" "$R/tg-v2-hw-8h.sh" "$R/tg-v2-hw-8h-lib.sh" \
         "$R/tg-v2-hw-8h-lib.py" "$R/tg-v2-hw-bench-lease" "$R/probes/hw-preflight-router.sh" "$R/probes/hw-preflight-meshnode.sh" \
         "$R/tg-v2-hw/sampler.sh" "$R/tg-v2-hw/gwsample.sh" "$R/tg-v2-hw/sink.py"; do
  if [ -s "$f" ]; then say "PASS rail file ${f#"$R"/} ($(md5sum "$f" | cut -c1-12))"; else say "FAIL rail file missing or empty: $f"; bad=$((bad + 1)); fi
done
for d in bin-arm bin-mipsel bin-x86; do
  if s=$(cd "$R/tg-v2-hw/$d" 2>/dev/null && sha256sum tollgated mintd merchantd 2>&1); then s=$(cut -c1-12 <<<"$s" | tr '\n' ' '); say "PASS binaries $d ($s)"
  else say "FAIL binaries $d: $(head -c 200 <<<"$s" | tr '\n' ' ')"; bad=$((bad + 1)); fi
done
for f in "$W" "$R/tg-v2-hw-nclctl.sh" "$R/tg-v2-hw-clctl.sh" "$R/tg-v2-hw-gwctl.sh" "$R/tg-v2-hw-stations.sh" "$R/tg-v2-hw-buyers.sh" \
         "$R/tg-v2-hw-stage.sh" "$R/tg-v2-hw-8h.sh" "$R/tg-v2-hw-8h-lib.sh" "$here/tg-v2-hw-t1.sh"; do
  [ -s "$f" ] || continue
  if bash -n "$f" 2>"$EV/syntax.err"; then say "PASS syntax ${f#"$R"/} (bash -n)"; else say "FAIL syntax ${f#"$R"/}: $(head -c 200 "$EV/syntax.err" | tr '\n' ' ')"; bad=$((bad + 1)); fi
done
for f in "$R/tg-v2-hw-lease-node.sh" "$R/probes/hw-preflight-router.sh" "$R/probes/hw-preflight-meshnode.sh" "$R/tg-v2-hw/sampler.sh" "$R/tg-v2-hw/gwsample.sh"; do
  [ -s "$f" ] || continue
  if sh -n "$f" 2>"$EV/syntax.err"; then say "PASS syntax ${f#"$R"/} (sh -n)"; else say "FAIL syntax ${f#"$R"/}: $(head -c 200 "$EV/syntax.err" | tr '\n' ' ')"; bad=$((bad + 1)); fi
done
if python3 -m py_compile "$R/tg-v2-hw-8h-lib.py" 2>"$EV/syntax.err"; then say "PASS syntax tg-v2-hw-8h-lib.py"
else say "FAIL syntax tg-v2-hw-8h-lib.py: $(head -c 200 "$EV/syntax.err")"; bad=$((bad + 1)); fi
rm -f "$EV/syntax.err"

say "== 2. the host before the run"
ck "no tg-v2 namespace before the run" "" "$(ip netns list | grep -E '^tg-v2' | tr '\n' ' ')"
none "no keeper unit before the run" "$(systemctl list-units --all --no-legend --plain 'tg-v2-lease-keeper-*' 2>/dev/null | awk '{print $1}' | tr '\n' ' ')"
none "no experiment unit before the run" "$(systemctl list-units --all --no-legend --plain 'tg-v2-*-exp-*' 2>/dev/null | awk '{print $1}' | tr '\n' ' ')"

say "== 3. the portal (read-only)"
s=$(psyn "$GW" 'ip -4 -br addr show br-lan'); { echo "$s"; } > "$EV/portal-facts.txt"
has "portal: br-lan has the gate address" "$s" "$GW/"
s=$(psyn "$GW" 'nft list tables'); echo "$s" >> "$EV/portal-facts.txt"
has "portal: nft table fw4 is there" "$s" "table inet fw4"
none "portal: no table of ours" "$(grep -E 'tollgate|tg[-_]v2' <<<"$s")"
s=$(psyn "$GW" 'ls -d /tmp/tg-v2* /var/lib/tollgate /run/tollgate* 2>/dev/null; ip -o link | grep -o "tg-[a-z0-9-]*"; echo end'); echo "$s" >> "$EV/portal-facts.txt"
ck "portal: nothing of ours in /tmp, /var/lib, /run or in links" "end" "$(tr '\n' ' ' <<<"$s" | sed 's/ *end *$/end/')"
ck "portal: br-lan root qdisc" "qdisc noqueue" "$(psyn "$GW" 'ip -o link show br-lan | grep -o "qdisc [a-zA-Z_]*"')"
# shellcheck disable=SC2016   # the $(…) is the portal's, inside the single quotes that carry it there
has "portal: send_redirects 1/1" "$(psyn "$GW" 'echo "all=$(sysctl -n net.ipv4.conf.all.send_redirects) br-lan=$(sysctl -n net.ipv4.conf.br-lan.send_redirects)"')" "all=1 br-lan=1"
ck "portal: no origin route" "" "$(psyn "$GW" 'ip -4 route show 192.0.2.10 2>/dev/null')"
ck "portal: no lease before the run" "" "$(psyn "$GW" 'ls -d /tmp/tg-v2-lease 2>/dev/null')"

say "== 4. the radio payer (read-only)"
s=$(pfile "$RADIO" "$R/probes/hw-preflight-meshnode.sh"); rc=$?; { echo "$s"; } > "$EV/radio-preflight.txt"
if [ $rc -eq 0 ]; then say "PASS radio: reachable by ssh (probe rc 0)"; ok=$((ok + 1)); else say "FAIL radio: not reachable by ssh (rc $rc): $(head -c 300 <<<"$s" | tr '\n' '|')"; bad=$((bad + 1)); fi
has "radio: the probe ran to its last section" "$s" "== logread tail"   # has NAME TEXT REGEX
has "radio: its way out is the portal" "$s" "via $GW"
ck "radio: no lease before the run" "" "$(psyn "$RADIO" 'ls -d /tmp/tg-v2* 2>/dev/null')"
fp=$(grep -A1 'config fingerprint' <<<"$s" | tail -n 1 | tr -d ' \n'); say "  radio: config fingerprint ${fp:0:12}"

say "== preflight: $ok passed, $bad failed; evidence $EV"
[ "$bad" = 0 ]
