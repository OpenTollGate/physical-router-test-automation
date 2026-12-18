#!/usr/bin/env bash
# Runs ON ai-legion. Controls the rust-v2 BUYER on a mesh-only node (armv7 or mipsel, BusyBox) through
# the node lease (/tmp/opencode/tg-v2-hw-node.sh): every command here is a lease contact and is
# refused unless the node is ARMED.
# What the node lacks (read on the portal, same firmware family; the preflight confirms it on the node):
# no curl, socat, timeout, nohup, /proc/<pid>/io; nc is a plain pipe (no UNIX sockets). So the
# client's own snapshot is not readable here (the gateway's is: gwctl peer FIELD); a download is
# counted with wc -c through a fifo, an upload by the sink's answer and the br-lan counters.
# Usage: tg-v2-hw-nclctl.sh <push|start [demand]|stop|restart [demand]|status|logs [N]|pull [SECONDS]|uplink [MB]|route|
#                            mem|oom|wallet DIR|fetchlogs DIR|sample start [HZ]|stop|status|mark TEXT|fetch DIR|cnt>
# Env: NODE (@@NODE@@), GW (@@GW@@), ORIGIN (http://192.0.2.10:8080/blob), BIN (the binaries; bin-mipsel for a
#      mipsel node), SKEY (the buyer's key; the radio payer has its own),
#      B_WINDOW_MS B_LEAD_MS B_RESERVE B_BUDGET (the `buying:` block of the node's config, written by `push`:
#      without reserve the node pays per use and needs a budget).
# The node's sampler (tg-v2-hw/sampler.sh) goes with the binaries; `sample` drives it, `fetch` brings its log
# home (the lease keeps the payload's logs, not run/: fetch what an experiment needs before a revert).
set -u
R="${TG_HW_HOME:-/tmp/opencode}"
NODE="${NODE:-@@NODE@@}"
GW="${GW:-@@GW@@}"
ORIGIN="${ORIGIN:-http://192.0.2.10:8080/blob}"
SINK="${SINK:-192.0.2.10}"
W="${W:-$R/tg-v2-hw-node.sh}"   # overridable for dry tests with a stand-in wrapper
BIN="${BIN:-$R/tg-v2-hw/bin-arm}"
SAMPLER="${SAMPLER:-$R/tg-v2-hw/sampler.sh}"
SKEY="${SKEY:-@@CLKEY@@}"
NB=/tmp/tg-v2            # the payload dir on the node: the lease kills and removes everything under it
run() { TGN_TO="${TGN_TO:-150}" bash "$W" "$NODE" run "$1"; }
q() { printf "'%s'" "$(printf '%s' "$1" | sed "s/'/'\\\\''/g")"; }   # one argument, quoted for the node's shell
fetch() {  # fetch NAME DIR : what the node printed went into DIR/NAME.tgz (a tar stream), and it must be a whole one
  local name=$1 dir=$2
  if [ -s "$dir/$name.tgz" ] && tar tzf "$dir/$name.tgz" >/dev/null 2>&1; then
    echo "$name: $(tar tzf "$dir/$name.tgz" | tr '\n' ' ')($(du -k "$dir/$name.tgz" | cut -f1) kB)"
  else
    rm -f "$dir/$name.tgz"; echo "$name: nothing fetched (the node did not answer, or has none)"; return 1
  fi
}

