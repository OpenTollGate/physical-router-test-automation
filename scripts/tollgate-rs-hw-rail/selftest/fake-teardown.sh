#!/usr/bin/env bash
# The stand-in for tg-v2-hw-teardown.sh --del-pkgs in the dry run of the 8-hour rail
# (selftest/parts/8h.sh): what the genuine one does once the leases have ended, minus the packages —
# the stand-in portal's `apk` is a no-op (selftest/nodefs/apk), nothing was installed. The genuine
# shape, step for step: the stations down the genuine way (tg-v2-hw-stations.sh down, through the open
# door: the leases are purged by now), then the read-back the bench asks for before the place is
# released — here: nothing of the lane left on the portal, on the radio payer or on this host.
# No check passes because a probe did not run: a node's probe must answer (probe), a check that
# expects nothing reads "no answer" as a FAIL, and the script's own error output is kept and counted.
# Every miss is a FAIL line and one leftover; the exit status is 0 only when nothing is left. The place
# stays held: releasing it is the runner's (close), not this one's.
# Installed as $T/teardown.sh (TD of tg-v2-hw-t1.sh, which the runner's close calls).
# Usage: fake-teardown.sh --del-pkgs
set -u
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
R=${TG_HW_HOME:-/tmp/opencode}
[ "${1:-}" = --del-pkgs ] || { echo "usage: $(basename "$0") --del-pkgs" >&2; exit 2; }
# The script's own errors (an unbound variable, a mistyped command): shown and counted at the end.
# (Found on the scratch bench, 2026-12-17: a probe's text was left unset, and the two "no process of
# ours" checks read the empty answer as "none" and passed.)
ERR=$(mktemp); trap 'rm -f "$ERR"' EXIT
exec 2> "$ERR"
# addr NAME FILE: the value the render wrote for NAME (the default in the file's first NAME= line)
addr() {
  local l; l=$(grep -m1 "^$1=" "$2"); l=${l#*:-}; l=${l%\"}; l=${l%\}}
  echo "$l"
}
GW=${GW:-$(addr GW "$here/tg-v2-hw-t1.sh")}
RADIO=${RADIO:-$(addr RADIO "$here/tg-v2-hw-8h-lib.sh")}
if [ -z "$GW" ] || [ -z "$RADIO" ]; then
  echo "teardown stand-in: cannot read the rendered addresses" >&2; exit 1
fi
SSHO=(-o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR -o UserKnownHostsFile=/dev/null
  -o StrictHostKeyChecking=no)
psyn() { timeout "${T:-30}" ssh "${SSHO[@]}" "root@$1" "$2" </dev/null 2>&1; }   # the leases are purged: the plain door
# A process "of ours" on a node: its executable lies under the payload directory (what the lease's
# pay_pids counts).
# shellcheck disable=SC2016   # the $(…) is the node's, inside the single quotes that carry it there
PROCS='for d in /proc/[0-9]*; do case "$(readlink $d/exe 2>/dev/null)" in /tmp/tg-v2/*) echo "${d#/proc/}";; esac; done'
# shellcheck disable=SC2016   # the $(…) is the portal's, inside the single quotes that carry it there
SD='echo "all=$(sysctl -n net.ipv4.conf.all.send_redirects) br-lan=$(sysctl -n net.ipv4.conf.br-lan.send_redirects)"'
bad=0
one() { echo "   $1"; case "$1" in FAIL*) bad=$((bad + 1));; esac; }
shown() { head -c 400 <<<"$1" | tr '\n' '|'; }
ck() {  # NAME WANT GOT
  if [ "$2" = "$3" ]; then one "PASS $1 [$3]"; else one "FAIL $1: expected [$2] got [$(shown "$3")]"; fi
}
has() {  # NAME TEXT RE
  if [ -n "$2" ] && grep -q -- "$3" <<<"$2"; then one "PASS $1"
  else one "FAIL $1: [$3] not found in: $(shown "$2")"; fi
}
none() {  # NAME WHAT-IS-LEFT ('' when nothing is) -- this host's own commands only
  if [ -n "$2" ]; then one "FAIL $1: left: $(shown "$2")"; else one "PASS $1"; fi
}
# ADDR 'CMD' (a read-only probe): the node's answer, its lines joined with |; or a line that says the
# node gave none. The answer is empty only when the node ran CMD and CMD printed nothing.
probe() {
  local o; o=$(psyn "$1" "$2"'; echo probe-end' | tr '\n' '|')
  case $o in
    'probe-end|') echo '' ;;
    *'|probe-end|') echo "${o%|probe-end|}" ;;
    *) echo "PROBE DID NOT ANSWER: [${o:-nothing}]" ;;
  esac
}
nones() {  # NAME ADDR 'CMD': CMD lists what is left of one kind on the node
  local o; o=$(probe "$2" "$3")
  case $o in
    '') one "PASS $1" ;;
    'PROBE DID NOT ANSWER:'*) one "FAIL $1: the node did not answer ${o#PROBE DID NOT ANSWER: }" ;;
    *) one "FAIL $1: left: [$(shown "$o")]" ;;
  esac
}
links() { ip -o link show | awk -F': ' '{print $2}' | sed 's/@.*//' | grep -E '^tg-(b[0-9]+|o0|s0|x0)$' | tr '\n' ' '; }
ours() {  # PFX: the pids on this host whose executable lies under PFX
  local e; for e in /proc/[0-9]*/exe; do
    e=${e#/proc/}; case "$(readlink "/proc/$e" 2>/dev/null)" in "$1"/*) echo "${e%/exe} ";; esac
  done
}
units() {  # the lane's units that are up or failed, minus the stand-ins' and the lease holder's
  systemctl list-units --all --no-legend --plain --state=active,activating,deactivating,failed 'tg-v2-*' 2>/dev/null |
    awk '{print $1}' | grep -vE '^tg-v2-st8h-(node-[a-z]+|benchlock)\.' | tr '\n' ' '
}

echo "== 1. stations down (tg-v2-hw-stations.sh down: the genuine one, through the open door)"
out=$(CLIENT_MODE=ns bash "$R/tg-v2-hw-stations.sh" down 2>&1 | tr '\n' ' ' | tr -s ' ')
echo "   stations: ${out:-no answer}"
has "stations: down, no namespace left" "$out" "stations down; namespaces left: 0"

echo "== 2. read-back on the stand-ins (the packages step is a no-op here)"
t=$(probe "$GW" 'nft list tables')
q=$(probe "$GW" 'ip -o link show br-lan | grep -o "qdisc [a-zA-Z_]*"')
rt=$(probe "$GW" 'ip -4 route get 192.0.2.10 2>&1 | head -1')
sr=$(probe "$GW" "$SD" | cut -c1-200)
echo "   portal: nft [$t] qdisc [$q] route [$rt] send_redirects [$sr]"
has "portal: nft table fw4 is listed" "$t" "table inet fw4"
case $t in
  'PROBE DID NOT ANSWER:'*) one "FAIL portal: no table of ours: ${t#PROBE DID NOT ANSWER: }" ;;
  *) none "portal: no table of ours" "$(grep -E 'tollgate|tg[-_]v2' <<<"$t")" ;;
