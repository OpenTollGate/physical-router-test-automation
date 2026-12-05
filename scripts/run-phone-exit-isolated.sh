#!/usr/bin/env bash
# Run a prebuilt Rust test binary without inheriting the bench's FIPS ACL.
# Mount changes are private; the test process runs as the invoking non-root user.
set -euo pipefail
if [[ $# -lt 1 ]]; then
  printf 'Usage: %s TEST_BINARY [libtest arguments...]\n' "$0" >&2
  exit 2
fi
if [[ $(id -u) == 0 ]]; then
  printf 'Invoke as the non-root test owner; sudo is used only for mount isolation.\n' >&2
  exit 2
fi
binary=$(realpath "$1")
shift
[[ -x "$binary" ]] || { printf 'Test binary is not executable\n' >&2; exit 2; }
[[ -d /etc/fips ]] || { printf '/etc/fips must exist as a mount target\n' >&2; exit 2; }
base=${TMPDIR:-${HOME}/.cache}
mkdir -p "$base"
isolated=$(mktemp -d "$base/phone-exit-acl.XXXXXXXX")
trap 'rmdir "$isolated"' EXIT
# This isolates system configuration only, not networking. Tests must use
# loopback, ephemeral identities and their own ports; never production peers.
sudo -n unshare --mount --propagation private sh -eu -c '
  mount --bind "$1" /etc/fips
  owner=$2
  shift 2
  exec runuser -u "$owner" -- "$@"
' sh "$isolated" "$(id -un)" "$binary" "$@"
