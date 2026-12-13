#!/usr/bin/env python3
"""detcoco: labelled screens -> COCO json for training the own detector (plan.md §13).

    detcoco.py OUT_DIR SRC_DIR [SRC_DIR ...] [--val-pct 10] [--min-boxes 3]

Each SRC_DIR holds `<name>.png` + `<name>.truth` (detscore's format). Writes
OUT_DIR/train.json and OUT_DIR/val.json, one class (`target`, id 0), image
paths absolute so no images are copied.

**The split is by site, never by screen**: the three shots of one URL, or two
URLs of one site, are near-duplicates, and a val split that shares them with
train measures memory. A web shot is named `<host>-<8 hex>-<size>[s]`
(webrender), so its site is the host; any other name is an app, its own site.
The site's hash picks its side, so adding screens never moves a site.

OUT_DIR/val/ links each validation screen's `.png` and `.truth`, so
detpredict.py and `detscore.py score` run on it as on any screen directory:
MIN_CONF is chosen there, never on the held-out set (§13.3).

Shots with fewer than `--min-boxes` boxes are dropped and counted: the Tranco
run renders dead and infra domains as near-blank pages, which would train
"nothing here" on pages that merely failed.

With `--text`, a `<name>.text` beside the `.truth` (webrender since §13.7 A1)
adds its lines as class `text` (id 1): text no click is meant for, named rather than left
as background. A `<name>.ignore` lists pixels the DOM cannot label (canvas,
video); a shot they cover more than `--max-ignore` of is dropped, since
D-FINE has no ignore flag. They are rare (2 of the first 93 web5 shots), so
a dropped shot costs less than a copy of every image with them blanked.

`--repeat-small N` lists a train shot N times when it has a target whose
longer side is <= 16 px (detscore's smallest size bucket): checkboxes and
radios are 0.5 a shot, and s960g learned to be unsure of them (plan.md
PHASE 5). D-FINE has no per-box weight, so the shot is what repeats. Val
is never repeated.
"""

import argparse
import hashlib
import json
import os
import struct
import sys

from detscore import bucket, read_boxes, site  # noqa: F401  (site: detcoco.site in tests)


def is_val(s, pct):
    return int(hashlib.sha1(s.encode()).hexdigest(), 16) % 100 < pct


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"{path}: not a PNG")
    return struct.unpack(">II", head[16:24])


def beside(src, name, ext):
    """The boxes of `<name><ext>` in `src`, or none if there is no such file."""
    path = os.path.join(src, name + ext)
    return read_boxes(path, 4) if os.path.exists(path) else []


def convert(srcs, val_pct, min_boxes, max_ignore=0.1, text=False, repeat_small=1):
    sets = {"train": [], "val": []}
    dropped = ignored = 0
    for src in srcs:
        for fn in sorted(os.listdir(src)):
            if not fn.endswith(".truth"):
                continue
            name = fn[: -len(".truth")]
            png = os.path.abspath(os.path.join(src, name + ".png"))
            boxes = read_boxes(os.path.join(src, fn), 4)
            if len(boxes) < min_boxes:
                dropped += 1
                continue
            w, h = png_size(png)
            if sum(bw * bh for _x, _y, bw, bh in beside(src, name, ".ignore")) > max_ignore * w * h:
                ignored += 1
                continue
            s = site(name)
            # Off for a one-class model: s960t's text class taught that a
            # paragraph is not a target, and triple-click needs it (12-12).
            labelled = [(b, 0) for b in boxes] + ([(b, 1) for b in beside(src, name, ".text")] if text else [])
            if is_val(s, val_pct):
                sets["val"].append((png, w, h, labelled, s))
                continue
            small = any(bucket(bw, bh) == "<=16" for _x, _y, bw, bh in boxes)
            sets["train"].extend([(png, w, h, labelled, s)] * (repeat_small if small else 1))
    out = {}
    for split, shots in sets.items():
        images, anns = [], []
        for png, w, h, labelled, s in shots:
            iid = len(images)
            images.append({"id": iid, "file_name": png, "width": w, "height": h, "site": s})
            for (x, y, bw, bh), cat in labelled:
                anns.append({"id": len(anns), "image_id": iid, "category_id": cat,
                             "bbox": [x, y, bw, bh], "area": bw * bh, "iscrowd": 0})
        out[split] = {"images": images, "annotations": anns,
                      "categories": [{"id": 0, "name": "target"}, {"id": 1, "name": "text"}]}
    return out, dropped, ignored


def link_split(dirname, coco):
    """A screen directory of symlinks to one split's `.png` and `.truth`."""
    if os.path.isdir(dirname):
        for f in os.listdir(dirname):
            os.unlink(os.path.join(dirname, f))
    os.makedirs(dirname, exist_ok=True)
    for img in coco["images"]:
        png = img["file_name"]
        base = os.path.basename(png)[: -len(".png")]
        for src, ext in ((png, ".png"), (png[: -len(".png")] + ".truth", ".truth")):
            os.symlink(src, os.path.join(dirname, base + ext))


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("src", nargs="+")
    ap.add_argument("--val-pct", type=int, default=10)
    ap.add_argument("--min-boxes", type=int, default=3)
    ap.add_argument("--max-ignore", type=float, default=0.1)
    ap.add_argument("--text", action="store_true", help="add .text lines as class 1")
    ap.add_argument("--repeat-small", type=int, default=1, help="list a train shot with a <=16 px target N times")
    a = ap.parse_args(argv)
    out, dropped, ignored = convert(a.src, a.val_pct, a.min_boxes, a.max_ignore, a.text, a.repeat_small)
    os.makedirs(a.out, exist_ok=True)
    for split, coco in out.items():
        with open(os.path.join(a.out, split + ".json"), "w") as f:
            json.dump(coco, f)
        sites = len({i["site"] for i in coco["images"]})
        small = sum(1 for a in coco["annotations"] if a["category_id"] == 0 and bucket(*a["bbox"][2:]) == "<=16")
        print(f"{split}: {len(coco['images'])} shots, {sites} sites, "
              f"{len(coco['annotations'])} boxes, {small / max(len(coco['images']), 1):.2f} targets <=16 px a shot")
    link_split(os.path.join(a.out, "val"), out["val"])
    print(f"dropped: {dropped} shots with < {a.min_boxes} boxes, "
          f"{ignored} with > {a.max_ignore:.0%} unlabellable")


if __name__ == "__main__":
    main(sys.argv[1:])
