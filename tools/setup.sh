#!/usr/bin/env bash
# setup — everything between a clone and a working click, in one command.
#
#   bash tools/setup.sh             check, install, configure (asks for sudo)
#   bash tools/setup.sh --dry-run   print what it would do, change nothing
#
# Safe to run again: a step whose result is already there is skipped, except
# muvor's own files, which are refreshed. It never installs distro packages
# and never edits a line of yours in uictl's client registry; it says what is
# missing and stops, before it has changed anything.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UUID=muvor@muvor.local
CLIENTS="${UICTL_CLIENTS:-/etc/uictl/clients}"
CLIENT_LINE='muvor interactive exe=/usr/local/bin/muvor'
SOCKET="uictld@$(id -u).socket"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

DRY=
case "${1:-}" in
    "") ;;
    --dry-run) DRY=1 ;;
    *) echo "usage: $0 [--dry-run]" >&2; exit 2 ;;
esac

step() { echo; echo "== $*"; }
run()  { echo "+ $*"; [ -n "$DRY" ] || "$@"; }

# --- 1. what this script cannot fix, all of it at once ----------------------
step "checking this machine"
missing=()
need() { command -v "$1" >/dev/null || missing+=("$1${2:+ ($2)}"); }
need cargo "Rust 1.85 or newer: https://rustup.rs"
need cc
need make
need clang
need pkg-config
need git
need sudo
need glib-compile-schemas
need gsettings
need gnome-shell
if command -v pkg-config >/dev/null; then
    pkg-config --exists libpipewire-0.3 libspa-0.2 || missing+=("libpipewire-0.3 and libspa-0.2 headers")
fi
if command -v gnome-shell >/dev/null; then
    major="$(gnome-shell --version | grep -oE '[0-9]+' | head -1)"
    grep -q "\"$major\"" "$REPO/extension/metadata.json" \
        || missing+=("a GNOME Shell the extension supports (this is $major)")
fi
[ "${XDG_SESSION_TYPE:-}" = wayland ] \
    || missing+=("a Wayland session (XDG_SESSION_TYPE is '${XDG_SESSION_TYPE:-unset}')")

# A line for muvor that is not the one it needs is the user's to change:
# without `interactive` every hint dies after a second, and with another
# exe= uictld refuses the name.
have="$(grep -E '^muvor[[:space:]]' "$CLIENTS" 2>/dev/null || true)"
if [ -n "$have" ] && [ "$(echo $have)" != "$CLIENT_LINE" ]; then
    missing+=("in $CLIENTS, the line '$CLIENT_LINE' instead of '$have'")
fi

if [ "${#missing[@]}" -gt 0 ]; then
    echo "not ready. Missing:" >&2
    printf '  - %s\n' "${missing[@]}" >&2
    echo "Package names per distro: README, \"Packages\". Nothing was changed." >&2
    exit 1
fi
echo "ok"

# --- 2. uictl, the only thing that may move the pointer ---------------------
step "uictl"
if systemctl cat 'uictld@.socket' >/dev/null 2>&1; then
    echo "already installed"
else
    # The revision CI tests the wire format against.
    rev="$(cat "$REPO/packaging/uictl-rev")"
    src="${XDG_CACHE_HOME:-$HOME/.cache}/muvor/uictl"
    [ -d "$src/.git" ] || run git clone https://github.com/stupakzm/uictl "$src"
    run git -C "$src" fetch origin
    run git -C "$src" checkout --detach "$rev"
    run make -C "$src"
    run sudo make -C "$src" install
fi

if [ -n "$have" ]; then
    echo "muvor is already in $CLIENTS"
else
    echo "+ add to $CLIENTS: $CLIENT_LINE"
    if [ -z "$DRY" ]; then
        # A leading newline, in case the file does not end in one.
        printf '\n%s\n' "$CLIENT_LINE" | sudo tee -a "$CLIENTS" >/dev/null
        sudo chmod 0644 "$CLIENTS"
        # A running broker read the registry when it started.
        sudo systemctl try-restart "uictld@$(id -u).service"
    fi
fi
# Until the module loads, /dev/uinput is a placeholder that uictl's udev rule
# cannot reach: it stays root's, and the broker is refused until a reboot.
run sudo modprobe uinput
run sudo systemctl enable --now "$SOCKET"

# --- 3. muvor ---------------------------------------------------------------
step "the muvor binary"
run bash "$REPO/tools/install-bin.sh"

step "the GNOME Shell extension"
run sh "$REPO/extension/install.sh"
# Not `gnome-extensions enable`: the running shell has not seen a newly
# copied extension and refuses to enable it. The setting is what the next
# login reads.
enabled="$(gsettings get org.gnome.shell enabled-extensions)"
case "$enabled" in
    *"'$UUID'"*) echo "already enabled" ;;
    "@as []"|"[]") run gsettings set org.gnome.shell enabled-extensions "['$UUID']" ;;
    *) run gsettings set org.gnome.shell enabled-extensions "${enabled%]}, '$UUID']" ;;
esac

step "starting at login"
run bash "$REPO/tools/autostart-install.sh"
run install -D -m 0644 "$REPO/packaging/muvor.desktop" "$APPS/muvor.desktop"

# --- 4. what is left for a person -------------------------------------------
step "${DRY:+dry run, nothing was changed. After a real run }log out and back in"
echo "GNOME Shell reads extensions only at login. Then press Alt+; over any"
echo "window and type a label. If nothing appears: muvor check"
if [ "$(gsettings get org.gnome.shell disable-user-extensions)" = true ]; then
    echo
    echo "note: GNOME's switch for all user extensions is off; muvor needs it on:"
    echo "      gsettings set org.gnome.shell disable-user-extensions false"
fi
if id -nG | grep -qw input; then
    echo
    echo "note: you are in the 'input' group, so any program you run can read your"
    echo "      keyboard. muvor does not need it: sudo gpasswd -d $(id -un) input"
fi
