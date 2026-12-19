#!/bin/sh
# Runs ON the portal (@@PORTAL_NAME@@) through `ssh root@@@GW@@ sh -s kmod-sched-core < this`.
# Collects what only the live gateway has: its table, its qdisc, its logs, the kept budgets, the
# package state and the file list of the scheduler kmod package (for the unload at teardown).
# stdout is ONLY the archive; every line of text goes to stderr, so the caller can save stdout to a
# file and unpack it. Read-only apart from /tmp/tg-v2-evidence, which the teardown removes.
PKG="${1:-kmod-sched-core}"
cd /tmp/tg-v2-evidence 2>/dev/null || { mkdir -p /tmp/tg-v2-evidence && cd /tmp/tg-v2-evidence; } || exit 1
nft list table inet tollgate > nft-tollgate.txt 2>&1
tc -s qdisc show dev br-lan > tc-qdisc.txt 2>&1
tc -s class show dev br-lan > tc-class.txt 2>&1
tc -s filter show dev br-lan > tc-filter.txt 2>&1
cp /tmp/tg-v2/run/*.log . 2>/dev/null
cp /tmp/tg-v2/log/*.log . 2>/dev/null   # a leased payload keeps its logs under log/ (tg-v2-hw-t1.sh)
cp /var/lib/tollgate/budgets-*.json budgets.json 2>/dev/null
{ echo "uptime_s $(cut -d' ' -f1 /proc/uptime)"; cat /proc/loadavg; grep -E 'MemAvailable|MemTotal' /proc/meminfo; } > load-mem.txt
{ df -k /overlay; echo; apk list --installed 2>/dev/null | grep -E '^(tc-full|kmod-sched-core|socat|libpthread|librt|libxtables12)-'; } > overlay-packages.txt
{ echo "modules of $PKG as lsmod names:"; apk info -L "$PKG" 2>/dev/null | sed -n 's#^.*/\([a-zA-Z0-9_.-]*\)\.ko$#\1#p' | tr -- '-' '_'; } > modules-of-kmod-package.txt
for f in tollgated.log tollgated-a1.log; do
  [ -f "$f" ] && echo "$f: $(grep -c 'link peer' "$f") link lines, $(wc -l < "$f") lines, $(head -1 "$f" | cut -c12-35) .. $(tail -1 "$f" | cut -c12-35)" >&2
done
echo "modules of $PKG: $(sed 1d modules-of-kmod-package.txt | tr '\n' ' ')" >&2
cd / && tar czf - tmp/tg-v2-evidence
