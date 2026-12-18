#!/usr/bin/env bash
# Stage tollgate-rs (rust-v2) on the bench portal @@PORTAL_NAME@@ as a GATEWAY (plan tier T0)
# and the BUYER files on this host (ai-legion). Runs on ai-legion.
# Router side is RAM-only (/tmp/tg-v2): nothing persistent is touched. Idempotent: stops a
# previously staged gateway first (a running binary cannot be overwritten), then re-copies.
# Usage: tg-v2-hw-stage.sh [--buyer-only]
#   (no argument)  the gateway on the portal over plain ssh, then the buyer files on this host: T0's way,
#                  before a lease exists. --buyer-only  the buyer files only (B1's stack under
#                  tg-v2-hw/buyer/): what the 8-hour rail's runner needs when it stages the gateway itself,
#                  through the lease (tg-v2-hw-t1.sh stage) — never run the gateway half over a leased portal.
set -euo pipefail
GW="${GW:-@@GW@@}"
WORK="${TG_HW_HOME:-/tmp/opencode}"   # TG_HW_HOME: the rehearsal renders into another directory
ROOT="$WORK/tg-v2-hw"
ARM="$ROOT/bin-arm"
X86="$ROOT/bin-x86"
INSTANCE="${INSTANCE:-prta-hw0}"
SSHO="-o ConnectTimeout=8 -o BatchMode=yes -o LogLevel=ERROR"
R="root@$GW"
# Test keys from tollgate-rs testing/purchase (public; the mint auto-accepts).
GWKEY=@@GWKEY@@
CLKEY=@@CLKEY@@
GWPUB=@@GWPUB@@
gw() { ssh $SSHO "$R" "$@"; }