case "${1:-status}" in
  push)
    [ "${B_LEAD_MS:-300}" -lt "${B_WINDOW_MS:-30000}" ] || { echo "push: B_LEAD_MS must be shorter than B_WINDOW_MS"; exit 1; }
    buying="  window_ms: ${B_WINDOW_MS:-30000}
  renew_lead_ms: ${B_LEAD_MS:-300}"
    [ -n "${B_RESERVE:-}" ] && buying="$buying
  reserve: $B_RESERVE"
    [ -n "${B_BUDGET:-}" ] && buying="$buying
  budget: $B_BUDGET"
    [ -f "$SAMPLER" ] || { echo "push: no sampler at $SAMPLER"; exit 1; }
    want=$(cd "$BIN" && sha256sum tollgated mintd merchantd; cd "$(dirname "$SAMPLER")" && sha256sum sampler.sh)
    got=$(tar czf - -C "$BIN" tollgated mintd merchantd -C "$(dirname "$SAMPLER")" sampler.sh | TGN_TO=900 run "mkdir -p $NB/run $NB/state $NB/log && tar xzf - -C $NB && chmod +x $NB/tollgated $NB/mintd $NB/merchantd && cd $NB && sha256sum tollgated mintd merchantd sampler.sh")
    if [ "$got" != "$want" ]; then echo "push: the node's read-back differs"; echo "want: $want"; echo "got:  $got"; exit 1; fi
    echo "binaries on the node (sha256 read back): $(echo "$want" | cut -c1-12 | tr '\n' ' ')"
    TGN_TO=60 run "sh -n $NB/sampler.sh" || { echo "push: the node's sh rejects sampler.sh"; exit 1; }
    TGN_TO=60 run "cat > $NB/start.sh" <<'EOF'
