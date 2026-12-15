#!/usr/bin/env bash
# test_setup — tools/setup.sh on a machine that has nothing, one that has
# everything, and one that is not ready.
#
# Every command that could change the machine is a stub that logs its
# arguments, and HOME and uictl's registry are scratch, so this is safe on a
# live desktop and needs neither root nor GNOME.
set -uo pipefail
cd "$(dirname "$0")/.."

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
fail=0
bad() { echo "FAIL  $*"; fail=1; }
LINE='muvor interactive exe=/usr/local/bin/muvor'

# fresh CASE: a new scratch machine. `uictl` in it means uictl is installed.
fresh() {
    M="$tmp/$1"; mkdir -p "$M/bin" "$M/home" "$M/etc"; : > "$M/log"
    for c in cargo cc make clang git install glib-compile-schemas; do
        printf '#!/bin/sh\necho "%s $*" >> "%s/log"\n' "$c" "$M" > "$M/bin/$c"
    done
    printf '#!/bin/sh\nexit 0\n' > "$M/bin/pkg-config"
    printf '#!/bin/sh\necho "GNOME Shell ${SHELL_MAJOR:-48}.7"\n' > "$M/bin/gnome-shell"
    # sudo runs tee (the registry is scratch) and only logs the rest.
    printf '#!/bin/sh\necho "sudo $*" >> "%s/log"\n[ "$1" = tee ] && exec "$@"\nexit 0\n' "$M" > "$M/bin/sudo"
    cat > "$M/bin/systemctl" <<S
#!/bin/sh
echo "systemctl \$*" >> "$M/log"
case "\$*" in
    "cat uictld@.socket") [ -e "$M/uictl" ] ;;
    "--user cat"*) [ -e "$M/unit" ] ;;
    "--user is-active"*) [ -e "$M/active" ] ;;
    "is-enabled"*) echo enabled ;;
esac
S
    cat > "$M/bin/gsettings" <<S
#!/bin/sh
case "\$*" in
    "get org.gnome.shell enabled-extensions") cat "$M/enabled" ;;
    get*) echo false ;;
    *) echo "gsettings \$*" >> "$M/log" ;;
esac
S
    echo "@as []" > "$M/enabled"
    # autostart-install.sh looks for the installed binary itself; here it is
    # only checked that setup calls it, by a bash that logs scripts of ours.
    cat > "$M/bin/bash" <<S
#!/bin/sh
case "\$1" in */tools/autostart-install.sh) echo "autostart" >> "$M/log"; exit 0 ;; esac
exec /bin/bash "\$@"
S
    chmod +x "$M"/bin/*
}
setup() {
    env -i PATH="$M/bin:/usr/bin:/bin" HOME="$M/home" XDG_SESSION_TYPE="${SESSION:-wayland}" \
        SHELL_MAJOR="${SHELL_MAJOR:-48}" UICTL_CLIENTS="$M/etc/clients" \
        tools/setup.sh "$@" > "$M/out" 2>&1
}
logged() { grep -qF -- "$1" "$M/log" || bad "$CASE: expected '$1' in:"$'\n'"$(cat "$M/log" "$M/out")"; }
never()  { ! grep -qF -- "$1" "$M/log" || bad "$CASE: '$1' must not run"; }

# README names these as bare commands, so a clone must get them executable.
# git's mode is what a clone gets; the working tree's can differ from it.
for f in $(grep -oE '(tools|extension)/[a-z-]+\.sh' README.md | sort -u); do
    case "$(git ls-files -s -- "$f")" in
        100755*) ;;
        *) bad "README runs $f, which git does not track as executable" ;;
    esac
done

CASE=nothing-installed; fresh "$CASE"
setup || bad "$CASE: exit $?"$'\n'"$(cat "$M/out")"
logged "git -C $M/home/.cache/muvor/uictl checkout --detach $(cat packaging/uictl-rev)"
logged "sudo make -C $M/home/.cache/muvor/uictl install"
logged "sudo systemctl enable --now uictld@$(id -u).socket"
# Loaded after uictl's udev rule is in place, before the broker can start.
order="$(grep -nE 'uictl install$|^sudo modprobe uinput$|enable --now uictld' "$M/log" | sed -E 's/^[0-9]+:sudo ([a-z]+).*/\1/' | xargs)"
[ "$order" = "make modprobe systemctl" ] || bad "$CASE: uinput not loaded between uictl and its socket: '$order'"
logged "target/release/muvor /usr/local/bin/muvor"
logged "gsettings set org.gnome.shell enabled-extensions ['muvor@muvor.local']"
logged "autostart"
logged "applications/muvor.desktop"
# No unit yet: restarting it would fail and stop the install half way.
never "systemctl --user restart"
grep -qxF "$LINE" "$M/etc/clients" || bad "$CASE: the registry has no muvor line"

# setup run twice before the first relogin: the daemon is installed and waits
# for that login. `restart` would start it where it can only report a fault.
CASE=waiting-for-login; fresh "$CASE"; touch "$M/uictl" "$M/unit"
setup || bad "$CASE: exit $?"$'\n'"$(cat "$M/out")"
never "systemctl --user restart"

CASE=all-installed; fresh "$CASE"; touch "$M/uictl" "$M/unit" "$M/active"
printf 'uictl standard\n%s\n' "$LINE" > "$M/etc/clients"; cp "$M/etc/clients" "$M/before"
echo "['a@b', 'muvor@muvor.local']" > "$M/enabled"
setup || bad "$CASE: exit $?"$'\n'"$(cat "$M/out")"
cmp -s "$M/before" "$M/etc/clients" || bad "$CASE: the registry changed"
never "git "; never "gsettings set"
logged "systemctl --user restart muvor-daemon.service"

CASE=other-extensions; fresh "$CASE"; touch "$M/uictl"
echo "['a@b']" > "$M/enabled"
setup || bad "$CASE: exit $?"
logged "enabled-extensions ['a@b', 'muvor@muvor.local']"

CASE=dry-run; fresh "$CASE"
setup --dry-run || bad "$CASE: exit $?"
[ -e "$M/etc/clients" ] && bad "$CASE: wrote the registry"
[ -z "$(ls -A "$M/home")" ] || bad "$CASE: wrote into HOME"
for c in sudo git make cargo install "gsettings set" autostart; do never "$c "; done

# Not ready: every reason named, nothing changed.
refused() {
    setup && bad "$CASE: went ahead"
    grep -qF -- "$1" "$M/out" || bad "$CASE: did not say '$1':"$'\n'"$(cat "$M/out")"
    never "sudo"; never "cargo"; never "git"
}
CASE=wrong-registry-line; fresh "$CASE"; echo "muvor untrusted" > "$M/etc/clients"
refused "instead of 'muvor untrusted'"
CASE=x11; fresh "$CASE"; SESSION=x11 refused "a Wayland session"
CASE=old-gnome; fresh "$CASE"; SHELL_MAJOR=44 refused "this is 44"

[ "$fail" = 0 ] && echo "ok    setup.sh: fresh, repeated, dry-run and refused"
exit $fail
