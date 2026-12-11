#!/usr/bin/env bash
# Train the own detector (plan.md §13.3 phase 2): D-FINE-S, or -M for a
# muvor_m* config, one class (two for muvor_s960t), from
# COCO-only weights — never the Objects365 ones (§13.5).
#
#   [CONFIG=muvor_s960] bash tools/dettrain.sh [COCO_DIR] [extra train.py args...]
#
# `-r CHECKPOINT` among the extra args resumes a run instead of starting from
# the COCO weights: D-FINE refuses -t and -r together.
#
# COCO_DIR is detcoco.py's output (default ~/tmp/muvor-train/coco). D-FINE
# lives outside the repo, like render/ and omni/: ~/.local/share/muvor/dfine,
# with its own venv. Output: that checkout's output/muvor_s/.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
dfine=${DFINE:-$HOME/.local/share/muvor/dfine}
coco=${1:-$HOME/tmp/muvor-train/coco}
shift || true
if [ ! -x "$dfine/venv/bin/python" ]; then
    [ -d "$dfine" ] || git clone https://github.com/Peterande/D-FINE.git "$dfine"
    python3 -m venv "$dfine/venv"
    "$dfine/venv/bin/pip" install --index-url https://download.pytorch.org/whl/cu124 \
        torch torchvision
    # faster-coco-eval 1.8 builds its dataset on pycocotools' COCO, which has no
    # getAnns: evaluation dies after the first epoch. matplotlib is imported
    # by D-FINE's validator and missing from its requirements.
    "$dfine/venv/bin/pip" install -r "$dfine/requirements.txt" \
        "faster-coco-eval==1.6.7" matplotlib
fi
config=${CONFIG:-muvor_s}
# The COCO weights must be the config's model size: S's into M fails to load.
case $config in muvor_m*) size=m ;; *) size=s ;; esac
weights=$dfine/weights/dfine_${size}_coco.pth
if [ ! -f "$weights" ]; then
    mkdir -p "$dfine/weights"
    curl -fL -o "$weights.part" \
        https://github.com/Peterande/storage/releases/download/dfinev1.0/dfine_${size}_coco.pth
    mv "$weights.part" "$weights"
fi
for y in "$here"/dfine/*.yml; do
    sed "s|COCO_DIR|$coco|" "$y" >"$dfine/configs/dfine/custom/$(basename "$y")"
done
start=(-t "$weights")
for a in "$@"; do [ "$a" = -r ] && start=(); done
cd "$dfine"
exec venv/bin/python train.py -c configs/dfine/custom/$config.yml \
    "${start[@]}" --use-amp --seed 0 "$@"
