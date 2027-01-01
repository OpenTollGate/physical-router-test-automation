#!/usr/bin/env bash
# Dry runs of the tollgate-rs hardware rail on this host, without a router: every script that talks to
# a node meets a stand-in, and every script that runs on a node runs here under a shell like the node's.
# What a part makes (namespaces, links, units) is removed at the end; its scratch directory
# (/tmp/opencode/selftest/<part>) goes too, unless the part failed.
# Usage: selftest.sh [part...]      a part by name or by path; default: every selftest/parts/*.sh
set -uo pipefail
HERE=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
parts=("$@"); [ ${#parts[@]} -gt 0 ] || parts=("$HERE"/selftest/parts/*.sh)
failed=()
for part in "${parts[@]}"; do
  [ -f "$part" ] || part="$HERE/selftest/parts/$part.sh"
  name=$(basename "$part" .sh); T=/tmp/opencode/selftest/$name
  rm -rf "$T"; mkdir -p "$T"
  echo "== part: $name"
  if T="$T" bash "$part"; then :; else failed+=("$name"); fi
done
echo
if [ ${#failed[@]} -eq 0 ]; then echo "selftest: every part passed"; exit 0; fi
echo "selftest: FAILED: ${failed[*]}"; exit 1
