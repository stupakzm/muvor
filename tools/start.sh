#!/usr/bin/env bash
# start — the first thing to run in a session: units, checks, errscan.
#
#   bash tools/start.sh
#
# This is idempotent and starts nothing that is already running.

set -uo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/muvor"
EXT="$HOME/.local/share/gnome-shell/extensions/muvor@muvor.local"

say() { printf '%-14s %s\n' "$1" "$2"; }

# Measure the release binary only: /usr/local/bin/muvor via
# tools/install-bin.sh. target/debug costs 3-7x more and every number taken
# there is fiction (plan.md M5, "the trap"). It is also the only path uictl
# accepts the name `muvor` from (exe= binding), so a copy earlier on PATH,
# like a `cargo install` in ~/.cargo/bin, gets every CLI click refused.
if [ "$(command -v muvor)" != /usr/local/bin/muvor ]; then
    echo "muvor on PATH is '$(command -v muvor)', not /usr/local/bin/muvor."
    echo "Run: bash '$REPO/tools/install-bin.sh'   (and 'cargo uninstall muvor' if it is in ~/.cargo/bin)"
    exit 1
fi

gnome-extensions info muvor@muvor.local >/dev/null 2>&1 || {
    echo "The extension is not loaded in THIS session. Nothing below can work."
    echo "Check: gsettings get org.gnome.shell disable-user-extensions"
    exit 1
}

# ---- the two things that used to die with every session -------------------
# muvor-daemon is a systemd user unit (tools/autostart-install.sh). uictld is
# uictl's system unit uictld@UID.socket (uictl M12), which this script does
# not manage: it only says whether the socket is up. This block is the
# backstop, and it is also what makes the script work on a session where the
# user unit was never installed.
UICTLD="uictld@$(id -u).socket"
say "uictld" "$UICTLD $(systemctl is-active "$UICTLD")"
if [ -f "$HOME/.config/systemd/user/uictld.service" ]; then
    say "units" "muvor's old uictld.service is still installed — run tools/autostart-install.sh"
fi
if [ -f "$HOME/.config/systemd/user/muvor-daemon.service" ]; then
    systemctl --user start muvor-daemon.service 2>/dev/null
    say "autostart" "systemd user unit — $(systemctl --user is-active muvor-daemon.service)"
    # Keep the installed errscan copy in step with the repo (see
    # autostart-install.sh on why it is a copy).
    if ! cmp -s "$REPO/tools/errscan.sh" "$HOME/.local/bin/muvor-errscan"; then
        install -m 0755 "$REPO/tools/errscan.sh" "$HOME/.local/bin/muvor-errscan"
        say "errscan" "installed copy was stale — re-synced from the repo"
    fi
    if [ "$(cat "$STATE/repo" 2>/dev/null)" != "$REPO" ]; then
        mkdir -p "$STATE"
        printf '%s\n' "$REPO" > "$STATE/repo"
        say "errscan" "recorded the repo path for the installed copy"
    fi
    # The units are COPIES, so a fix in packaging/ that was never re-installed
    # keeps firing at every login — and errscan cannot report it, because a
    # fingerprint recorded as fixed is never recorded again. That is exactly
    # how a `Documentation=` line with a `%20` in it survived from 2026-08-24
    # to 2026-08-25. systemd will say so on demand; ask it.
    UNITWARN=$(systemd-analyze --user verify \
        "$HOME/.config/systemd/user/muvor-daemon.service" 2>&1)
    if [ -n "$UNITWARN" ]; then
        say "units" "systemd COMPLAINS — re-run tools/autostart-install.sh:"
        printf '%s\n' "$UNITWARN" | sed 's/^/               /'
    fi
    if ! cmp -s "$REPO/packaging/systemd/muvor-daemon.service" \
                "$HOME/.config/systemd/user/muvor-daemon.service"; then
        say "units" "muvor-daemon.service on disk differs from packaging/ — run tools/autostart-install.sh"
    fi
