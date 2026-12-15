#!/usr/bin/env bash
# install-bin — build muvor and install it root-owned at /usr/local/bin/muvor.
#
#   bash tools/install-bin.sh
#
# Root-owned because uictl binds the client name `muvor` to this path
# (`exe=` in /etc/uictl/clients): uictld accepts that name only from a
# process whose /proc/<pid>/exe is this file. A file the user can write,
# like `cargo install`'s ~/.cargo/bin/muvor, can be replaced by any process
# of theirs, which then claims the name. Asks for sudo once.
set -euo pipefail
cd "$(dirname "$0")/.."

cargo build --release
sudo install -o root -g root -m 0755 target/release/muvor /usr/local/bin/muvor
# The running daemon holds the old binary until restarted (CLAUDE.md).
# One that is not running stays so: on a new install it waits for the login
# that loads the extension (autostart-install.sh).
if systemctl --user is-active --quiet muvor-daemon.service; then
    systemctl --user restart muvor-daemon.service
fi
if [ -e "$HOME/.cargo/bin/muvor" ]; then
    echo "note: ~/.cargo/bin/muvor comes first on PATH and uictl refuses it;"
    echo "      remove it with: cargo uninstall muvor"
fi
echo "installed /usr/local/bin/muvor"