#!/bin/sh
# Usage: start.sh [demand_bytes_per_second]. The node has no curl: the mint probe is uclient-fetch.
ROOT=/tmp/tg-v2
cd "$ROOT" || exit 1
export RUST_LOG="${RUST_LOG:-info}"
pids() {
  for d in /proc/[0-9]*; do
    e=$(readlink "$d/exe" 2>/dev/null) || continue
    case "$e" in "$ROOT"/*) printf '%s ' "${d#/proc/}" ;; esac
  done
}
oom() {   # the payload is the first to die if the router runs out of memory, before anything of its own
  for d in /proc/[0-9]*; do
    case "$(readlink "$d/exe" 2>/dev/null)" in "$ROOT"/*) echo 1000 > "$d/oom_score_adj" 2>/dev/null ;; esac
  done
}
"$ROOT/sampler.sh" mark "start demand=${1:-2000000}" 2>/dev/null
rm -f "$ROOT/run/control.sock" "$ROOT/run/merchantd.sock" "$ROOT/run/mintd.sock"
"$ROOT/mintd" -c "$ROOT/mint.yaml" --control-socket "$ROOT/run/mintd.sock" >"$ROOT/run/mintd.log" 2>&1 &
i=0
while [ $i -lt 30 ]; do
  wget -q -T 2 -O /dev/null http://127.0.0.1:13447/v1/keysets 2>/dev/null && break
  sleep 1; i=$((i+1))
done
"$ROOT/merchantd" -c "$ROOT/merchant.yaml" >"$ROOT/run/merchantd.log" 2>&1 &
i=0
while [ $i -lt 20 ]; do
  [ -S "$ROOT/run/merchantd.sock" ] && break
  sleep 1; i=$((i+1))
done
"$ROOT/tollgated" -c "$ROOT/tollgate.yaml" --demand "${1:-2000000}" >"$ROOT/run/tollgated.log" 2>&1 &
i=0
while [ $i -lt 30 ]; do
  [ -S "$ROOT/run/control.sock" ] && break
  sleep 1; i=$((i+1))
done
oom
echo "started pids: $(pids)"
EOF
    TGN_TO=60 run "cat > $NB/stop.sh" <<'EOF'
#!/bin/sh
# Kill only processes whose executable lives under /tmp/tg-v2, in reverse dependency order.
ROOT=/tmp/tg-v2
"$ROOT/sampler.sh" mark "stop" 2>/dev/null
for p in tollgated merchantd mintd; do
  for d in /proc/[0-9]*; do
    [ "$(readlink "$d/exe" 2>/dev/null)" = "$ROOT/$p" ] && kill "${d#/proc/}" 2>/dev/null
  done
done
i=0
while [ $i -lt 20 ]; do
  n=0
  for d in /proc/[0-9]*; do
    exe=$(readlink "$d/exe" 2>/dev/null) || continue
    case "$exe" in "$ROOT"/*) n=$((n+1)) ;; esac
  done
  [ "$n" -eq 0 ] && break; sleep 1; i=$((i+1))
done
# Two traces land outside the payload directory, where the lease's revert does not look: the
# directory tollgated makes for its instance under /run, and the file it keeps its payers' budgets
# in. This node has no payers, so both are this payload's own, and named after its instance.
rm -rf /run/tollgate-prta-hw-node-buyer
rm -f /var/lib/tollgate/budgets-prta-hw-node-buyer.json; rmdir /var/lib/tollgate 2>/dev/null
echo "stopped; remaining: $n"
EOF
    TGN_TO=60 run "cat > $NB/tollgate.yaml" <<EOF
instance: "prta-hw-node-buyer"
identity:
  secret_key: "$SKEY"
merchant:
  socket: "$NB/run/merchantd.sock"
mint:
  url: "http://127.0.0.1:13448"
  unit: "byte"
vouchers:
  accepted_mints:
    - "http://$GW:3338"
access:
  minimum_flow:
    enabled: true
    bytes_per_second: 4096
grants:
  from_payer_weight: 0
  window_range_ms: [200, 30000]
  min_topup_gap_ms: 200
buying:
$buying
peers:
  "@@GWPUB@@":
    endpoint: "$GW:4747"
network:
  listen: "127.0.0.1:14847"
control_socket: "$NB/run/control.sock"
EOF
    TGN_TO=60 run "cat > $NB/mint.yaml" <<EOF
unit: "byte"
url: "http://127.0.0.1:13448"
seed_file: "$NB/state/mint.seed"
file: "$NB/state/mint.sqlite"
public:
  listen: "127.0.0.1:13448"
private:
  listen: "127.0.0.1:13447"
auto_accept: true
issue_quotes_per_minute: 60
EOF
    TGN_TO=60 run "cat > $NB/merchant.yaml" <<EOF
listen: "127.0.0.1:13440"
socket: "$NB/run/merchantd.sock"
control: "$NB/state/merchantd-control.sock"
mint:
  url: "http://$GW:3338"
  private: "http://$GW:3338"
  unit: "byte"
accepts:
  - mint: "http://$GW:3338"
    unit: "byte"
wallet:
  file: "$NB/state/wallet.sqlite"
  seed_file: "$NB/state/wallet.seed"
  mint: "http://$GW:3338"
  unit: "byte"
EOF
    TGN_TO=60 run "chmod +x $NB/start.sh $NB/stop.sh; sh -n $NB/start.sh && sh -n $NB/stop.sh && ls -la $NB | tr -s ' ' | cut -d' ' -f5,9 | tr '\n' ';'"
    # The payload leaves two traces outside its directory. stop.sh's last lines remove them on a stop; a
    # revert of the lease does not run stop.sh: an undo step of the lease removes them there (B5, E16).
    bash "$W" "$NODE" add payload-traces <<'EOF' >/dev/null 2>&1 || echo "push: the traces' undo step was not registered: a revert would leave /run/tollgate-prta-hw-node-buyer and the budgets file"
#!/bin/sh
rm -rf /run/tollgate-prta-hw-node-buyer
rm -f /var/lib/tollgate/budgets-prta-hw-node-buyer.json; rmdir /var/lib/tollgate 2>/dev/null
exit 0
EOF
    ;;
  start)   run "sh $NB/start.sh ${2:-2000000}" ;;
  stop)    run "sh $NB/stop.sh" ;;
  restart) "$0" stop >/dev/null 2>&1; "$0" start "${2:-2000000}" ;;
  status)  run "sh -s $NB" <<'EOF'
nb=$1
echo "procs: $(for d in /proc/[0-9]*; do case "$(readlink $d/exe 2>/dev/null)" in "$nb"/*) printf '%s ' "${d#/proc/}";; esac; done)"
netstat -tlnp 2>/dev/null | grep -E ':(14847|13447|13448|13440) ' | sed 's/  */ /g' | cut -d' ' -f4,7
echo "node load: $(cut -d' ' -f1-3 /proc/loadavg) mem: $(grep MemAvailable /proc/meminfo | tr -s ' ')"
echo "br-lan rx=$(cat /sys/class/net/br-lan/statistics/rx_bytes) tx=$(cat /sys/class/net/br-lan/statistics/tx_bytes)"
echo "sampler: $(sh $nb/sampler.sh status 2>/dev/null | head -n 1)"
EOF
    ;;
  logs)
    run "sh -s $NB ${2:-12}" <<'EOF'
