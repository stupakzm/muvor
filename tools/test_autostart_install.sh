#!/usr/bin/env bash
# test_autostart_install — the daemon is started now only where the running
# shell has the extension; otherwise it waits for the next login.
#
# On a new install GNOME has not seen the extension yet, so a daemon started
# at once could only report a dead hotkey, and errscan filed that as an open
# fault. systemctl and busctl are stubs and HOME is scratch.
set -uo pipefail
cd "$(dirname "$0")/.."

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
fail=0
bad() { echo "FAIL  $*"; fail=1; }

# install CASE BUSCTL_EXIT: run it where busctl finds org.muvor.Shell or not.
install_with() {
    M="$tmp/$1"; mkdir -p "$M/bin" "$M/home"; : > "$M/log"
    cat > "$M/bin/systemctl" <<S
#!/bin/sh
echo "systemctl \$*" >> "$M/log"
case "\$1" in is-enabled) echo enabled ;; esac
S
    printf '#!/bin/sh\n[ "$*" = "--user status org.muvor.Shell" ] && exit %s\nexit 9\n' "$2" > "$M/bin/busctl"
    chmod +x "$M"/bin/*
    env -i PATH="$M/bin:/usr/bin:/bin" HOME="$M/home" MUVOR_BIN=/bin/true \
        bash tools/autostart-install.sh > "$M/out" 2>&1 || bad "$1: exit $?: $(cat "$M/out")"
}
started() { grep -qE '^systemctl --user (enable --now|start|restart).*muvor-daemon' "$M/log"; }

install_with new-install 1
started && bad "new-install: the daemon was started in a session without the extension"
grep -qE '^systemctl --user enable .*muvor-daemon' "$M/log" || bad "new-install: the daemon is not enabled for the next login"
grep -qE '^systemctl --user enable --now muvor-errscan.timer' "$M/log" || bad "new-install: the errscan timer was not started"
grep -q 'next login' "$M/out" || bad "new-install: it does not say the daemon waits for the next login"

install_with extension-loaded 0
started || bad "extension-loaded: the daemon was not started"

[ "$fail" = 0 ] && echo "ok    the daemon starts only where the extension can answer"
exit $fail
