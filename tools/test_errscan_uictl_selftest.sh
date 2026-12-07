#!/usr/bin/env bash
# test_errscan_uictl_selftest — uictl's install-time impostor test is not a
# muvor fault, and a real refused HELLO still is.
#
# uictl's `make install` starts a uictld that lives about a second, HELLOs as
# every registered name from throwaway pids, and checks each is refused. That
# put three "refused HELLO" blocks in ERRORS.md after every uictl install
# (2026-12-04). A refusal from an instance that keeps running is a real
# binding fault — the 2026-12-02 one was — and must still be recorded.
set -uo pipefail
cd "$(dirname "$0")/.."

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/state/muvor" "$tmp/repo"
j='journal 2026-12-04T21:47:4'
cat > "$tmp/state/muvor/uictld.log" <<LOG
${j}2+01:00 h uictld[100]: uictld: started (pid 100) — clients must re-HELLO
${j}2+01:00 h uictld[100]: uictld: refused HELLO name=muvor from pid 111: the registry binds that name to
${j}3+01:00 h uictld[100]: uictld: signal 15, shutting down
${j}4+01:00 h uictld[200]: uictld: started (pid 200) — clients must re-HELLO
${j}9+01:00 h uictld[200]: uictld: refused HELLO name=speek from pid 222: the registry binds that name to
LOG

MUVOR_REPO="$tmp/repo" XDG_STATE_HOME="$tmp/state" \
    bash tools/errscan.sh --since "1 second ago" >/dev/null

fail=0
grep -q "name=muvor from pid" "$tmp/repo/ERRORS.md" 2>/dev/null \
    && { echo "FAIL  a refusal from uictl's one-second self-test was recorded"; fail=1; }
grep -q "name=speek from pid" "$tmp/repo/ERRORS.md" 2>/dev/null \
    || { echo "FAIL  a refusal from a long-running uictld was dropped"; fail=1; }
[ "$fail" = 0 ] && echo "ok    errscan skips uictl's self-test and keeps real refusals"
exit $fail
