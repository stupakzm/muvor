#!/usr/bin/env bash
# Install omnid (OmniParser's detector for the `detector-only` trial) as a
# user unit, muvor-omni.service, and turn the trial on or off.
#
#   bash tools/omni-install.sh          install/refresh and start; trial ON
#   bash tools/omni-install.sh --off    trial OFF (the tree is back); unit stays
#   bash tools/omni-install.sh --remove stop and remove the unit; trial OFF
#
# Everything lives in ~/.local/share/muvor/omni, never in the repo: the
# weights are AGPL (personal use only) and the unit must not point at the
# repo's drive, which is unmounted at some logins (autostart-install.sh).
set -euo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
HOME_DIR=$HOME/.local/share/muvor/omni
VENV=${OMNI_VENV:-$HOME_DIR/venv}
UNIT=$HOME/.config/systemd/user/muvor-omni.service
MARKER=$HOME/.local/state/muvor/detector-only

case "${1:-}" in
--off)
    rm -f "$MARKER"
    echo "detector-only OFF: hints use the tree again"
    exit 0
    ;;
--remove)
    rm -f "$MARKER"
    systemctl --user disable --now muvor-omni.service 2>/dev/null || true
    rm -f "$UNIT"
    systemctl --user daemon-reload
    echo "removed muvor-omni.service; $HOME_DIR left in place"
    exit 0
    ;;
"") ;;
*)
    echo "usage: $0 [--off|--remove]" >&2
    exit 2
    ;;
esac

mkdir -p "$HOME_DIR/icon_detect" "$(dirname "$UNIT")" "$(dirname "$MARKER")"
if [ ! -x "$VENV/bin/python" ]; then
    echo "creating $VENV (PyTorch with CUDA + ultralytics, ~5 GB)"
    python3 -m venv "$VENV"
    "$VENV/bin/pip" install -q torch torchvision --index-url https://download.pytorch.org/whl/cu124
    "$VENV/bin/pip" install -q ultralytics huggingface_hub
fi
if [ ! -f "$HOME_DIR/icon_detect/model.pt" ]; then
    echo "downloading OmniParser v2 icon_detect (AGPL, ~40 MB)"
    "$VENV/bin/python" -c "
from huggingface_hub import hf_hub_download
hf_hub_download('microsoft/OmniParser-v2.0', 'icon_detect/model.pt', local_dir='$HOME_DIR')"
fi
install -m 0644 "$REPO/tools/omnid.py" "$HOME_DIR/omnid.py"

cat >"$UNIT" <<EOF
[Unit]
Description=muvor omnid (OmniParser detector for the detector-only trial; AGPL weights, personal use)
PartOf=graphical-session.target
After=graphical-session.target
OnFailure=muvor-errscan.service

[Service]
Type=simple
ExecStart=$VENV/bin/python -B $HOME_DIR/omnid.py $HOME_DIR/icon_detect/model.pt
Restart=on-failure
RestartSec=5
StandardOutput=append:%S/muvor/omnid.log
StandardError=append:%S/muvor/omnid.log

[Install]
WantedBy=graphical-session.target
EOF
systemctl --user daemon-reload
systemctl --user enable muvor-omni.service >/dev/null
systemctl --user restart muvor-omni.service
touch "$MARKER"

sock=$XDG_RUNTIME_DIR/muvor-omni.sock
for _ in $(seq 60); do
    [ -S "$sock" ] && break
    sleep 0.5
done
[ -S "$sock" ] || {
    echo "omnid did not come up; see ~/.local/state/muvor/omnid.log" >&2
    exit 1
}
echo "omnid up at $sock; detector-only ON (bash $0 --off to go back)"