nb=$1; n=$2
for f in tollgated merchantd mintd; do
  echo "--- $f ($(wc -l < "$nb/run/$f.log" 2>/dev/null) lines)"
  grep -v -E '^\s*$' "$nb/run/$f.log" 2>/dev/null | grep -i -E "error|warn|refus|fail|listen|peer|session|grant|purchase|channel|fund|budget|rate|balance" | tail -"$n" | cut -c1-230
done
EOF
    ;;
  pull)    # http=CODE bytes=N speed_Bps=S time=T brlan_rx=B : a download from the origin through the gateway
    TGN_TO=$(( ${2:-10} + 60 )) run "sh -s $NB $ORIGIN ${2:-10}" <<'EOF'
nb=$1; url=$2; n=$3
code=000; wget -q --spider -T 5 "$url" 2>/dev/null && code=200
[ "$code" = 200 ] || { echo "http=$code bytes=0 speed_Bps=0 time=0.00 brlan_rx=0"; exit 0; }
rm -f "$nb/run/pull.fifo" "$nb/run/pull.bytes"; mkfifo "$nb/run/pull.fifo" || exit 1
cs() { cut -d' ' -f1 /proc/uptime | tr -d .; }   # centiseconds: the node has no fractional date or sleep
r0=$(cat /sys/class/net/br-lan/statistics/rx_bytes); t0=$(cs)
wc -c < "$nb/run/pull.fifo" > "$nb/run/pull.bytes" &
kp=$!
wget -q -O "$nb/run/pull.fifo" "$url" &
wp=$!
end=$((t0 + n * 100))
while [ "$(cs)" -lt "$end" ] && kill -0 "$wp" 2>/dev/null; do sleep 1; done   # n seconds, or until the download ends by itself
kill "$wp" 2>/dev/null
t1=$(cs); r1=$(cat /sys/class/net/br-lan/statistics/rx_bytes)
i=0; while [ $i -lt 10 ] && [ ! -s "$nb/run/pull.bytes" ]; do sleep 1; i=$((i+1)); done
kill "$kp" 2>/dev/null
b=$(tr -dc '0-9' < "$nb/run/pull.bytes" 2>/dev/null); b=${b:-0}
d=$((t1 - t0)); [ "$d" -ge 50 ] || d=50
echo "http=$code bytes=$b speed_Bps=$((b * 100 / d)) time=$((d / 100)).$(printf '%02d' $((d % 100))) brlan_rx=$((r1 - r0))"
rm -f "$nb/run/pull.fifo" "$nb/run/pull.bytes"
EOF
    ;;
  uplink)  # http=CODE bytes=N speed_Bps=S time=T sent=N brlan_tx=B : a PUT of N MB to the origin's sink
    TGN_TO=300 run "sh -s $NB $SINK ${2:-40}" <<'EOF'
nb=$1; sink=$2; mb=$3
bytes=$((mb * 1000000))
cs() { cut -d' ' -f1 /proc/uptime | tr -d .; }
t0=$(cs); x0=$(cat /sys/class/net/br-lan/statistics/tx_bytes)
{ printf 'PUT / HTTP/1.1\r\nHost: %s\r\nContent-Length: %d\r\n\r\n' "$sink" "$bytes"; head -c "$bytes" /dev/zero; } | nc "$sink" 8081 > "$nb/run/up.out" 2>/dev/null
t1=$(cs); x1=$(cat /sys/class/net/br-lan/statistics/tx_bytes)
got=$(tail -1 "$nb/run/up.out" 2>/dev/null | tr -dc '0-9'); got=${got:-0}
d=$((t1 - t0)); [ "$d" -ge 50 ] || d=50
code=000; [ "$got" = "$bytes" ] && code=200
echo "http=$code bytes=$got speed_Bps=$((got * 100 / d)) time=$((d / 100)).$(printf '%02d' $((d % 100))) sent=$bytes brlan_tx=$((x1 - x0))"
rm -f "$nb/run/up.out"
EOF
    ;;
  route)   run "sh -s $NB $GW" <<'EOF'
