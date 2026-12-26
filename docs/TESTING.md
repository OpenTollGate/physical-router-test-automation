# TollGate Testing Architecture

## Overview

Three testing venues, sharing one test suite (`tests/phone/`, `tests/browser/`, `tests/api/`), one router abstraction (`lib/router.py`), and one film recording plugin (`lib/film_recorder.py`).

```
┌─────────────────────────────────────────────────────────────────┐
│  Test Suite (pytest)                                            │
│  tests/phone/     — payment, metering, expiry, session, etc.    │
│  tests/browser/   — portal UI, captive portal, dashboard        │
│  tests/api/       — backend API, protocol compliance            │
│                                                                  │
│  --film          — record phone screen, compose evidence film   │
│  --client X      — phone client: adb | cuttlefish | container   │
│  --backend Y     — router backend: go | rust-basic | rust       │
└──────────────────────────┬──────────────────────────────────────┘
                           │
         ┌─────────────────┼─────────────────┐
         ▼                 ▼                 ▼
   Physical Router    QEMU OpenWrt      Cuttlefish Lab
   (GL-MT3000)        (25.12.7+ VM)     (Android VM + hwsim WiFi)
   wired or WiFi      Debian client     real phone UX
   prod-adjacent      fast iteration    captive portal detection
```

## Phone Client Modes

| Mode | Flag | Description | Best for |
|------|------|-------------|----------|
| `adb` | `--client adb` | Physical phone via USB adb | Real hardware validation |
| `cuttlefish` | `--client cuttlefish` | Cuttlefish Android VM on ai-legion | Phone UX testing without hardware |
| `container` | `--client container` | Debian VM via SSH | Fast iteration, no phone needed |
| `mac` | `--client mac` | Mac's WiFi as client | Quick desktop checks |
| `linux` | `--client linux` | Linux desktop WiFi | CI runners |

### Cuttlefish Mode

The Cuttlefish Android VM runs on ai-legion with mac80211_hwsim virtual WiFi.
The phone connects to a TollGate access point (also a VM) over simulated 802.11.

```bash
# Environment
export TOLLGATE_CF_HOST=ai-legion
export TOLLGATE_CF_SERIAL=0.0.0.0:6520
export TOLLGATE_CLIENT=cuttlefish

# Run phone tests
pytest tests/phone/ --client cuttlefish --backend go
```

The `CuttlefishClient` (`lib/clients/cuttlefish.py`) wraps all adb commands in
SSH to the host, providing the same interface as `ADBDevice`.

## Router Backends

| Backend | Flag | Description |
|---------|------|-------------|
| Go | `--backend go` | tollgate-module-basic-go (canonical) |
| Rust 1:1 | `--backend rust-basic` | tollgate-module-basic-rust |
| Rust experimental | `--backend rust` | tollgate-rs |

## Film Recording

```bash
# Record phone screen during tests, compose evidence film
pytest tests/phone/ --client cuttlefish --film

# With narration (requires edge-tts)
pytest tests/phone/ --client cuttlefish --film --film-narrate

# Custom output directory
pytest tests/phone/ --film --film-dir my-evidence/
```

The film plugin (`lib/film_recorder.py`) hooks into pytest:
- Starts `screenrecord` before each phone/browser test
- Pulls the clip after the test completes
- Composes all clips into a single film at session end
- Records test names, outcomes, and timestamps as chapter metadata

## Lab Setup

### Cuttlefish Lab (ai-legion)

Prerequisites on ai-legion:
- Cuttlefish virtual device (`cvd`) running
- mac80211_hwsim loaded
- OpenWrt AP VM (the Cuttlefish-managed AP)

```bash
# On the Mac: connect to the Cuttlefish phone
bash scripts/connect-cuttlefish.sh ai-legion

# Set environment
export TOLLGATE_CF_HOST=ai-legion
export TOLLGATE_SSH_HOST=192.168.94.2   # AP VM IP
export TOLLGATE_SSH_JUMP_HOST=ai-legion  # SSH through ai-legion
export TOLLGATE_BACKEND_URL=http://192.168.94.2:2121

# Run tests
pytest tests/phone/ --client cuttlefish --backend go --film
```