else
    say "autostart" "NOT INSTALLED — run: bash tools/autostart-install.sh"
    mkdir -p "$STATE"
    pgrep -f -x "muvor daemon" >/dev/null || { nohup muvor daemon >>"$STATE/muvord.log" 2>&1 & sleep 2; }
fi

# ---- a11y announce, a backstop since M5s-d --------------------------------
# With this false, applications emit NO AT-SPI events at all, the mirror is
# never warmed, and browsers expose no tree (§4.7a). The daemon claims it at
# startup and restores it on exit; this matters when the daemon is not up.
A11Y=$(gdbus call --session -d org.a11y.Bus -o /org/a11y/bus \
        -m org.freedesktop.DBus.Properties.Get org.a11y.Status IsEnabled 2>/dev/null)
case "$A11Y" in
    *true*) say "a11y announce" "enabled — apps will emit events" ;;
    *)
        say "a11y announce" "DISABLED — turning it on, or nothing below is warmed"
        gdbus call --session -d org.a11y.Bus -o /org/a11y/bus \
            -m org.freedesktop.DBus.Properties.Set org.a11y.Status IsEnabled "<true>" >/dev/null
        ;;
esac

muvor check >/dev/null 2>&1 || {
    echo
    echo "uictl is not answering. Look at"
    echo "  systemctl status $UICTLD uictld@$(id -u).service"
    echo "  journalctl -b -u uictld@$(id -u).service"
}

# ---- the hotkey nobody else may hold --------------------------------------
# A duplicate accelerator grab fails SILENTLY (§5.2a), so ask gsettings rather
# than pressing keys and guessing.
ACCEL=$(dconf read /org/gnome/shell/extensions/muvor/hint 2>/dev/null)
ACCEL=${ACCEL:-"['<Alt>semicolon']"}
say "hotkey" "$ACCEL"
BARE=$(printf '%s' "$ACCEL" | sed "s/.*'\(.*\)'.*/\1/")
OTHERS=$(gsettings list-recursively 2>/dev/null | grep -F "'$BARE'" | grep -v 'shell.extensions.muvor' || true)
if [ -n "$OTHERS" ]; then
    say "" "CONTESTED — a duplicate grab is silent (§5.2a):"
    printf '%s\n' "$OTHERS" | sed 's/^/               /'
else
    say "" "uncontested"
fi

# ---- running vs on disk: the check that keeps costing a test cycle --------
LIVE=$(gdbus call --session -d org.muvor.Shell -o /org/muvor/Shell \
        -m org.freedesktop.DBus.Properties.Get org.muvor.Shell Version 2>/dev/null \
        | sed "s/.*'\(.*\)'.*/\1/")
DISK=$(python3 -c "import json;print(json.load(open('$EXT/metadata.json'))['version'])" 2>/dev/null)
say "shell half" "running ${LIVE:-unreachable}, on disk ${DISK:-?}"
if [ -n "$LIVE" ] && [ -n "$DISK" ] && [ "$LIVE" != "$DISK" ]; then
    cat <<BANNER

  ############################################################
  #  STOP. The extension on disk is NOT the one running.     #
  #  GNOME 48 scans extensions once at startup and never     #
  #  rescans, and Wayland has no Alt+F2 r. LOG OUT AND BACK  #
  #  IN before testing anything in the JS half, or you are   #
  #  testing the old code and will not be told.              #
  ############################################################

BANNER
fi

echo
echo "muvor status:"
muvor status 2>&1 | sed 's/^/  /'

# ---- errors, which are read before any new work ---------------------------
echo
bash "$REPO/tools/errscan.sh" 2>&1 | sed 's/^/  /'
OPEN=$(awk '/^## Open/{f=1;next} /^## /{f=0} f && /^### open/{n++} END{print n+0}' "$REPO/ERRORS.md" 2>/dev/null)
if [ "${OPEN:-0}" -gt 0 ]; then
    echo
    echo "  $OPEN OPEN ERROR(S) in ERRORS.md. Read them and fix them before new work."
fi