ip -4 route get 192.0.2.10 2>&1 | head -1; ip -4 route get "$2" 2>&1 | head -1
echo "accept_redirects(all)=$(sysctl -n net.ipv4.conf.all.accept_redirects) rp_filter(br-lan)=$(sysctl -n net.ipv4.conf.br-lan.rp_filter) ip_forward=$(sysctl -n net.ipv4.ip_forward)"
ping -c1 -W2 "$2" | tail -1
EOF
    ;;
  mem)     run "sh -s $NB" <<'EOF'   # one line of key=value
nb=$1
rss=0; n=0
for d in /proc/[0-9]*; do
  case "$(readlink $d/exe 2>/dev/null)" in
    "$nb"/*) n=$((n+1)); r=$(awk '/^VmRSS/{print $2}' $d/status 2>/dev/null); rss=$((rss + ${r:-0})) ;;
  esac
done
echo "uptime=$(cut -d' ' -f1 /proc/uptime) load=$(cut -d' ' -f1-3 /proc/loadavg | tr ' ' '/') $(grep -E '^(MemAvailable|MemFree):' /proc/meminfo | tr -s ' ' | sed 's/: /=/; s/ kB//' | tr '\n' ' ')tmp_used_kB=$(df -k /tmp | tail -n 1 | tr -s ' ' | cut -d' ' -f3) tmp_free_kB=$(df -k /tmp | tail -n 1 | tr -s ' ' | cut -d' ' -f4) payload_pids=$n payload_rss_kB=$rss"
EOF
    ;;
  oom)     run "sh -s $NB" <<'EOF'   # the payload's oom_score_adj, pid=value
nb=$1
for d in /proc/[0-9]*; do
  case "$(readlink $d/exe 2>/dev/null)" in "$nb"/*) printf '%s=%s ' "${d#/proc/}" "$(cat $d/oom_score_adj 2>/dev/null)" ;; esac
done
echo
EOF
    ;;
  wallet)  mkdir -p "${2:?usage: $0 wallet DIR}" && run "sh -s $NB" > "$2/wallet.tgz" <<'EOF'   # the buyer's wallet db, with its WAL
nb=$1
cd "$nb/state" || exit 1
set -- $(ls wallet.sqlite* 2>/dev/null)
[ $# -gt 0 ] || { echo "no wallet files" >&2; exit 1; }
tar czf - "$@"
EOF
    fetch wallet "$2" ;;
  fetchlogs)  mkdir -p "${2:?usage: $0 fetchlogs DIR}" && run "sh -s $NB" > "$2/node-logs.tgz" <<'EOF'   # the daemons' logs and the sampler's (never a fifo)
nb=$1
cd "$nb" || exit 1
set -- $(ls run/*.log sample.log log/* 2>/dev/null)
[ $# -gt 0 ] || { echo "no logs" >&2; exit 1; }
tar czf - "$@"
EOF
    fetch node-logs "$2" ;;
  sample)
    case "${2:-status}" in
      start) run "sh $NB/sampler.sh daemon ${3:-1}" ;;
      stop) run "sh $NB/sampler.sh stop" ;;
      status) run "sh $NB/sampler.sh status" ;;
      mark) shift 2; run "sh $NB/sampler.sh mark $(q "$*")" ;;
      fetch)
        d="${3:?usage: $0 sample fetch DIR}"; mkdir -p "$d"
        run "cat $NB/sample.log" > "$d/sample.log" 2>/dev/null
        echo "sample.log: $(grep -c '^D:' "$d/sample.log" 2>/dev/null) samples, $(grep -c '^E:' "$d/sample.log" 2>/dev/null) markers, $(wc -l < "$d/sample.log" | tr -d ' ') lines" ;;
      *) echo "usage: $0 sample start [HZ]|stop|status|mark TEXT|fetch DIR"; exit 2 ;;
    esac ;;
  cnt)     run "sh $NB/sampler.sh once" ;;   # one line: D:<epoch> U:<uptime> IF:<rx> <tx> M:<MemAvailable kB> T:<OutSegs> <RetransSegs> L:<load1>
  *) echo "usage: $0 push|start [demand]|stop|restart [demand]|status|logs [N]|pull [SECONDS]|uplink [MB]|route|mem|oom|wallet DIR|fetchlogs DIR|sample …|cnt"; exit 2 ;;
esac
