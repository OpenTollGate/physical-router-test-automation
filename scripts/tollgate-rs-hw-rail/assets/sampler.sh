#!/bin/sh
# The node's sampler: one line per sample with what a radio payer's own box can tell about the
# experiment (its interface counters, its memory, its TCP retransmissions). Runs on the node (BusyBox
# ash: no fractional sleep, no curl, a plain nc) inside the lease's payload directory, so the lease
# removes it. A shell loop is not a payload process (the lease kills by executable path), so the loop
# ends by itself: it runs while the flag file $NB/run/sample.on exists and for at most MAXLINES lines
# (21600 = six hours at 1 Hz, about 2 MB of the node's RAM-backed /tmp).
#   sampler.sh once           one line to stdout
#   sampler.sh paced          one line per line on stdin (the controller sets the pace: a rehearsal at any rate)
#   sampler.sh daemon [HZ]    in the background until `stop` or MAXLINES; HZ above 1 needs usleep (BusyBox has none)
#   sampler.sh mark TEXT      an event marker in the log (the edges of a restart, an away window)
#   sampler.sh status | stop
# Env: NB (payload dir, /tmp/tg-v2), IF (the interface, br-lan), LOG ($NB/sample.log), MAXLINES.
# The log's lines:
#   D:<epoch> U:<uptime> IF:<rx_bytes> <tx_bytes> M:<MemAvailable kB> T:<Tcp OutSegs> <RetransSegs> L:<load1>
#   E:<uptime> <TEXT>      a marker      S:<uptime> ...   the sampler's own start and stop
# One awk reads the six files and copies the counters as text: one process per sample (about 2% of one
# core on an MT7621 at 1 Hz), and no 32-bit arithmetic on a counter that passes 2 GB after a quarter of
# an hour of downloads (BusyBox awk prints such a number as -2147483648). A spin on /proc/uptime for a
# sharper pace would take a whole core, and with it the retransmissions this sampler exists to count.
# `tg-v2-hw-8h-lib.py nodesample FILE` turns the log into CSV.
NB=${NB:-/tmp/tg-v2}
LOG=${LOG:-$NB/sample.log}
RUN=$NB/run
S=/sys/class/net/${IF:-br-lan}/statistics
MAXLINES=${MAXLINES:-21600}
PAT='^D:[0-9]+ U:[0-9.]+ IF:[0-9]+ [0-9]+ M:[0-9]+ T:[0-9]+ [0-9]+ L:[0-9.]+$'
now() { cut -d' ' -f1 /proc/uptime; }
lines() { wc -l < "$LOG" 2>/dev/null | tr -d ' '; }
line() {
  awk '
    FILENAME ~ /\/uptime$/  { u = $1 }
    FILENAME ~ /\/snmp$/    { if ($1 == "Tcp:") { if (!h) { for (i = 1; i <= NF; i++) t[i] = $i; h = 1 } else for (i = 1; i <= NF; i++) v[t[i]] = $i } }
    FILENAME ~ /\/meminfo$/ { if ($1 == "MemAvailable:") m = $2 }
    FILENAME ~ /\/loadavg$/ { l = $1 }
    FILENAME ~ /rx_bytes$/  { rx = $1 }
    FILENAME ~ /tx_bytes$/  { tx = $1 }
    END { printf "D:%d U:%s IF:%s %s M:%s T:%s %s L:%s\n", systime(), u, rx, tx, m, v["OutSegs"], v["RetransSegs"], l }
  ' /proc/uptime /proc/net/snmp /proc/meminfo /proc/loadavg "$S/rx_bytes" "$S/tx_bytes" 2>/dev/null
}
# The running sampler, or nothing: a pid file whose process still carries this script in its command line.
running() {
  [ -s "$RUN/sample.pid" ] || return 1
  p=$(cat "$RUN/sample.pid")
  kill -0 "$p" 2>/dev/null || return 1
  tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null | grep -q 'sampler\.sh'
}

