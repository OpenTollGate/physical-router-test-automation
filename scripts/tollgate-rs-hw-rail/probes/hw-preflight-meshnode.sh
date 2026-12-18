#!/bin/sh
# Runs ON a mesh-only node through `ssh root@<node> sh -s < this`. READ-ONLY.
echo "== identity"
echo "host=$(uname -n) arch=$(uname -m) kernel=$(uname -r) uptime=$(cut -d. -f1 /proc/uptime)s date=$(date -u +%FT%TZ)"
echo "cpus=$(grep -c ^processor /proc/cpuinfo) load=$(cut -d' ' -f1-3 /proc/loadavg)"
grep -E "MemTotal|MemAvailable" /proc/meminfo | tr '\n' ' '; echo
df -k /tmp /overlay 2>/dev/null | tail -2
echo "== config fingerprint (md5sum /etc/config/* | md5sum)"
md5sum /etc/config/* 2>/dev/null | md5sum | cut -d' ' -f1
echo "== network"
ip -4 -br addr show br-lan; echo "default: $(ip -4 route | grep default)"
echo "v4 routes: $(ip -4 route | wc -l) lines; ours (192.0.2.0/24): $(ip -4 route | grep -c '192.0.2\.')"
echo "redirects: all=$(sysctl -n net.ipv4.conf.all.accept_redirects) br-lan=$(sysctl -n net.ipv4.conf.br-lan.accept_redirects) rp_filter br-lan=$(sysctl -n net.ipv4.conf.br-lan.rp_filter)"
echo "ip_forward=$(sysctl -n net.ipv4.ip_forward)"
echo "== radios / mesh"
iw dev 2>/dev/null | grep -E "Interface|type|ssid|channel" | tr -s ' ' | tr '\n' ';' ; echo
for i in $(iw dev 2>/dev/null | awk '/Interface/ {print $2}'); do echo "  $i stations=$(iw dev $i station dump 2>/dev/null | grep -c '^Station') up=$(ip -br link show $i | awk '{print $2}')"; done
echo "mesh11sd pid=$(pidof mesh11sd | tr ' ' ',') dropbear pid=$(pidof dropbear | tr ' ' ',') keys=$(grep -c . /etc/dropbear/authorized_keys 2>/dev/null)"
echo "bridge ports: $(ls /sys/class/net/br-lan/brif 2>/dev/null | tr '\n' ' ')"
echo "== nft tables: $(nft list tables 2>/dev/null | tr '\n' ';')"
echo "== qdisc br-lan: $(tc qdisc show dev br-lan 2>&1 | tr '\n' ';')"
echo "== door: ping portal"
ping -c 5 -W 2 @@GW@@ 2>&1 | tail -2
echo "== other lanes' state (not ours, do not touch)"
ls -la /root/radiolab 2>/dev/null | head -12 || echo "no /root/radiolab"
ls /root/*.sh /root/*.py 2>/dev/null | head
echo "tmp: $(ls /tmp | tr '\n' ' ')"
for d in /proc/[0-9]*; do c=$(tr '\0' ' ' < "$d/cmdline" 2>/dev/null); case "$c" in *deadman*|*radiolab*|*tollgate*|*tg-v2*|*apdoor*) echo "proc ${d#/proc/}: $c";; esac; done
echo "exe under /tmp: $(for d in /proc/[0-9]*; do case "$(readlink $d/exe 2>/dev/null)" in /tmp/*) echo "${d#/proc/}:$(readlink $d/exe)";; esac; done | tr '\n' ' ')none-if-empty"
echo "== tools"
for t in setsid nohup nc timeout wget ip nft tc sha256sum md5sum flock jsonfilter; do printf '%s=%s ' "$t" "$(command -v $t >/dev/null 2>&1 && echo y || echo n)"; done; echo
echo "tc: $(tc qdisc show dev lo 2>&1 | head -1)"
echo "== logread tail (mesh11sd)"
logread 2>/dev/null | tail -4 | cut -c1-170
