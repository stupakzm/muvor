#!/usr/bin/env python3
"""detcrops: the checker's training set — every detector box, at native
resolution, labelled by where its click lands (plan.md §13.7 B).

    ~/.local/share/muvor/dfine/venv/bin/python tools/detcrops.py \\
        SCREEN_DIR PRED_DIR OUT.npz [--min-conf 0.25]

SCREEN_DIR holds `<name>.png` + `<name>.truth` (detscore's format), PRED_DIR
the detector's `<name>.boxes` for them. A box is 1 if its click lands on a
target (detscore's on-tgt rule: a target holds the box's centre), else 0.
Labels are free, and they are exactly the mistakes the checker must undo.

The 960 squash is what erased the underline and link colour (§13.7), so the
crop is taken from the full-size screen: the box plus one box height of
context on every side (the height, not the width: a long line of text needs
its neighbours above and below, not a screen's width of margin), stretched
to SIZE. Stretched, not letterboxed: a 300x20 link letterboxed into a square
keeps 2 rows of pixels and no underline.

OUT.npz: `x` uint8 [N, H, W, 3], `y` uint8 [N], `conf` float32 [N], `site`
the screen name of each crop, so a split by site stays possible.
"""

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from detscore import centre, holds, read_boxes  # noqa: E402

SIZE = (128, 40)  # (w, h): ~3.2:1, the median shape of a target box


def labels(truth, preds, min_conf):
    """(box, 1 if its click lands on a target else 0) for each box at or
    above `min_conf`."""
    return [(p, int(any(holds(t, centre(p)) for t in truth))) for p in preds if p[4] >= min_conf]


def window(box, w, h):
    """The crop around `box`: one box height of context on every side,
    clipped to the w x h screen, as integer (x0, y0, x1, y1)."""
    x, y, bw, bh = box[:4]
    m = max(bh, 4)
    x0, y0 = max(0, int(x - m)), max(0, int(y - m))
    x1, y1 = min(w, int(x + bw + m + 0.999)), min(h, int(y + bh + m + 0.999))
    return x0, y0, max(x1, x0 + 1), max(y1, y0 + 1)


def crop(im, box):
    """The stretched crop as an [H, W, 3] uint8 array."""
    import numpy as np
    from PIL import Image

    return np.asarray(im.crop(window(box, *im.size)).resize(SIZE, Image.BILINEAR), dtype=np.uint8)


def main(argv):
    import numpy as np
    from PIL import Image

    ap = argparse.ArgumentParser()
    ap.add_argument("screens")
    ap.add_argument("preds")
    ap.add_argument("out")
    ap.add_argument("--min-conf", type=float, default=0.25)
    a = ap.parse_args(argv)
    xs, ys, confs, sites = [], [], [], []
    names = sorted(f[: -len(".truth")] for f in os.listdir(a.screens) if f.endswith(".truth"))
    for name in names:
        truth = read_boxes(os.path.join(a.screens, name + ".truth"), 4)
        preds = read_boxes(os.path.join(a.preds, name + ".boxes"), 5)
        im = Image.open(os.path.join(a.screens, name + ".png")).convert("RGB")
        for p, y in labels(truth, preds, a.min_conf):
            xs.append(crop(im, p))
            ys.append(y)
            confs.append(p[4])
            sites.append(name)
    y = np.array(ys, dtype=np.uint8)
    np.savez(a.out, x=np.stack(xs), y=y, conf=np.array(confs, dtype=np.float32), site=np.array(sites))
    print(f"{len(names)} screens, {len(y)} crops, {y.mean():.3f} on target -> {a.out}")


if __name__ == "__main__":
    main(sys.argv[1:])
