#!/usr/bin/env bash
# Put muvor's own detector in place for the daemon to run in-process
# (plan.md §13.3 phase 3.2), and turn `detector-only` on.
#
#   bash tools/owndet-install.sh CHECKPOINT CONFIG
#   bash tools/owndet-install.sh --off     detector-only OFF; files stay
#
# Into ~/.local/share/muvor/owndet: model.onnx (tools/detexport.py's export
# of CHECKPOINT at CONFIG's input size) and ort/, ONNX Runtime 1.22 with its
# CUDA provider. Both come from D-FINE's venv (tools/dettrain.sh makes it),
# which also holds the only CUDA 12 / cuDNN 9 libraries on this machine, so
# the daemon gets a drop-in setting LD_LIBRARY_PATH to them: a process can't
# widen its own library path once started, and the provider loads them by name.
set -euo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
MARKER=$HOME/.local/state/muvor/detector-only
if [ "${1:-}" = --off ]; then
    rm -f "$MARKER"
    echo "detector-only OFF: hints use the tree again"
    exit 0
fi
CKPT=${1:?usage: $0 CHECKPOINT CONFIG | --off}
CONFIG=${2:?usage: $0 CHECKPOINT CONFIG | --off}

DFINE=$HOME/.local/share/muvor/dfine
PY=$DFINE/venv/bin/python
OWN=$HOME/.local/share/muvor/owndet
DROPIN=$HOME/.config/systemd/user/muvor-daemon.service.d/owndet.conf
[ -x "$PY" ] || { echo "no D-FINE venv at $DFINE; run tools/dettrain.sh once" >&2; exit 1; }
SITE=$("$PY" -c 'import sysconfig; print(sysconfig.get_paths()["purelib"])')
"$PY" -c 'import onnxruntime as o; assert o.__version__ == "1.22.0", o.__version__' || {
    echo "need onnxruntime-gpu 1.22.0 (CUDA 12) in $DFINE/venv:" >&2
    echo "  $DFINE/venv/bin/pip install onnx onnxruntime-gpu==1.22.0" >&2
    exit 1
}

mkdir -p "$OWN" "$(dirname "$DROPIN")" "$(dirname "$MARKER")"
# Export beside the old model and swap, so a failed export leaves it working.
"$PY" -B "$REPO/tools/detexport.py" "$CKPT" "$OWN/model.onnx.new" --config "$CONFIG"
mv "$OWN/model.onnx.new" "$OWN/model.onnx"
ln -sfn "$SITE/onnxruntime/capi" "$OWN/ort"

libs=$(ls -d "$SITE"/nvidia/*/lib | paste -sd:)
cat >"$DROPIN" <<EOF
# Written by tools/owndet-install.sh: the CUDA 12 libraries the in-process
# detector's ONNX Runtime provider loads by name.
[Service]
Environment=LD_LIBRARY_PATH=$libs
EOF
systemctl --user daemon-reload
systemctl --user restart muvor-daemon.service
touch "$MARKER"
echo "owndet: $OWN/model.onnx from $CKPT; daemon restarted; detector-only ON"
echo "  check: muvor owndet <png dir> <out dir> needs the same LD_LIBRARY_PATH:"
echo "  LD_LIBRARY_PATH=$libs"
