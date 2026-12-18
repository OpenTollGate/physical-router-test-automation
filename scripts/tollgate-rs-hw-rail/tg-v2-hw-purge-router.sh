#!/bin/sh
# Runs ON the portal (@@PORTAL_NAME@@) through `ssh root@@@GW@@ sh -s <mod> [<mod> ...] < this`.
# Purges the three packages the preflight installed (apk removes their dependencies with them) and
# unloads ONLY the kernel modules named on the command line — the file list of kmod-sched-core, read
# from the package before it was purged. Never "every module without a file": firmware modules are
# stored dash-named and shown underscore-named, so that test matches system modules too.
# A module in use stays (rmmod refuses); its file is gone, so it is gone at the next reboot.
# Loaded modules are read from /proc/modules, never from lsmod: OpenWrt's lsmod is kmodloader,
# sorted by name and WITHOUT a header line, so `lsmod | awk 'NR>1'` silently drops the first module
# (that is how act_gact stayed loaded for 35 min on 2026-12-15).
for p in tc-full kmod-sched-core socat; do grep -q "^$p" /etc/apk/world 2>/dev/null || { echo "not in /etc/apk/world: $p (nothing done)"; exit 1; }; done
apk del tc-full kmod-sched-core socat 2>&1 | grep -E 'Purging|OK:|ERROR' 
echo "/etc/config/socat: $(ls /etc/config/socat 2>&1)"
for n in "$@"; do
  grep -q "^$n " /proc/modules 2>/dev/null || continue
  rmmod "$n" 2>/dev/null || echo "  $n: in use or not unloadable, stays loaded"
done
# A second pass for pairs where one depended on the other.
for n in "$@"; do
  grep -q "^$n " /proc/modules 2>/dev/null || continue
  rmmod "$n" 2>/dev/null || true
done
still=""
for n in "$@"; do grep -q "^$n " /proc/modules 2>/dev/null && still="$still $n"; done
echo "of the package's modules still loaded:${still:- none}"
echo "sched-family modules left: $(grep -cE '^(sch_|cls_|act_|em_)' /proc/modules)"
echo "orphan modules (loaded, no file on disk): $(for n in $(cut -d' ' -f1 /proc/modules); do d=$(echo "$n" | tr _ -); [ -f "/lib/modules/$(uname -r)/$n.ko" ] || [ -f "/lib/modules/$(uname -r)/$d.ko" ] || echo "$n"; done | tr '\n' ' ')none-if-empty"
echo "config fingerprint: $(md5sum /etc/config/* 2>/dev/null | md5sum | cut -d' ' -f1)"
echo "overlay: $(df -k /overlay | tail -1 | tr -s ' ')"