gateway_half() {   # the portal half: plain ssh, for a portal that carries no lease
echo "== gateway ($GW)"
gw "[ -x /tmp/tg-v2/stop.sh ] && /tmp/tg-v2/stop.sh >/dev/null 2>&1; mkdir -p /tmp/tg-v2/state /tmp/tg-v2/run"
scp -O -q $SSHO "$ARM/tollgated" "$ARM/mintd" "$ARM/merchantd" "$R:/tmp/tg-v2/"

gw "cat > /tmp/tg-v2/tollgate.yaml" <<EOF
instance: "$INSTANCE"
identity:
  secret_key: "$GWKEY"
merchant:
  socket: "/tmp/tg-v2/run/merchantd.sock"
mint:
  url: "http://$GW:3338"
  local: "http://127.0.0.1:3337"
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
enforcer:
  kind: ip
  interface: br-lan
network:
  listen: "0.0.0.0:4747"
control_socket: "/tmp/tg-v2/run/control.sock"
EOF

gw "cat > /tmp/tg-v2/mint.yaml" <<EOF
unit: "byte"
url: "http://$GW:3338"
seed_file: "/tmp/tg-v2/state/mint.seed"
file: "/tmp/tg-v2/state/mint.sqlite"
public:
  listen: "0.0.0.0:3338"
private:
  listen: "127.0.0.1:3337"
auto_accept: true
issue_quotes_per_minute: 60
EOF

gw "cat > /tmp/tg-v2/merchant.yaml" <<EOF
listen: "127.0.0.1:3340"
socket: "/tmp/tg-v2/run/merchantd.sock"
control: "/tmp/tg-v2/state/merchantd-control.sock"
mint:
  url: "http://$GW:3338"
  private: "http://127.0.0.1:3337"
  unit: "byte"
accepts:
  - mint: "http://$GW:3338"
    unit: "byte"
wallet:
  file: "/tmp/tg-v2/state/wallet.sqlite"
  seed_file: "/tmp/tg-v2/state/wallet.seed"
  mint: "http://$GW:3338"
  unit: "byte"
EOF

# BusyBox has no curl, no fractional sleep: the mint probe is uclient-fetch with a 3 s timeout
# and every wait is a 1 s poll. The ARM core is slower than the vlab's, so the budgets are wider.
gw "cat > /tmp/tg-v2/start.sh" <<'EOF'
#!/bin/sh
# Start the three daemons in dependency order, like packaging/ init script.
cd /tmp/tg-v2 || exit 1
export RUST_LOG="${RUST_LOG:-info}"
pids() {
  for d in /proc/[0-9]*; do
    e=$(readlink "$d/exe" 2>/dev/null) || continue
    case "$e" in /tmp/tg-v2/*) printf '%s ' "${d#/proc/}" ;; esac
  done
}
rm -f /tmp/tg-v2/run/control.sock /tmp/tg-v2/run/merchantd.sock
./mintd -c /tmp/tg-v2/mint.yaml --control-socket /tmp/tg-v2/run/mintd.sock >/tmp/tg-v2/run/mintd.log 2>&1 &
i=0
while [ $i -lt 45 ]; do
  wget -q -T 3 -O /dev/null http://127.0.0.1:3337/v1/keysets 2>/dev/null && break
  sleep 1; i=$((i+1))
done
echo "mintd ready after ${i}s"
./merchantd -c /tmp/tg-v2/merchant.yaml >/tmp/tg-v2/run/merchantd.log 2>&1 &
i=0
while [ $i -lt 30 ]; do
  [ -S /tmp/tg-v2/run/merchantd.sock ] && break
  sleep 1; i=$((i+1))
done
./tollgated -c /tmp/tg-v2/tollgate.yaml >/tmp/tg-v2/run/tollgated.log 2>&1 &
i=0
while [ $i -lt 45 ]; do
  [ -S /tmp/tg-v2/run/control.sock ] && break
  sleep 1; i=$((i+1))
done
echo "started pids: $(pids)"
EOF

gw "cat > /tmp/tg-v2/stop.sh" <<'EOF'
#!/bin/sh
# Kill only processes whose executable lives under /tmp/tg-v2, in reverse dependency order.
# Never by name pattern: `pgrep -f /tmp/tg-v2/` matches this shell too. SIGTERM lets each
# daemon exit cleanly (the enforcer drops its nftables table and tc root qdisc on a clean exit);
# the last two lines are the same backstop the packaging init script's stop_service() applies.
for p in tollgated merchantd mintd; do
  for d in /proc/[0-9]*; do
    [ "$(readlink "$d/exe" 2>/dev/null)" = "/tmp/tg-v2/$p" ] && kill "${d#/proc/}" 2>/dev/null
  done
done
i=0
while [ $i -lt 20 ]; do
  n=0
  for d in /proc/[0-9]*; do
    exe=$(readlink "$d/exe" 2>/dev/null) || continue
    case "$exe" in /tmp/tg-v2/*) n=$((n+1)) ;; esac
  done
  [ "$n" -eq 0 ] && break; sleep 1; i=$((i+1))
done
nft delete table inet tollgate 2>/dev/null
tc qdisc del dev br-lan root 2>/dev/null
echo "stopped; remaining: $n"
EOF

# RAM deadman (plan §1): if the controller never cancels it, the portal puts itself back.
gw "cat > /tmp/tg-v2/deadman.sh" <<'EOF'
#!/bin/sh
N="${1:-3600}"
echo $$ > /tmp/tg-v2/run/deadman.pid
sleep "$N"
/tmp/tg-v2/stop.sh
ip route del 192.0.2.10/32 2>/dev/null
sysctl -w net.ipv4.conf.all.send_redirects=1 net.ipv4.conf.br-lan.send_redirects=1 >/dev/null 2>&1
logger -t tg-v2 "deadman fired after ${N}s: v2 stopped, route and send_redirects restored"
EOF

gw "chmod +x /tmp/tg-v2/start.sh /tmp/tg-v2/stop.sh /tmp/tg-v2/deadman.sh; sha256sum /tmp/tg-v2/tollgated /tmp/tg-v2/mintd /tmp/tg-v2/merchantd; ls -la /tmp/tg-v2; df -k /tmp | tail -1"

}

case "${1:-}" in
  --buyer-only) ;;
  ""|"-") gateway_half ;;
  *) echo "stage: unknown argument: $1 (use --buyer-only)"; exit 64 ;;
esac

echo "== buyer (this host, namespace tg-v2-buyer)"
B="$ROOT/buyer"
mkdir -p "$B/state" "$B/run"
for b in tollgated mintd merchantd; do ln -f "$X86/$b" "$B/$b"; done

cat > "$B/tollgate.yaml" <<EOF
instance: "prta-hw-buyer"
identity:
  secret_key: "$CLKEY"
merchant:
  socket: "$B/run/merchantd.sock"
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
  window_ms: 30000
  renew_lead_ms: 300
peers:
  "$GWPUB":
    endpoint: "$GW:4747"
network:
  listen: "127.0.0.1:14847"
control_socket: "$B/run/control.sock"
EOF

cat > "$B/mint.yaml" <<EOF
unit: "byte"
url: "http://127.0.0.1:13448"
seed_file: "$B/state/mint.seed"
file: "$B/state/mint.sqlite"
public:
  listen: "127.0.0.1:13448"
private:
  listen: "127.0.0.1:13447"
auto_accept: true
issue_quotes_per_minute: 60
EOF

cat > "$B/merchant.yaml" <<EOF
listen: "127.0.0.1:13440"
socket: "$B/run/merchantd.sock"
control: "$B/state/merchantd-control.sock"
mint:
  url: "http://$GW:3338"
  private: "http://$GW:3338"
  unit: "byte"
accepts:
  - mint: "http://$GW:3338"
    unit: "byte"
wallet:
  file: "$B/state/wallet.sqlite"
  seed_file: "$B/state/wallet.seed"
  mint: "http://$GW:3338"
  unit: "byte"
EOF

# DEMAND (bytes/s) is the one knob a test varies; default = the purchase topology.
cat > "$B/start.sh" <<'EOF'
#!/bin/sh
# Usage: start.sh [demand_bytes_per_second]
ROOT=$(cd "$(dirname "$0")" && pwd)
cd "$ROOT" || exit 1
export RUST_LOG="${RUST_LOG:-info}"
pids() {
  for d in /proc/[0-9]*; do
    e=$(readlink "$d/exe" 2>/dev/null) || continue
    case "$e" in "$ROOT"/*) printf '%s ' "${d#/proc/}" ;; esac
  done
}
rm -f "$ROOT/run/control.sock" "$ROOT/run/merchantd.sock"
"$ROOT/mintd" -c "$ROOT/mint.yaml" --control-socket "$ROOT/run/mintd.sock" >"$ROOT/run/mintd.log" 2>&1 &
i=0
while [ $i -lt 20 ]; do
  curl -sf --max-time 2 http://127.0.0.1:13447/v1/keysets >/dev/null 2>&1 && break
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
echo "started pids: $(pids)"
EOF

cat > "$B/stop.sh" <<'EOF'
#!/bin/sh
ROOT=$(cd "$(dirname "$0")" && pwd)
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
echo "stopped; remaining: $n"
EOF
chmod +x "$B/start.sh" "$B/stop.sh"
sh -n "$B/start.sh" && sh -n "$B/stop.sh" && echo "buyer files ok: $(ls "$B" | tr '\n' ' ')"
