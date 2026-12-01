#!/usr/bin/env bash
# security-check — CLAUDE.md's non-negotiable rules, as checks that fail.
#
#   bash tools/security-check.sh          the tree (unattended, a `commit` check)
#   bash tools/security-check.sh --live   also the running daemon (a `live` check)
#
# Each rule here was prose until now, kept by whoever remembered it. A rule
# that only a reader enforces is broken by the first edit nobody reads.
set -uo pipefail
cd "$(dirname "$0")/.."

fail=0
bad()  { echo "FAIL  $*"; fail=1; }
good() { echo "ok    $*"; }

# The product's source lines (not tools/, the harness), comments stripped:
# a doc comment that SAYS "muvor never reads /dev/input" must not count.
code() {
    grep -rnE "$1" --include='*.rs' --include='*.js' --include='*.py' --include='*.sh' \
        src crates extension 2>/dev/null \
        | grep -vE '^[^:]+:[0-9]+:\s*(//|#|\*)'
}

# 1. muvor never opens an input device. Keys come from the compositor and
#    injection goes through uictld; neither half is a keylogger by accident.
hits="$(code '/dev/(input|uinput)')"
[ -z "$hits" ] && good "no source opens /dev/input or /dev/uinput" \
               || bad "a source names an input device:"$'\n'"$hits"

# 2. muvor injects pointer events only. uictld registers it with no key
#    profile; a key op in the binary would be refused today and a hole the
#    day someone widens that profile.
hits="$(grep -rnE 'BatchItem::Key|Op::Key|Request::Key' src | grep -vE ':\s*//')"
[ -z "$hits" ] && good "the binary sends no key injection to uictl" \
               || bad "the binary builds a key injection:"$'\n'"$hits"

# 3. `unsafe` is forbidden, and every crate inherits the ban.
grep -qE '^unsafe_code\s*=\s*"forbid"' Cargo.toml \
    && good "workspace forbids unsafe_code" || bad "Cargo.toml no longer forbids unsafe_code"
for t in Cargo.toml crates/*/Cargo.toml; do
    grep -A1 '^\[lints\]' "$t" | grep -q 'workspace = true' \
        || bad "$t does not inherit the workspace lints (and so not the unsafe ban)"
done
hits="$(grep -rnE 'allow\(\s*unsafe_code' src crates)"
[ -z "$hits" ] && good "no crate re-allows unsafe_code" || bad "unsafe_code re-allowed:"$'\n'"$hits"

# 4. Pixels are never retained — and so never committed.
hits="$(git ls-files 2>/dev/null | grep -iE '\.(png|jpe?g|ppm|pgm|bmp|webp|raw|rgba?)$')"
[ -z "$hits" ] && good "no image is tracked in git" || bad "images are tracked:"$'\n'"$hits"

# 5. muvor starts no broker of its own. uictld is uictl's system unit
#    (uictld@UID.socket, uictl M12): only it holds the `uictl` group that
#    /dev/uinput belongs to. muvor's old user unit could not open the device
#    any more, and each refused start deleted the system unit's socket file
#    (2026-12-01), so nothing could click until that socket was restarted.
hits="$(ls packaging/systemd/uictld* 2>/dev/null; grep -n 'uictld\.service' packaging/systemd/* 2>/dev/null)"
[ -z "$hits" ] && good "muvor ships no uictld unit and pulls none in" \
               || bad "packaging/ ships or pulls in a uictld unit:"$'\n'"$hits"

# 6. The daemon runs the root-owned binary. uictl binds the name `muvor` to
#    it (exe= in /etc/uictl/clients), and that binding is only as strong as
#    the file: a copy the user can write, like ~/.cargo/bin/muvor, can be
#    replaced by any process of theirs, which then claims the name.
hits="$(grep -n '^ExecStart=' packaging/systemd/muvor-daemon.service | grep -v '=/usr/local/bin/muvor daemon$')"
[ -z "$hits" ] && good "muvor-daemon.service runs /usr/local/bin/muvor" \
               || bad "muvor-daemon.service runs another binary:"$'\n'"$hits"

if [ "${1:-}" = "--live" ]; then
    pid="$(systemctl --user show -p MainPID --value muvor-daemon.service)"
    if [ -z "$pid" ] || [ "$pid" = 0 ]; then
        bad "muvor-daemon.service is not running"
    else
        # What the process actually holds, not what its source says.
        devs="$(ls -l /proc/"$pid"/fd 2>/dev/null | grep -E '/dev/(input|uinput)')"
        [ -z "$devs" ] && good "the running daemon (pid $pid) holds no input device" \
                       || bad "the running daemon holds an input device:"$'\n'"$devs"
        [ "$(stat -c %u /proc/"$pid")" != 0 ] && good "the daemon is not root" \
                                             || bad "the daemon runs as root"
        bin="$(readlink /proc/"$pid"/exe)"
        case "$bin" in *" (deleted)") bad "the daemon runs a binary that was replaced on disk — restart it" ;; esac
        if [ "$bin" = /usr/local/bin/muvor ] && [ "$(stat -c %u "$bin")" = 0 ] \
           && [ $(( 0$(stat -c %a "$bin") & 022 )) = 0 ]; then
            good "the daemon runs /usr/local/bin/muvor, root-owned, not group/world writable"
        else
            bad "the daemon runs $bin ($(stat -c '%U %a' "$bin" 2>/dev/null)), want root-owned /usr/local/bin/muvor"
        fi
    fi
    sock="${XDG_RUNTIME_DIR:-/tmp}/muvor.sock"
    if [ -S "$sock" ]; then
        mode="$(stat -c %a "$sock")"
        [ "$mode" = 600 ] && good "$sock is owner-only" || bad "$sock is mode $mode, not 600"
    else
        bad "no daemon socket at $sock"
    fi
    unit="uictld@$(id -u).service"
    last="$(journalctl -b -u "$unit" --no-pager -o cat 2>/dev/null \
            | grep "client 'muvor' registered" | tail -1)"
    case "$last" in
        *"keys=none"*) good "uictld registered muvor with no key injection" ;;
        "") bad "uictld's journal ($unit, this boot) has no registration of muvor" ;;
        *) bad "uictld's last registration of muvor: $last" ;;
    esac
fi

exit $fail