#### Host firewall (ufw)

ai-legion runs ufw with default INPUT DROP. TCP SYNs from the Cuttlefish
guest (guest → OpenWrt AP VM → host tap `cvd-wifiap-01`) arrive at the host
and die silently — no SYN-ACK, portal unreachable, captive probes timing
out. ICMP passes (ufw allows it), which makes this look like a routing bug;
tcpdump on the tap shows SYNs with zero replies (issue #121).

Provision the interface-scoped allows and the guest return route with:

```bash
sudo tools/cvd-host-setup.sh   # idempotent; --dry-run prints without applying
```

Defaults match the lab topology (`cvd-wifiap-01`, guest `192.168.99.0/25`
via AP VM `192.168.94.2`) and can be overridden with `--iface/--subnet/--gw`.

### QEMU Virtual Lab (local or ai-legion)

```bash
# Start OpenWrt 25.12.7 + Debian client VMs (25.12.7 is the minimum supported release)
python3 scripts/virtual-lab.py start-poc --host localhost

# Run tests (uses Debian VM as the phone)
pytest tests/phone/ --client container --backend go

# Clean up
python3 scripts/virtual-lab.py stop-poc --host localhost
```

### Physical Router (GL-MT3000)

```bash
# Point at the router
export TOLLGATE_SSH_HOST=192.168.1.1
export TOLLGATE_CLIENT_IP=<phone-ip>
export TOLLGATE_CLIENT_MAC=<phone-mac>

# Run tests with a physical phone
pytest tests/phone/ --client adb --backend go
```

## Known Issues

### OpenWrt 22.03 + NDS 5.0.2 (Cuttlefish AP VM) — issue #398

The iptables-nft translation on OpenWrt 22.03 strips port matchers from NDS
firewall rules. Pre-auth clients can't reach :2121 or :2051.

**Workaround**: flush all NDS chains and write explicit nftables rules:
```bash
# On the AP VM (via SSH)
for T in ip filter ip nat ip mangle; do
  for C in $(nft list table $T | grep "chain nds" | sed "s/.*chain \([^ ]*\).*/\1/"); do
    nft flush chain $T $C
  done
done
echo f > /proc/net/nf_conntrack
nft add table ip n4s_preauth
nft add chain ip n4s_preauth input '{ type filter hook input priority -2; policy accept; }'
nft add rule ip n4s_preauth input iifname "br-wifi0" counter accept
```

**Fix**: upgrade the Cuttlefish AP VM to OpenWrt 24.10 or later.

### Phone WiFi Association Flakiness

After multiple AP-side wifi reloads or daemon restarts, the wmediumd medium
can wedge. Recovery: full cvd restart on ai-legion.

## Issue Tracker

- [#398](https://github.com/OpenTollGate/tollgate-module-basic-go/issues/398) —
  NDS 5.0.2 on OpenWrt 22.03: iptables-nft strips port matchers
- [#399](https://github.com/OpenTollGate/tollgate-module-basic-go/issues/399) —
  Feature: deauth client on session expiry
- [#18](https://github.com/OpenTollGate/tollgate/issues/18) —
  WIFI-01: vendor IE (OUI 212121) is the real authenticity signal

## OpenWrt Version Compatibility

**25.12.7 is the minimum supported release** (owner ruling 2026-12-25; §7 of
[engineering-policy.md](engineering-policy.md)). The session gate refuses anything below it by
default, and refuses a build that names no stable release.

| Version | Status | Notes |
|---------|--------|-------|
| 25.12.7 and later | ✅ Minimum supported | apk package manager, kernel 6.12, ucode WiFi scripts. The rule lives in `lib/openwrt_minimum.py` |
| 25.12.0 – 25.12.6 | ❌ Refused | below the minimum: lacks 25.12.7's security updates. `PRTA_ALLOW_UNSUPPORTED_OPENWRT=1` for a deliberate exception |
| 24.10.x | ❌ Refused (was "supported" until 2026-12-25) | opkg era; out of interest |
| 22.03.x | ❌ Refused | NDS iptables-nft bug (issue #398) besides |
| `SNAPSHOT`, `-rc`, git-describe | ❌ Refused | names no stable release, so the floor cannot be verified |

On refusal the session stops (**exit status 10**, outside pytest's own 0–5) with one message,
and every flasher outside pytest says the same sentence before its first write:

```
OpenWrt 24.10.1 on the router 192.168.1.1 is below the minimum supported release 25.12.7 (owner ruling 2026-12-25: earlier releases lack its security updates and are not supported here). Refusing. To proceed anyway, set PRTA_ALLOW_UNSUPPORTED_OPENWRT=1: it warns and continues.
```

### OpenWrt 25.12 Assessment (recorded against 25.12.5 — now below the minimum)

**Safe for tollgate — no breaking changes expected:**

- **opkg → apk**: the net4sats-feed already provides apk packages for 25.12+
- **Kernel 6.12.71**: newer mac80211/cfg80211 (from 6.18) — mac80211_hwsim is
  stable across kernel versions; no API changes affecting hostapd or NDS
- **fw4/nftables**: unchanged from 24.10; NDS's nftables integration works
  correctly (the iptables-nft translation bug from 22.03 doesn't apply)
- **ucode WiFi scripts**: internal OpenWrt change; the wireless UCI interface
  (`uci set wireless.*`) and hostapd configuration are unchanged
- **dropbear 2025.89**: standard SSH, no auth changes

**One watch item**: WiFi scripts moved from shell to ucode. The `wifi reload`
and `wifi up/down` commands should work the same, but automated scripts that
parse WiFi script output may need adjustment.

### Recommendation for the Cuttlefish AP VM

Upgrade the AP VM from OpenWrt 22.03 to 25.12.7 or later:

1. Download `openwrt-25.12.7-x86-64-generic-ext4-combined.img.gz` (the minimum supported release)
2. Extract kernel (from boot partition) and rootfs
3. Replace `~/cf/etc/openwrt/images/openwrt_kernel_x86_64` and
   `openwrt_rootfs_x86_64` on ai-legion
4. Restart cvd

This eliminates the NDS 22.03 workaround and aligns with the net4sats-feed's
recommended version.

## QEMU Lab Networking Fix (2026-09-17)

**Root cause**: IP 10.99.99.1 was accidentally assigned to ai-legion's `wlan0`
interface, causing all traffic to that IP to be answered by the host's own
OpenSSH server instead of the QEMU OpenWrt VM's dropbear.

**Symptom**: SSH to 10.99.99.1 showed `Permission denied (publickey)` with
`SSH-2.0-OpenSSH_9.6p1` banner (the host's SSH, not dropbear). Keys and
passwords were being checked against the WRONG server.

**Fix** (on ai-legion):
```bash
# Remove the IP from wlan0
sudo ip addr del 10.99.99.1/24 dev wlan0

# Enable IP forwarding + NAT for the VM bridge
sudo sysctl -w net.ipv4.ip_forward=1
sudo nft add rule ip nat POSTROUTING ip saddr 10.99.99.0/24 oifname "wlan0" counter masquerade

# Allow forwarding through the vps_killswitch
sudo nft insert rule inet vps_killswitch forward iifname "tg-poc-br" accept
sudo nft insert rule inet vps_killswitch forward oifname "tg-poc-br" accept
```

**Prevention**: The `virtual-lab.py start-poc` script should verify that
10.99.99.1 is NOT assigned to any host interface before starting the VM.

## QEMU Lab Complete Fix (2026-09-17, session 2)

Three cascading issues prevented the QEMU OpenWrt 24.10 lab from working:

### 1. IP Conflict (root cause of SSH failures)
**Symptom**: SSH to 10.99.99.1 showed `SSH-2.0-OpenSSH_9.6p1` (host's banner, not dropbear)
**Cause**: `10.99.99.1` was assigned to ai-legion's `wlan0` — all traffic to that IP
went to the host's own SSH daemon. Keys/passwords were checked against the WRONG server.
**Fix**: `sudo ip addr del 10.99.99.1/24 dev wlan0`

### 2. No NAT / Forwarding (VM had no internet)
**Symptom**: VM couldn't ping 8.8.8.8, DNS timed out, daemon entered degraded mode
**Cause**: The `vps_killswitch` nftables table (from VPN setup) had `policy drop` on
forwarding and no rules for the `tg-poc-br` bridge. No masquerade rule for the subnet.
**Fix**:
```bash
sudo sysctl -w net.ipv4.ip_forward=1
sudo nft add rule ip nat POSTROUTING ip saddr 10.99.99.0/24 oifname "wlan0" counter masquerade
sudo nft insert rule inet vps_killswitch forward iifname "tg-poc-br" accept
sudo nft insert rule inet vps_killswitch forward oifname "tg-poc-br" accept
```

### 3. Port 2121 Blocked by NDS Pre-Auth + Stale Emulator
**Symptom**: Daemon reachable from VM's localhost but `Connection refused` from ai-legion
**Cause**: (a) Old Python emulator (`net4sats-captive-server.py`, PID 225679) was still
listening on `0.0.0.0:2121` on ai-legion, intercepting connections. (b) NDS `ndsRTR`
chain allowed :22 and :2050 but NOT :2121 (the tollgate daemon port).
**Fix**:
```bash
# Kill stale emulator
sudo kill -9 <emulator-pid>

# Allow tollgate ports through NDS pre-auth
iptables -I ndsRTR -p tcp --dport 2121 -j ACCEPT
iptables -I ndsRTR -p tcp --dport 2051 -j ACCEPT

# Make persistent
uci add_list nodogsplash.@nodogsplash[0].users_to_router='allow tcp port 2121'
uci add_list nodogsplash.@nodogsplash[0].users_to_router='allow tcp port 2051'
uci commit nodogsplash
```

### Prevention (should be added to virtual-lab.py)
1. **Preflight check**: verify 10.99.99.1 is NOT on any host interface before starting VM
2. **NAT setup**: automatically add masquerade + killswitch rules when bridge is created
3. **Port cleanup**: kill any process on :2121 before deploying the daemon
4. **NDS config**: the tollgate uci-defaults should add :2121/:2051 to users_to_router
   (this may already be in the .ipk's uci-defaults but didn't run on manual deploy)

### Verified Working State
- OpenWrt 24.10.1 ✅
- tollgate-wrt daemon on :2121 (real Go code from main) ✅
- NDS on :2050 ✅
- Mint reachable (signut.cashu.exchange) ✅
- SSH from ai-legion via key ✅
- Internet from VM ✅
- External HTTP to :2121 ✅
- No iptables-nft workaround needed ✅

## ai-legion environment quirks (hit live, 2026-10-13)

Lanes that build or boot things on ai-legion keep hitting the same four
walls — recorded here so the next session does not re-derive them:

- **`/tmp` is quota-exhausted** on the default login. Scratch dirs, worktree
  bundles and `mktemp` targets must live under `$HOME` (a `mktemp -d
  "${TMPDIR:-/tmp}/…"` that resolves to `/tmp` can truncate silently — a
  staged copy died mid-`cp` and surfaced ten minutes later as an SDK
  "No rule to make target").
- **Docker bridge DNS flakes against the Alpine CDN** (`cdn.alpinelinux.org`,
  `dl-cdn…`) while the registry and OpenWrt feeds resolve fine. The
  repo-sanctioned workaround is `docker run --network host` — the same one
  `tests/packaging/apk-install-resolution_test.sh` uses.
- **earlyoom on this host is configured to prefer killing `qemu`** under
  memory pressure — keep gate VMs small (512 MB is enough for the OpenWrt
  images) and expect unexplained VM deaths when big builds run alongside.
- **Lab services already hold `:2121` and `:8080`** on the host, and another
  user's conwrt QEMU owns `:2222`. Probe with `ss -tln` before choosing
  hostfwd ports, and never assume an unexplained `boot:port-free` failure is
  the product's.
