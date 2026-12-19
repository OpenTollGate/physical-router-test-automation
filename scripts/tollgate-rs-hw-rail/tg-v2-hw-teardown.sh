#!/usr/bin/env bash
# Runs ON ai-legion. Ends a rust-v2 session on the bench portal @@PORTAL_NAME@@ in the order that keeps
# the evidence: collect first (and stop if that failed), then the rig down, then read the router and
# the host back against what the preflight recorded. The labgrid place is released LAST and only on a
# clean run.
#
# Usage: tg-v2-hw-teardown.sh [--release] [--del-pkgs]
#   --release    also release labgrid place ap-lan2 (skipped when the read-back shows a leftover)
#   --del-pkgs   purge the packages the preflight installed, after `apk del --simulate` names exactly
#                the six it brought in, then unload ONLY the modules kmod-sched-core owned
#
# Two defects of the first version (2026-12-15), both fixed here:
#  - the archive came down behind the script's own text lines on the same stdout, so `tar xzf`
#    failed and step 2 went on and deleted the router-side files. Text now goes to stderr, the
#    stream is verified, and nothing is deleted unless it unpacked.
#  - "loaded module with no file on disk" is NOT a test for "mine": firmware modules are stored
#    dash-named (leds-gpio.ko) while lsmod shows underscores (leds_gpio). It matched seven system
#    modules and unloaded them (restored with modprobe in the same session). The module list now
#    comes from the package's own file list, read BEFORE the purge.
#  - OpenWrt's lsmod is kmodloader: sorted by name, NO header line. `lsmod | awk 'NR>1'` drops the
#    first module, so act_gact (the first of the package's modules by name) was missed in every
#    listing and stayed loaded until removed by hand 35 min later. Read /proc/modules, and the
#    read-back below flags any module that is loaded but has no file on disk (under either spelling).
set -u
G=/tmp/opencode/tg-v2-hw-gwctl.sh
C=/tmp/opencode/tg-v2-hw-clctl.sh
S=/tmp/opencode/tg-v2-hw-stations.sh
GWIP="${GWIP:-@@GW@@}"
E=/tmp/opencode/tg-v2-hw/evidence
B=/tmp/opencode/tg-v2-hw/buyer
BUYERIP="${CLIENT:-@@CLIENT@@}"
SSHO="-o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR"
export LG_COORDINATOR=@@COORD@@
PLACE=ap-lan2
# What the preflight recorded on this portal before anything of ours touched it.
FP_BASELINE=@@FP_PORTAL@@
KMODPKG=kmod-sched-core
SIX="kmod-sched-core libpthread librt libxtables12 socat tc-full"   # LC_ALL=C sort order, as `plan` is built
vm() { ssh $SSHO "root@$GWIP" "$@" </dev/null; }
left=0
note() { echo "LEFTOVER: $*"; left=$((left+1)); }
RELEASE=0; DELPKGS=0
for a in "$@"; do case "$a" in --release) RELEASE=1 ;; --del-pkgs) DELPKGS=1 ;; *) echo "unknown argument: $a"; exit 2 ;; esac; done

echo "== 1. evidence"
mkdir -p "$E/router" "$E/buyer"
# The router-side script keeps stdout to the archive and puts its text on stderr.
ssh $SSHO "root@$GWIP" "sh -s $KMODPKG" </tmp/opencode/tg-v2-hw-evidence-router.sh > "$E/router-evidence.tgz" 2> "$E/router-evidence.stderr"
cat "$E/router-evidence.stderr"
if tar tzf "$E/router-evidence.tgz" >/dev/null 2>&1 && tar xzf "$E/router-evidence.tgz" -C "$E/router" --strip-components=2; then
  echo "router evidence: $(ls "$E/router" | tr '\n' ' ')"
else
  note "the router archive did not come down intact ($E/router-evidence.tgz) — nothing was deleted; inspect by hand"
  vm 'ls -la /tmp/tg-v2-evidence /tmp/tg-v2/run 2>&1'
  exit 1
fi
cp "$B"/run/*.log "$E/buyer/" 2>/dev/null; echo "buyer evidence: $(ls "$E/buyer" | tr '\n' ' ')"
journalctl -u tg-v2-origin-http -u tg-v2-origin-sink -u tg-v2-buyer.scope --no-pager -n 300 > "$E/origin-buyer-journal.txt" 2>&1

echo "== 2. rig down"
"$C" stop 2>&1 | tail -1
"$G" stop 2>&1 | tail -3
"$G" deadman cancel 2>&1
vm "rm -rf /tmp/tg-v2 /tmp/tg-v2-evidence; rm -f /var/lib/tollgate/budgets-*.json; rmdir /var/lib/tollgate 2>/dev/null; rmdir /run/tollgate-* 2>/dev/null; ip neigh del $BUYERIP dev br-lan 2>/dev/null; echo 'router files removed'"
if [ "$DELPKGS" = 1 ]; then
  # The modules BEFORE the purge removes their package: its own file list, from the evidence above.
  mods=$(sed 1d "$E/router/modules-of-kmod-package.txt" | tr -- '-' '_' | sort | tr '\n' ' ')
  plan=$(vm "apk del --simulate tc-full kmod-sched-core socat 2>&1" | sed -n 's/^.*) Purging \([a-zA-Z0-9_.+-]*\) (.*/\1/p' | LC_ALL=C sort | tr '\n' ' ')
  if [ "$plan" = "$SIX " ]; then
    echo "apk del --simulate names exactly the six it brought in: $plan"
    echo "modules the package owned: ${mods:-none listed}"
    ssh $SSHO "root@$GWIP" "sh -s $mods" </tmp/opencode/tg-v2-hw-purge-router.sh 2>&1 | tee "$E/apk-del.log"
  else
    note "apk del --simulate names [$plan], not exactly [$SIX] — nothing removed"
  fi