esac
ck "portal: br-lan root qdisc" "qdisc noqueue" "$q"
case $rt in
  ''|'PROBE DID NOT ANSWER:'*) one "FAIL portal: the route probe gave no answer: [${rt:-nothing}]" ;;
  *"192.0.2.10 dev br-lan"*) one "FAIL portal: the origin's route is still there: $rt" ;;
  *) one "PASS portal: no route of the origin's on br-lan [$rt]" ;;
esac
has "portal: send_redirects back at 1/1" "$sr" "all=1 br-lan=1"
nones "portal: nothing of ours under /tmp, /var/lib, /run" "$GW" \
  'ls -d /tmp/tg-v2* /var/lib/tollgate /run/tollgate* 2>/dev/null'
nones "portal: no tg-* link" "$GW" 'ip -o link | grep -o "tg-[a-z0-9-]*"'
nones "portal: no process of ours" "$GW" "$PROCS"
ck "radio: reachable" "up" "$(probe "$RADIO" 'echo up')"
nones "radio: nothing of ours under /tmp" "$RADIO" 'ls -d /tmp/tg-v2* 2>/dev/null'
nones "radio: no tg-* link" "$RADIO" 'ip -o link | grep -o "tg-[a-z0-9-]*"'
nones "radio: no process of ours" "$RADIO" "$PROCS"
none "host: no tg-v2 namespace" "$(ip netns list | grep -E '^tg-v2' | tr '\n' ' ')"
none "host: no station link" "$(links)"
none "host: no blob" "$(find "$R/tg-v2-hw/www" -maxdepth 1 -name 'blob*' 2>/dev/null | tr '\n' ' ')"
none "host: no process of the lane" "$(ours "$R/tg-v2-hw")"
# What may stay: the stand-ins themselves and the bench-lease holder (the runner stops it after this).
none "host: no unit of the lane but the stand-ins and the lease holder" "$(units)"
if [ -s "$ERR" ]; then
  one "FAIL the teardown script's own error output ($(wc -l < "$ERR") line(s); one leftover for all of it):"
  sed 's/^/      /' "$ERR" | head -n 8
fi
echo "== teardown: done on the stand-ins; $bad leftover(s) (the place stays held)"
[ "$bad" = 0 ]
