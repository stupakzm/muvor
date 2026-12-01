#!/usr/bin/env bash
# test_errscan_repo — the INSTALLED errscan writes the repo's ERRORS.md.
#
# The timer runs a copy at ~/.local/bin/muvor-errscan (autostart-install.sh
# says why it is a copy). That copy once derived the repo from its own path,
# ~/.local/bin/.., and wrote ~/.local/ERRORS.md for days while the repo's
# file, the one every session reads first, stayed silent.
#
# Runs a copy laid out the same way (bin/ inside a scratch dir, the repo
# elsewhere) against a planted fault in a scratch state dir.
set -uo pipefail
cd "$(dirname "$0")/.."

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/bin" "$tmp/state/muvor" "$tmp/repo"
install -m 0755 tools/errscan.sh "$tmp/bin/muvor-errscan"
printf '%s\n' "$tmp/repo" > "$tmp/state/muvor/repo"
echo "Error: planted by test_errscan_repo" > "$tmp/state/muvor/planted.log"

env -u MUVOR_REPO XDG_STATE_HOME="$tmp/state" \
    "$tmp/bin/muvor-errscan" --since "1 second ago" >/dev/null

fail=0
grep -q "planted by test_errscan_repo" "$tmp/repo/ERRORS.md" 2>/dev/null \
    || { echo "FAIL  the installed copy did not write the recorded repo's ERRORS.md"; fail=1; }
[ -e "$tmp/ERRORS.md" ] \
    && { echo "FAIL  the installed copy wrote ERRORS.md next to its own bin/"; fail=1; }
[ "$fail" = 0 ] && echo "ok    the installed errscan writes the repo's ERRORS.md"
exit $fail