fi
"$S" down 2>&1

echo "== 3. read-back"
echo "-- router"
vm 'echo "nft tables:"; nft list tables
    echo "br-lan root qdisc: $(tc qdisc show dev br-lan 2>&1 | head -1)"
    echo "route to 192.0.2.10: $(ip route get 192.0.2.10 2>&1 | head -1)"
    echo "send_redirects all=$(sysctl -n net.ipv4.conf.all.send_redirects) br-lan=$(sysctl -n net.ipv4.conf.br-lan.send_redirects)"
    echo "config fingerprint: $(md5sum /etc/config/* 2>/dev/null | md5sum | cut -d" " -f1)"
    echo "ours on disk: $(ls -d /tmp/tg-v2* /var/lib/tollgate /run/tollgate* 2>/dev/null | tr "\n" " ")none-if-empty"
    echo "our processes: $(for d in /proc/[0-9]*; do case "$(readlink $d/exe 2>/dev/null)" in /tmp/tg-v2/*) echo "${d#/proc/}";; esac; done)none-if-empty"
    echo "listeners on our ports: $(netstat -tlnp 2>/dev/null | grep -cE ":(4747|3338|3337|3340) ")"
    echo "packages of the six: $(apk list --installed 2>/dev/null | grep -cE "^(tc-full|kmod-sched-core|socat|libpthread|librt|libxtables12)-")"
     echo "overlay: $(df -k /overlay | tail -1 | tr -s " ")"
     echo "sched-family modules left: $(grep -cE "^(sch_|cls_|act_|em_)" /proc/modules)"
     echo "orphan modules (loaded, no file on disk): $(for n in $(cut -d" " -f1 /proc/modules); do d=$(echo "$n" | tr _ -); [ -f "/lib/modules/$(uname -r)/$n.ko" ] || [ -f "/lib/modules/$(uname -r)/$d.ko" ] || echo "$n"; done | tr "\n" " ")none-if-empty"' | tee "$E/teardown-router.txt"
grep -q "tollgate" "$E/teardown-router.txt" && note "router: a tollgate nft table is listed"
grep -q "^orphan modules (loaded, no file on disk): none-if-empty" "$E/teardown-router.txt" || note "router: a module is loaded that has no file on disk (see teardown-router.txt)"
if [ "$DELPKGS" = 1 ]; then grep -q "^sched-family modules left: 0" "$E/teardown-router.txt" || note "router: sched/cls/act/em modules still loaded"; fi
grep -q "^br-lan root qdisc: qdisc htb" "$E/teardown-router.txt" && note "router: the htb root qdisc is still on br-lan"
grep -q "192.0.2.10 dev br-lan" "$E/teardown-router.txt" && note "router: our /32 route is still there"
grep -q "send_redirects all=1 br-lan=1" "$E/teardown-router.txt" || note "router: send_redirects is not back at 1/1"
grep -q "listeners on our ports: 0" "$E/teardown-router.txt" || note "router: something still listens on a port of ours"
fp=$(sed -n 's/^config fingerprint: //p' "$E/teardown-router.txt")
if [ "$fp" = "$FP_BASELINE" ]; then echo "config fingerprint: back at the preflight baseline"
else note "router: config fingerprint $fp, preflight baseline $FP_BASELINE (differs only while /etc/config/socat is installed)"; fi
pk=$(sed -n 's/^packages of the six: //p' "$E/teardown-router.txt")
if [ "$DELPKGS" = 1 ] && [ "${pk:-x}" != 0 ]; then note "router: $pk of the six packages still installed"; fi
[ "$($G deadman cancel 2>/dev/null)" = "no deadman running" ] || note "router: deadman still running"
echo "-- host"
rm -f /tmp/tg-v2-pull.* /tmp/tg-v2-hw-check6.out
{ echo "namespaces: $(ip netns list | grep -E '^tg-v2' | tr '\n' ' ')none-if-empty"
  echo "units: $(systemctl list-units --all --no-legend 'tg-v2*' 2>/dev/null | awk '{print $1}' | tr '\n' ' ')none-if-empty"
  echo "route to 192.0.2.10: $(ip route get 192.0.2.10 2>&1 | head -1)"
  echo "our links: $(ip -br link | grep -E 'tg-b0|tg-o0' | tr '\n' ' ')none-if-empty"
  echo "buyer processes: $(for d in /proc/[0-9]*; do case "$(readlink "$d/exe" 2>/dev/null)" in "$B"/*) echo "${d#/proc/}";; esac; done)none-if-empty"
  echo "sparse files left: $(ls /tmp/opencode/tg-v2-hw/www/ 2>/dev/null | tr '\n' ' ')none-if-empty"
} | tee "$E/teardown-host.txt"
grep -q '^namespaces: tg-v2' "$E/teardown-host.txt" && note "host: a tg-v2 namespace is left"
grep -q 'via @@GW@@' "$E/teardown-host.txt" && note "host: still routes 192.0.2.10 via the portal"
grep -q '^sparse files left: [a-z]' "$E/teardown-host.txt" && ! grep -q '^sparse files left: none-if-empty' "$E/teardown-host.txt" && note "host: sparse files left in www/"  # the sentinel itself starts with a letter: it matched in every read-back until 2026-12-16

echo "== $left leftover(s)"
if [ "$RELEASE" = 1 ]; then
  if [ "$left" = 0 ]; then labgrid-client -p "$PLACE" release 2>&1 | tail -2; echo "place $PLACE held after release: $(labgrid-client who 2>/dev/null | grep -c " $PLACE ")"
  else echo "place $PLACE NOT released: fix the leftovers first"; exit 1; fi
fi
[ "$left" = 0 ]