case "$1" in
  once) line ;;
  paced) while IFS= read -r _; do line; done ;;
  daemon)
    hz=${2:-1}
    if running; then echo "sampler already running: pid $(cat "$RUN/sample.pid") ($(lines) lines in $LOG)"; exit 0; fi
    if [ "$hz" -gt 1 ] && ! command -v usleep >/dev/null 2>&1; then echo "sampler: no usleep here, 1 Hz"; hz=1; fi
    mkdir -p "$RUN" "$NB"; rm -f "$RUN/sample.pid"; : > "$RUN/sample.on"
    if command -v setsid >/dev/null 2>&1; then setsid sh "$0" loop "$hz" >>"$LOG" 2>&1 </dev/null &
    else ( trap '' HUP; exec sh "$0" loop "$hz" >>"$LOG" 2>&1 </dev/null ) & fi
    i=0; while [ $i -lt 5 ] && ! running; do sleep 1; i=$((i + 1)); done
    running || { rm -f "$RUN/sample.on"; echo "sampler: did not start (no pid file after ${i}s)"; exit 1; }
    i=0; while [ $i -lt 3 ] && ! tail -n 1 "$LOG" | grep -q '^D:'; do sleep 1; i=$((i + 1)); done
    if ! tail -n 1 "$LOG" | grep -Eq "$PAT"; then rm -f "$RUN/sample.on"; echo "sampler: the node does not answer the fields: [$(tail -n 1 "$LOG")]"; exit 1; fi
    echo "sampler running: pid $(cat "$RUN/sample.pid"), ${hz} Hz, $LOG: $(tail -n 1 "$LOG")" ;;
  loop)
    hz=${2:-1}; us=0; [ "$hz" -gt 1 ] && us=$((1000000 / hz))
    echo "$$" > "$RUN/sample.pid"
    echo "S:$(now) sampler start pid=$$ hz=$hz if=${IF:-br-lan}" >> "$LOG"
    n=$(lines); n=${n:-0}
    while [ -e "$RUN/sample.on" ] && [ "$n" -lt "$MAXLINES" ]; do
      line >> "$LOG"; n=$((n + 1))
      if [ "$us" -gt 0 ]; then usleep "$us"; else sleep 1; fi
    done
    echo "S:$(now) sampler stop lines=$n flag=$([ -e "$RUN/sample.on" ] && echo on || echo off)" >> "$LOG"
    rm -f "$RUN/sample.pid" ;;
  mark) shift; mkdir -p "$NB"; echo "E:$(now) $*" >> "$LOG" ;;
  status)
    if running; then a=yes; else a=no; fi
    echo "flag=$([ -e "$RUN/sample.on" ] && echo on || echo off) pid=$(cat "$RUN/sample.pid" 2>/dev/null || echo none) alive=$a lines=$(lines) samples=$(grep -c '^D:' "$LOG" 2>/dev/null) markers=$(grep -c '^E:' "$LOG" 2>/dev/null)"
    echo "first: $(grep '^D:' "$LOG" 2>/dev/null | head -n 1)"
    echo "last:  $(grep '^D:' "$LOG" 2>/dev/null | tail -n 1)" ;;
  stop)
    rm -f "$RUN/sample.on"; p=""; [ -s "$RUN/sample.pid" ] && p=$(cat "$RUN/sample.pid")
    i=0; while running && [ $i -lt 6 ]; do sleep 1; i=$((i + 1)); done
    if running; then echo "sampler: pid $p did not stop within 6 s (not signalled: verify it is the sampler's)"; exit 1; fi
    rm -f "$RUN/sample.pid"
    echo "sampler stopped: $(grep '^S:' "$LOG" 2>/dev/null | tail -n 1) | $(lines) lines in $LOG" ;;
  *) sed -n '2,/^NB=/p' "$0" | sed '$d'; exit 2 ;;
esac
