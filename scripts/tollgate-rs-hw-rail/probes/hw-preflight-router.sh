#!/bin/sh
# Read-only baseline of the portal (@@PORTAL_NAME@@) before T0. Changes nothing.
echo "== identity"
echo "host=$(uname -n) arch=$(uname -m) kernel=$(uname -r) date=$(date +%s) $(date -u +%FT%TZ)"
echo "== config fingerprint (to prove /etc/config untouched later)"
md5sum /etc/config/* 2>/dev/null | md5sum
ls /etc/rc.d/S*run 2>/dev/null | head -3
echo "== radiolab markers"
ls -la /root/radiolab 2>/dev/null || echo "no /root/radiolab"
ls /root/*.sh /root/*.py 2>/dev/null | head
echo "== tollgate leftovers"
ls -d /tmp/tg-v2 /etc/tollgate /var/lib/tollgate 2>/dev/null || echo "none"
nft list tables
for d in /proc/[0-9]*; do e=$(readlink "$d/exe" 2>/dev/null) || continue; case "$e" in /tmp/*|*tollgate*|*mintd*|*merchantd*) echo "stray proc ${d#/proc/} $e";; esac; done
echo "== firewall defaults (read-only)"
uci -q show firewall.@defaults[0]
echo "== sysctl"
for k in net.ipv4.ip_forward net.ipv4.conf.all.send_redirects net.ipv4.conf.br-lan.send_redirects \
         net.ipv4.conf.all.accept_redirects net.ipv4.conf.all.rp_filter net.ipv4.conf.br-lan.rp_filter \
         net.ipv4.conf.all.accept_ra net.ipv4.icmp_errors_use_inbound_ifaddr; do
  printf '%s=%s\n' "$k" "$(sysctl -n $k 2>/dev/null)"
done
grep -rn "redirect\|rp_filter" /etc/sysctl.conf /etc/sysctl.d/ 2>/dev/null
echo "== routes v4"
ip -4 route
echo "== br-lan"
ip -br addr show br-lan; ip link show br-lan | head -2
bridge link 2>/dev/null | sed 's/^/  /'
echo "== tc / sched modules"
command -v tc || echo "tc: none"
# /proc/modules, not lsmod: OpenWrt's lsmod (kmodloader) has no header line, sorted by name.
grep -E '^(sch_|cls_|act_|em_)' /proc/modules || echo "no sched modules loaded"
echo "loaded modules: $(wc -l < /proc/modules)  orphan modules (loaded, no file): $(for n in $(cut -d' ' -f1 /proc/modules); do d=$(echo "$n" | tr _ -); [ -f "/lib/modules/$(uname -r)/$n.ko" ] || [ -f "/lib/modules/$(uname -r)/$d.ko" ] || echo "$n"; done | tr '\n' ' ')none-if-empty"
ls /lib/modules/$(uname -r)/ | head -20
echo "== apk: what tc-full kmod-sched-core socat would pull"
apk add --simulate tc-full kmod-sched-core socat 2>&1 | head -40
echo "== apk: versions available"
apk search -x tc-full 2>&1 | head -3; apk search -x kmod-sched-core 2>&1 | head -3; apk search -x socat 2>&1 | head -3
apk search -x kmod-sched-act-police kmod-sched-cake kmod-sched-bpf 2>&1 | head -5
echo "== space"
df -k /tmp /overlay | tail -2
grep -E "MemTotal|MemFree|MemAvailable" /proc/meminfo
echo "== busybox applets of interest"
busybox 2>&1 | grep -oE "(^| )(setsid|wget|timeout|md5sum|nohup|pgrep|killall|ip|vi|tar)( |$)" | tr '\n' ' '; echo
ls -la /usr/bin/setsid /usr/bin/wget /usr/bin/timeout 2>&1
