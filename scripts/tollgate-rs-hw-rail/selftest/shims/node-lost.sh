#!/usr/bin/env bash
# A door that answers nothing: the stand-in for tg-v2-hw-node.sh of ONE experiment of the dry run
# (stlost, selftest/8h/stlost.sh). `status` is the runner's lease poll (hw8_sleep in
# tg-v2-hw-8h-lib.sh asks it every 30 s, every second under the selftest): here it answers nothing and
# exits 255, as a node that went away does. Every other command goes to the genuine script beside it.
# Passed as a run argument (HW8_W=...): the experiment's whole view of the portal hangs on it, and
# nothing else does. Installed as $T/tg-v2-hw-node-lost.sh.
here=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
[ "${!#}" = status ] && exit 255   # node.sh ADDR status: the last word names the command
exec bash "$here/tg-v2-hw-node.sh" "$@"
