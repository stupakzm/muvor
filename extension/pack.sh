#!/bin/sh
# Bundle the extension as a zip `gnome-extensions install` accepts.
#
#   sh extension/pack.sh [OUT_DIR]     default: target/
set -eu
SRC=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
OUT=${1:-"$SRC/../target"}
mkdir -p "$OUT"
gnome-extensions pack --force --out-dir="$OUT" \
    --schema=schemas/org.gnome.shell.extensions.muvor.gschema.xml "$SRC"
echo "$OUT/muvor@muvor.local.shell-extension.zip"
