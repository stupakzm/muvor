#!/usr/bin/env bash
# test_errscan_hotkey_wait — the daemon waiting for the shell at login is not
# a fault; a hotkey still dead after a minute is, and so is a session that
# something other than the shell keeps shut.
#
# The daemon starts before GNOME loads extensions, so its first connects
# fail at every login. Its old line carried the error text ("shell: timed
# out") and errscan recorded it as an open fault each time (2026-11-30).
# The lines are read from src/service.rs, so the wording cannot drift from
# what this test plants.
set -uo pipefail
cd "$(dirname "$0")/.."

wait_line=$(grep -o 'println!("muvor daemon: [^"]*hotkey listener[^"]*")' src/service.rs \
    | sed 's/^println!("//; s/")$//')
dead_fmt=$(grep -o '"muvor daemon: no hotkey listener after [^"]*"' src/service.rs | tr -d '"')
if [ -z "$wait_line" ] || [ -z "$dead_fmt" ]; then
    echo "FAIL  src/service.rs has no plain waiting line and no dead-after line for the hotkey listener"
    exit 1
fi
# The session loses the same race, in the same way: until 2026-12-15 its line
# carried the error, which every new install filed at its first login.
session_line=$(grep -o 'println!("session waits [^"]*")' src/service.rs \
    | sed 's/^println!("//; s/")$//')
if [ -z "$session_line" ]; then
    echo "FAIL  src/service.rs has no plain line for a session waiting for the shell"
    exit 1
fi
# Any other dependency missing is a fault: this one killed every click.
broker_fmt=$(grep -o '"session not open yet ({e})[^"]*"' src/service.rs | tr -d '"')
broker_line="${broker_fmt/\{e\}/uictl socket: Resource temporarily unavailable (os error 11)}"
# uictld says this at every start on a machine without a key policy. muvor
# injects no keys, so there is nothing to configure.
policy_line='uictld: no key policy at /etc/uictl/policy — ALL key injection will be refused (default-deny)'
dead_line=$(printf '%s' "$dead_fmt" | sed 's/{}/60/; s/{e}/shell: timed out/')

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/state/muvor" "$tmp/repo"
printf '%s\n' "$wait_line" "$session_line" "$policy_line" "$broker_line" "$dead_line" > "$tmp/state/muvor/muvord.log"
MUVOR_REPO="$tmp/repo" XDG_STATE_HOME="$tmp/state" \
    bash tools/errscan.sh --since "1 second ago" >/dev/null

fail=0
grep -qF "$wait_line" "$tmp/repo/ERRORS.md" 2>/dev/null \
    && { echo "FAIL  the login wait was recorded as a fault: $wait_line"; fail=1; }
grep -qF "$session_line" "$tmp/repo/ERRORS.md" 2>/dev/null \
    && { echo "FAIL  the session's login wait was recorded as a fault: $session_line"; fail=1; }
grep -qF "no key policy" "$tmp/repo/ERRORS.md" 2>/dev/null \
    && { echo "FAIL  a missing key policy was recorded as a fault"; fail=1; }
grep -qF "Resource temporarily unavailable" "$tmp/repo/ERRORS.md" 2>/dev/null \
    || { echo "FAIL  a session uictld keeps shut was not recorded"; fail=1; }
grep -qF "no hotkey listener after 60 s" "$tmp/repo/ERRORS.md" 2>/dev/null \
    || { echo "FAIL  a hotkey dead after a minute was not recorded"; fail=1; }
[ "$fail" = 0 ] && echo "ok    errscan skips the login wait and records a dead hotkey"
exit $fail
